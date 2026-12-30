"""Useful service metrics; all labels use bounded names and fixed outcomes."""

from math import isfinite
import os
from threading import Lock
from prometheus_client import Counter, Gauge, Histogram
from .metric_factory import ALL_PROFILES, metric_factory

OUTCOMES = {"success", "failed", "timeout", "cancelled", "unknown"}
REASONS = {"timeout", "connection", "network", "rate_limit", "server_error", "other"}
STATES = {"closed": 0, "open": 1, "half_open": 2}


class _Budget:
    def __init__(self, count=64):
        self.count = count
        self.seen = set()
        self.lock = Lock()

    def label(self, name):
        if not isinstance(name, str) or not name or len(name) > 100:
            return "unknown"
        with self.lock:
            if name in self.seen:
                return name
            if len(self.seen) >= self.count:
                return "overflow"
            self.seen.add(name)
        return name


def outcome(value):
    return value if value in OUTCOMES else "unknown"


class ExtendedMetrics:
    """Can be composed with an existing registry/adapter without duplicating its metrics."""

    def __init__(
        self, registry, *, fallback=None, label_limit=256, prefix="service", profiles=ALL_PROFILES
    ):
        register = metric_factory(prefix, profiles)
        self.fallback = fallback
        self.dependencies = _Budget(min(64, label_limit))
        self.operations = _Budget(label_limit)
        self.pools = _Budget(min(64, label_limit))
        self.execution_kinds = _Budget(min(64, label_limit))
        self.caches = _Budget(min(64, label_limit))
        self.operation_active = register(
            Gauge,
            "operations_in_flight",
            "Active business operations",
            ["operation"],
            registry=registry,
            profile="operations",
            multiprocess_mode="livesum",
        )
        self.dep_requests = register(
            Counter,
            "dependency_requests",
            "Logical dependency calls",
            ["dependency", "outcome"],
            registry=registry,
            profile="dependencies",
        )
        self.dep_duration = register(
            Histogram,
            "dependency_duration_seconds",
            "Logical dependency call duration including retries",
            ["dependency", "outcome"],
            registry=registry,
            profile="dependencies",
        )
        self.dep_active = register(
            Gauge,
            "dependency_in_flight",
            "Active logical dependency calls",
            ["dependency"],
            registry=registry,
            profile="dependencies",
            multiprocess_mode="livesum",
        )
        self.dep_retries = register(
            Counter,
            "dependency_retries",
            "Additional attempts actually started",
            ["dependency", "reason"],
            registry=registry,
            profile="dependencies",
        )
        self.breaker = register(
            Gauge,
            "circuit_breaker_state",
            "0 closed, 1 open, 2 half-open; emitted only when observed",
            ["dependency"],
            registry=registry,
            profile="dependencies",
            multiprocess_mode="liveall",
        )
        self.breaker_rejections = register(
            Counter,
            "circuit_breaker_rejections",
            "Calls rejected by an actual breaker",
            ["dependency"],
            registry=registry,
            profile="dependencies",
        )
        self.pool_used = register(
            Gauge,
            "connection_pool_used",
            "Connections currently checked out",
            ["pool"],
            registry=registry,
            profile="database",
            multiprocess_mode="liveall",
        )
        self.pool_capacity = register(
            Gauge,
            "connection_pool_capacity",
            "Configured connection capacity",
            ["pool"],
            registry=registry,
            profile="database",
            multiprocess_mode="liveall",
        )
        self.exec_active = register(
            Gauge,
            "executions_in_flight",
            "Active executions",
            ["kind"],
            registry=registry,
            profile="execution",
            multiprocess_mode="livesum",
        )
        self.exec_results = register(
            Counter,
            "executions",
            "Terminal execution outcomes",
            ["kind", "outcome"],
            registry=registry,
            profile="execution",
        )
        self.exec_duration = register(
            Histogram,
            "execution_duration_seconds",
            "End-to-end execution duration",
            ["kind", "outcome", "temperature"],
            registry=registry,
            profile="execution",
        )
        self.cold_starts = register(
            Counter,
            "execution_cold_starts",
            "Executions with an observed cold start",
            ["kind"],
            registry=registry,
            profile="execution",
        )
        self.capacity = register(
            Gauge,
            "execution_capacity",
            "Actual configured concurrent execution capacity, if known",
            ["pool"],
            registry=registry,
            profile="execution",
            multiprocess_mode="liveall",
        )
        self.wait = register(
            Histogram,
            "execution_wait_duration_seconds",
            "Measured wait for an execution admission slot",
            ["pool"],
            registry=registry,
            profile="execution",
        )
        self.cache = register(
            Counter,
            "cache_lookups",
            "Cache lookup results",
            ["cache", "outcome"],
            registry=registry,
            profile="cache",
        )
        self.pool_callbacks = {}

    def __getattr__(self, name):
        if self.fallback is None:
            raise AttributeError(name)
        return getattr(self.fallback, name)

    def operation_change(self, name, delta):
        self.operation_active.labels(self.operations.label(name)).inc(delta)

    def dependency_change(self, name, delta):
        self.dep_active.labels(self.dependencies.label(name)).inc(delta)

    def dependency(self, name, result, seconds):
        labels = (self.dependencies.label(name), outcome(result))
        self.dep_requests.labels(*labels).inc()
        self.dep_duration.labels(*labels).observe(seconds)

    def retry(self, name, reason):
        self.dep_retries.labels(
            self.dependencies.label(name), reason if reason in REASONS else "other"
        ).inc()

    def circuit_state(self, name, state):
        if state in STATES:
            self.breaker.labels(self.dependencies.label(name)).set(STATES[state])

    def circuit_rejected(self, name):
        self.breaker_rejections.labels(self.dependencies.label(name)).inc()

    def pool_snapshot(self, name, used, capacity):
        if not all(
            isinstance(v, (int, float)) and isfinite(v) and v >= 0 for v in (used, capacity)
        ):
            return
        label = self.pools.label(name)
        self.pool_used.labels(label).set(used)
        self.pool_capacity.labels(label).set(capacity)

    def pool_callbacks_register(self, name, used, capacity):
        if os.getenv("PROMETHEUS_MULTIPROC_DIR"):
            raise ValueError(
                "In multiprocess mode, record explicit pool snapshots instead of callbacks"
            )
        label = self.pools.label(name)

        def read(fn):
            try:
                value = fn()
                return (
                    value
                    if isinstance(value, (int, float)) and isfinite(value) and value >= 0
                    else float("nan")
                )
            except Exception:
                return float("nan")

        self.pool_used.labels(label).set_function(lambda: read(used))
        self.pool_capacity.labels(label).set_function(lambda: read(capacity))

    def execution_change(self, value, delta):
        self.exec_active.labels(self.execution_kinds.label(value)).inc(delta)

    def execution(self, value, result, seconds, cold_start=None):
        k = self.execution_kinds.label(value)
        result = outcome(result)
        temp = "cold" if cold_start is True else "warm" if cold_start is False else "unknown"
        self.exec_results.labels(k, result).inc()
        self.exec_duration.labels(k, result, temp).observe(seconds)
        if cold_start is True:
            self.cold_starts.labels(k).inc()

    def execution_capacity(self, pool, capacity):
        if isinstance(capacity, (int, float)) and isfinite(capacity) and capacity >= 0:
            self.capacity.labels(self.pools.label(pool)).set(capacity)

    def execution_wait(self, pool, seconds):
        if isinstance(seconds, (int, float)) and isfinite(seconds) and seconds >= 0:
            self.wait.labels(self.pools.label(pool)).observe(seconds)

    def cache_lookup(self, cache, hit, count=1):
        if isinstance(count, int) and count > 0:
            self.cache.labels(self.caches.label(cache), "hit" if hit else "miss").inc(count)
