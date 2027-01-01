"""Provider-independent observations. Applications own I/O and scheduling."""

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import perf_counter, time

from .business import validate_names
from .isolated import _call

ERRORS = frozenset(
    {
        "authentication",
        "permission",
        "timeout",
        "rate_limit",
        "network",
        "provider",
        "client",
        "cancelled",
        "unknown",
    }
)


def classify_error(error=None, status=None):
    """Normalize status codes and exception types without examining error messages."""
    if isinstance(error, asyncio.CancelledError):
        return "cancelled"
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, PermissionError):
        return "permission"
    if isinstance(error, ConnectionError):
        return "network"
    if type(status) is int:
        if status in (408, 504):
            return "timeout"
        if status == 401:
            return "authentication"
        if status == 403:
            return "permission"
        if status == 429:
            return "rate_limit"
        if 500 <= status <= 599:
            return "provider"
        if 400 <= status <= 499:
            return "client"
    if isinstance(error, OSError):
        return "network"
    return "unknown"


def credential_state(expires_at, *, now=None, warning=timedelta(days=7), revoked=False):
    """Classify expiration metadata without accepting secret material."""
    if revoked:
        return "revoked"
    if expires_at is None:
        return "unknown"
    now = now or datetime.now(timezone.utc)
    if expires_at.utcoffset() is None or now.utcoffset() is None or warning < timedelta(0):
        raise ValueError("Use timezone-aware dates and a nonnegative warning window")
    remaining = expires_at.astimezone(timezone.utc) - now.astimezone(timezone.utc)
    if remaining <= timedelta(0):
        return "expired"
    return "expiring" if remaining <= warning else "active"


@dataclass
class Observation:
    classifier: object = None
    error_class: str | None = None

    def fail(self, error=None, *, status=None):
        custom = _call(self.classifier, error, status) if self.classifier else None
        self.error_class = (
            custom
            if isinstance(custom, str) and custom in ERRORS
            else classify_error(error, status)
        )

    def response(self, status):
        if type(status) is int and status >= 400:
            self.fail(status=status)


class IntegrationMonitor:
    """Register once for a fixed set of low-cardinality dimensions per service."""

    def __init__(self, observer, *, dimensions=(), classifier=None, prefix="integration"):
        self.observer = observer
        self.classifier = classifier
        validate_names([prefix])
        self.dimensions = validate_names(dimensions)
        if set(self.dimensions) & {
            "fn",
            "fallback",
            "self",
            "timeout",
            "check",
            "used",
            "limit",
            "now",
            "warning",
            "expires_at",
            "revoked",
            "provider",
            "operation",
            "stage",
            "error_class",
            "outcome",
            "state",
            "source",
        }:
            raise ValueError("Reserved integration dimension")
        metrics = observer.business
        base = ("provider", *self.dimensions)
        calls = (*base, "source", "operation")
        result = ("outcome", "error_class")
        self._lifecycle = metrics.counter(
            f"{prefix}_lifecycle", "Resource lifecycle changes", labels=(*base, "stage", *result)
        )
        self._calls = metrics.counter(
            f"{prefix}_operations", "Logical calls", labels=(*calls, *result)
        )
        self._latency = metrics.histogram(
            f"{prefix}_latency_seconds", "Logical call duration", labels=(*calls, "outcome")
        )
        self._active = metrics.updown(
            f"{prefix}_in_flight", "Concurrent calls", labels=(*base, "source")
        )
        self._quota = metrics.gauge(
            f"{prefix}_quota_used_ratio", "Reported usage divided by provider limit", labels=base
        )
        self._probe = metrics.gauge(
            f"{prefix}_probe_success", "Most recent probe result", labels=base
        )
        self._checked = metrics.gauge(
            f"{prefix}_probe_timestamp_seconds", "Last completed probe", labels=base
        )
        self._expiry = metrics.gauge(
            f"{prefix}_credential_expiration_timestamp_seconds",
            "Unix expiration time or zero when unknown",
            labels=base,
        )
        self._state = metrics.gauge(
            f"{prefix}_credential_state",
            "Current credential state, one hot",
            labels=(*base, "state"),
        )

    @contextmanager
    def _measure(self, provider, name, source, dimensions):
        base = {**dimensions, "provider": provider}
        call = Observation(self.classifier)
        started = perf_counter()
        active = {**base, "source": source}
        allowed = getattr(getattr(self.observer, "config", None), "extra_log_fields", ())
        fields = {
            k: v
            for k, v in dimensions.items()
            if k in allowed and k in self.dimensions and isinstance(v, str) and len(v) <= 128
        }
        attributes = {
            "integration.provider": provider,
            "integration.operation": name,
            **{"app." + k: v for k, v in fields.items()},
        }
        if source != "lifecycle":
            _call(self._active.record, 1, **active)
        try:
            with self.observer.operation(
                f"integration.{source}", client=source != "lifecycle", attributes=attributes
            ) as finish:
                try:
                    yield call
                    if call.error_class:
                        finish("failed")
                except BaseException as exc:
                    call.fail(exc)
                    raise
                finally:
                    if source == "lifecycle":
                        self.observer.log_event(
                            "integration.lifecycle",
                            "WARN" if call.error_class else "INFO",
                            **{
                                **fields,
                                "connector": provider,
                                "stage": name,
                                "outcome": "failed" if call.error_class else "success",
                                "error_type": call.error_class,
                            },
                        )
        finally:
            elapsed = perf_counter() - started
            result = {
                "outcome": "failed" if call.error_class else "success",
                "error_class": call.error_class or "none",
            }
            if source == "lifecycle":
                _call(self._lifecycle.record, **{**base, "stage": name, **result})
            else:
                _call(self._active.record, -1, **active)
                labels = {**active, "operation": name}
                _call(self._calls.record, **{**labels, **result})
                _call(self._latency.record, elapsed, **{**labels, "outcome": result["outcome"]})
                if source == "probe" and call.error_class != "cancelled":
                    _call(self._probe.record, int(call.error_class is None), **base)
                    _call(self._checked.record, time(), **base)

    def lifecycle(self, provider, stage, **dimensions):
        return self._measure(provider, stage, "lifecycle", dimensions)

    def operation(self, provider, operation, **dimensions):
        return self._measure(provider, operation, "operation", dimensions)

    async def probe(self, provider, check, *, timeout=5, **dimensions):
        """Run an approved async boolean check once. Cancellation propagates."""
        if timeout <= 0:
            raise ValueError("Probe timeout must be positive")
        try:
            with self._measure(provider, "connectivity", "probe", dimensions) as call:
                async with asyncio.timeout(timeout):
                    if await check() is not True:
                        call.fail()
                        return False
            return True
        except Exception:
            return False

    def quota(self, provider, *, used, limit, **dimensions):
        if used < 0 or limit <= 0:
            return False
        return _call(
            self._quota.record, used / limit, provider=provider, **dimensions, fallback=False
        )

    def credential(
        self,
        provider,
        expires_at,
        *,
        now=None,
        warning=timedelta(days=7),
        revoked=False,
        **dimensions,
    ):
        state = credential_state(expires_at, now=now, warning=warning, revoked=revoked)
        base = {**dimensions, "provider": provider}
        _call(self._expiry.record, expires_at.timestamp() if expires_at else 0, **base)
        for value in ("unknown", "active", "expiring", "expired", "revoked"):
            _call(self._state.record, int(value == state), **{**base, "state": value})
        return state
