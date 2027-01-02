"""Environment-driven configuration; no customer data or backend secrets."""

from dataclasses import dataclass
import os
import re
from .metric_factory import ALL_PROFILES


def _int(name, default):
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def _port():
    try:
        return max(0, min(65535, int(os.getenv("OBSERVABILITY_BUSINESS_METRICS_PORT", "0"))))
    except ValueError:
        return 0


def _bool(name):
    return os.getenv(name, "").strip().lower() in {"true", "1", "yes"}


def _profiles():
    raw = os.getenv("OBSERVABILITY_METRIC_PROFILES")
    return (
        ALL_PROFILES if raw is None else frozenset(p.strip() for p in raw.split(",") if p.strip())
    )


@dataclass(frozen=True)
class Config:
    service_name: str
    max_operations: int = 256
    max_routes: int = 512
    log_stream: str = "stdout"
    log_queue_size: int = 1024
    business_metrics_port: int = 0
    metric_prefix: str = "service"
    profiles: frozenset[str] = ALL_PROFILES
    max_business_series: int = 256
    extra_log_fields: frozenset[str] = frozenset()
    correlate_untraced_requests: bool = False
    log_failed_probes: bool = False
    redact_asgi_errors: bool = False

    def __post_init__(self):
        for name in ("max_operations", "max_routes", "log_queue_size", "max_business_series"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        for flag in ("correlate_untraced_requests", "log_failed_probes", "redact_asgi_errors"):
            if type(getattr(self, flag)) is not bool:
                raise ValueError(f"{flag} must be a boolean")
        if (
            type(self.business_metrics_port) is not int
            or not 0 <= self.business_metrics_port <= 65535
        ):
            raise ValueError("business_metrics_port must be between 0 and 65535")
        if self.log_stream not in {"stdout", "stderr"}:
            raise ValueError("log_stream must be stdout or stderr")
        if not isinstance(self.metric_prefix, str) or not re.fullmatch(
            r"[a-zA-Z_][a-zA-Z0-9_]*|", self.metric_prefix
        ):
            raise ValueError("metric_prefix must be a valid Prometheus namespace or empty")
        if isinstance(self.extra_log_fields, str):
            raise ValueError("extra_log_fields must be a collection of field names")
        fields = frozenset(self.extra_log_fields)
        for name in fields:
            if (
                not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", name)
                or name.lower()
                in {
                    "event",
                    "level",
                    "service",
                    "timestamp",
                    "trace_id",
                    "span_id",
                    "method",
                    "route",
                    "status",
                    "outcome",
                    "duration_ms",
                    "error_type",
                    "connector",
                    "stage",
                    "operation",
                    "attempt",
                    "self",
                    "headers",
                    "body",
                    "payload",
                    "query",
                    "url",
                    "sql",
                }
                or re.search(
                    r"password|passwd|secret|token|authorization|cookie|api_?key|credential|private_?key",
                    name,
                    re.I,
                )
            ):
                raise ValueError("Reserved or sensitive extra log field")
        object.__setattr__(self, "extra_log_fields", fields)
        profiles = frozenset(self.profiles)
        unknown = profiles - ALL_PROFILES
        if unknown:
            raise ValueError("Unknown observability profiles: " + ", ".join(sorted(unknown)))
        object.__setattr__(self, "profiles", profiles)

    @classmethod
    def from_env(cls, service_name=None):
        return cls(
            service_name=service_name or os.getenv("OTEL_SERVICE_NAME", "unknown-service"),
            max_operations=_int("OBSERVABILITY_MAX_OPERATION_LABELS", 256),
            max_routes=_int("OBSERVABILITY_MAX_ROUTE_LABELS", 512),
            log_stream=os.getenv("OBSERVABILITY_LOG_STREAM", "stdout"),
            log_queue_size=_int("OBSERVABILITY_LOG_QUEUE_SIZE", 1024),
            business_metrics_port=_port(),
            metric_prefix=os.getenv("OBSERVABILITY_METRIC_PREFIX", "service"),
            profiles=_profiles(),
            max_business_series=_int("OBSERVABILITY_MAX_BUSINESS_SERIES", 256),
            correlate_untraced_requests=_bool("OBSERVABILITY_CORRELATE_UNTRACED_REQUESTS"),
            log_failed_probes=_bool("OBSERVABILITY_LOG_FAILED_PROBES"),
            redact_asgi_errors=_bool("OBSERVABILITY_REDACT_ASGI_ERRORS"),
            extra_log_fields=frozenset(
                v.strip()
                for v in os.getenv("OBSERVABILITY_EXTRA_LOG_FIELDS", "").split(",")
                if v.strip()
            ),
        )
