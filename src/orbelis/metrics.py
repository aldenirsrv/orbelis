"""Service metrics with independently managed registries."""

from threading import Lock
import os
from prometheus_client import multiprocess
from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    ProcessCollector,
    PlatformCollector,
    GCCollector,
)
from .capacity import ExtendedMetrics
from .business import BusinessMetrics
from .metric_factory import metric_factory
from starlette.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST


class LabelBudget:
    def __init__(self, limit):
        self.limit = limit
        self._seen = set()
        self._lock = Lock()

    def normalize(self, value):
        with self._lock:
            if value in self._seen:
                return value
            if len(self._seen) >= self.limit:
                return "overflow"
            self._seen.add(value)
            return value


class Metrics:
    def __init__(self, config, http_registry=None, business_registry=None):
        self.multiprocess_dir = os.getenv("PROMETHEUS_MULTIPROC_DIR")
        if self.multiprocess_dir:
            if not os.path.isdir(self.multiprocess_dir):
                raise ValueError("PROMETHEUS_MULTIPROC_DIR must be an existing directory")
            if (
                config.business_metrics_port
                or http_registry is not None
                or business_registry is not None
            ):
                raise ValueError(
                    "Multiprocess mode requires a single endpoint and library-owned registries"
                )
        self.http_registry = http_registry if http_registry is not None else CollectorRegistry()
        self.business_registry = (
            business_registry if business_registry is not None else CollectorRegistry()
        )
        if http_registry is None and "process" in config.profiles and not self.multiprocess_dir:
            ProcessCollector(registry=self.http_registry)
            PlatformCollector(registry=self.http_registry)
            GCCollector(registry=self.http_registry)
        self.business = BusinessMetrics(config, self.business_registry)
        self.extended = ExtendedMetrics(
            self.business_registry,
            label_limit=config.max_operations,
            prefix=config.metric_prefix,
            profiles=config.profiles,
        )
        register = metric_factory(config.metric_prefix, config.profiles)
        self.routes = LabelBudget(config.max_routes)
        self.operations = LabelBudget(config.max_operations)
        self.requests = register(
            Counter,
            "http_requests",
            "Completed HTTP requests",
            ["method", "route", "status"],
            registry=self.http_registry,
            profile="http",
        )
        self.duration = register(
            Histogram,
            "http_request_duration_seconds",
            "HTTP request duration in seconds",
            ["method", "route"],
            registry=self.http_registry,
            profile="http",
        )
        self.response_duration = register(
            Histogram,
            "http_response_duration_seconds",
            "HTTP response duration in seconds by outcome",
            ["method", "route", "outcome"],
            registry=self.http_registry,
            profile="http",
        )
        self.active = register(
            Gauge,
            "http_in_flight",
            "Concurrent HTTP requests",
            registry=self.http_registry,
            profile="http",
            multiprocess_mode="livesum",
        )
        self.interruptions = register(
            Counter,
            "http_request_interruptions",
            "Responses interrupted before completion",
            ["method", "route", "reason"],
            registry=self.http_registry,
            profile="http",
        )
        self.results = register(
            Counter,
            "operations",
            "Operation outcomes",
            ["operation", "outcome"],
            registry=self.business_registry,
            profile="operations",
        )
        self.op_duration = register(
            Histogram,
            "operation_duration_seconds",
            "Operation duration in seconds",
            ["operation", "outcome"],
            registry=self.business_registry,
            profile="operations",
        )
        self.log_dropped = register(
            Counter,
            "telemetry_logs_dropped",
            "Logs dropped on queue saturation or output failure",
            registry=self.business_registry,
            profile="telemetry",
        )

    def __getattr__(self, name):
        return getattr(self.extended, name)

    def in_progress(self):
        return self.active.track_inprogress()

    def request_interrupted(self, method, route, reason):
        reason = reason if reason in {"cancelled", "error", "incomplete"} else "other"
        self.interruptions.labels(method, self.routes.normalize(route), reason).inc()

    def request(self, method, route, status, seconds, *, interrupted=False):
        route = self.routes.normalize(route)
        self.requests.labels(method, route, str(status)).inc()
        self.duration.labels(method, route).observe(seconds)
        outcome = (
            "interrupted"
            if interrupted
            else "server_error"
            if status >= 500
            else "client_error"
            if status >= 400
            else "success"
        )
        self.response_duration.labels(method, route, outcome).observe(seconds)

    def operation(self, name, outcome, seconds):
        name = self.operations.normalize(name)
        outcome = (
            outcome
            if outcome in {"success", "failed", "timeout", "cancelled", "unknown"}
            else "unknown"
        )
        self.results.labels(name, outcome).inc()
        self.op_duration.labels(name, outcome).observe(seconds)

    def response(self, business=False, *, include_business=False):
        if self.multiprocess_dir:
            # The Python client writes all worker metrics into an application-owned
            # directory. Scrape via a fresh registry to avoid duplicate collectors.
            if business:
                raise ValueError("Multiprocess metrics share one scrape endpoint")
            registry = CollectorRegistry()
            multiprocess.MultiProcessCollector(registry, path=self.multiprocess_dir)
            return Response(
                generate_latest(registry), headers={"Content-Type": CONTENT_TYPE_LATEST}
            )
        registry = self.business_registry if business else self.http_registry
        body = generate_latest(registry)
        if include_business and not business and self.business_registry is not registry:
            body += generate_latest(self.business_registry)
        return Response(body, headers={"Content-Type": CONTENT_TYPE_LATEST})
