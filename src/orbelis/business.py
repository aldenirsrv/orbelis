"""Bounded application metrics. Register once at startup, record on the hot path."""

from math import isfinite
import re
import os
from threading import Lock
from typing import Protocol

from prometheus_client import Counter, Gauge, Histogram


class Instrument(Protocol):
    def record(self, value: float = 1, /, **labels: str) -> bool: ...


class MetricRegistry(Protocol):
    """Extension point for application or third-party metric backends."""

    def counter(self, name, description, *, labels=()) -> Instrument: ...
    def gauge(self, name, description, *, labels=()) -> Instrument: ...
    def updown(self, name, description, *, labels=()) -> Instrument: ...
    def histogram(self, name, description, *, labels=(), buckets=None) -> Instrument: ...


def validate_names(names):
    names = tuple(names)
    if len(set(names)) != len(names) or any(
        not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", name) for name in names
    ):
        raise ValueError("Expected distinct metric label names")
    return names


class _Instrument:
    def __init__(self, metric, labels, method, limit):
        self.metric = metric
        self.labels = labels
        self.method = method
        self.limit = limit
        self.seen = set()
        self.lock = Lock()

    def record(self, value=1, /, **labels):
        """Return False on rejected input, exhausted label budget or export failure."""
        try:
            if self.metric is None or len(labels) != len(self.labels):
                return False
            if type(value) not in (float, int) or not isfinite(value):
                return False
            keys = tuple(labels[name] for name in self.labels)
            if any(not isinstance(v, str) or not v or len(v) > 128 for v in keys):
                return False
            metric = self.metric
            if keys:
                with self.lock:
                    if keys not in self.seen:
                        if len(self.seen) >= self.limit:
                            return False
                        self.seen.add(keys)
                metric = metric.labels(*keys)
            getattr(metric, self.method)(value)
            return True
        except Exception:
            return False


class BusinessMetrics:
    def __init__(self, config, registry):
        self.config = config
        self.registry = registry

    def _register(self, kind, method, name, description, labels, **options):
        validate_names([name])
        labels = validate_names(labels)
        metric = None
        if "business" in self.config.profiles:
            metric = kind(
                name,
                description,
                labels,
                namespace=self.config.metric_prefix,
                registry=self.registry,
                **options,
            )
        return _Instrument(metric, labels, method, self.config.max_business_series)

    def counter(self, name, description, *, labels=()):
        return self._register(Counter, "inc", name, description, labels)

    def gauge(self, name, description, *, labels=()):
        return self._register(
            Gauge, "set", name, description, labels, multiprocess_mode="livemostrecent"
        )

    def updown(self, name, description, *, labels=()):
        return self._register(Gauge, "inc", name, description, labels, multiprocess_mode="livesum")

    def histogram(self, name, description, *, labels=(), buckets=None):
        options = {} if buckets is None else {"buckets": tuple(buckets)}
        return self._register(Histogram, "observe", name, description, labels, **options)

    def snapshot_group(self, *definitions):
        """Register atomic gauge families in the private business registry.

        Snapshots are process-local and are not supported in multiprocess mode.
        """
        from .snapshots import _GaugeSnapshot

        if os.getenv("PROMETHEUS_MULTIPROC_DIR"):
            raise ValueError("Atomic snapshots require a single-process observer")
        snapshot = _GaugeSnapshot(definitions, self.config)
        if snapshot.enabled:
            self.registry.register(snapshot)
        return snapshot
