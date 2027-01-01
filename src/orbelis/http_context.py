"""Explicit ASGI request context. No identity is inferred from incoming headers."""

from dataclasses import dataclass
from inspect import isawaitable
from types import MappingProxyType
from typing import Mapping

from .business import validate_names


@dataclass(frozen=True)
class RequestEvent:
    method: str
    route: str
    status: int
    duration_seconds: float
    interrupted: bool
    error_type: str | None
    trace_id: str | None
    context: Mapping[str, str]


def bind_context(scope, **fields):
    """Called by authentication/resource resolution with verified, non-secret values."""
    context = scope.get("orbelis.context")
    if context is None:
        return False
    try:
        validate_names(fields)
        if len(context.keys() | fields.keys()) > 16 or any(
            not isinstance(v, str) or not v or len(v) > 128 for v in fields.values()
        ):
            return False
        context.update(fields)
        return True
    except Exception:
        return False


async def finish_request(scope, observer, span, hook, **details):
    context = scope["orbelis.context"]
    if hook is not None:
        event = RequestEvent(**details, context=MappingProxyType(dict(context)))
        try:
            result = hook(event)
            if isawaitable(result):
                await result
        except Exception as exc:
            observer.log_event("http.hook_failed", "WARN", error_type=type(exc).__name__)
    allowed = getattr(getattr(observer, "config", None), "extra_log_fields", ())
    fields = {key: value for key, value in context.items() if key in allowed}
    for key, value in fields.items():
        span.set_attribute("app." + key, value)
    return fields
