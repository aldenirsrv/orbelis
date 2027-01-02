"""W3C propagation carrier for the trusted execution boundary.

Only forward traceparent/tracestate. Never include auth headers, baggage or payloads.
This does not change the deployed runner wire protocol by itself.
"""

import re
from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

propagator = TraceContextTextMapPropagator()


def capture_trace_context():
    carrier = {}
    propagator.inject(carrier)
    return {k: v for k, v in carrier.items() if k in {"traceparent", "tracestate"}}


def filter_trace_context(carrier):
    return {
        k: v
        for k, v in (carrier or {}).items()
        if k in {"traceparent", "tracestate"} and isinstance(v, str)
    }


def extract_trace_context(carrier):
    return propagator.extract(filter_trace_context(carrier))


def valid_trace_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"(?!0{32})[a-f0-9]{32}", value))


def correlate_trace_id(request_headers, response_headers, reported=None):
    """Accept response trace evidence only when consistent with the outgoing W3C parent."""
    incoming = {key.lower(): value for key, value in request_headers.items()}
    outgoing = {key.lower(): value for key, value in response_headers.items()}
    header = outgoing.get("x-trace-id")
    if header and header == outgoing.get("x-request-id"):
        return None
    candidate = header or reported
    if not valid_trace_id(candidate) or (header and reported and header != reported):
        return None
    parent = trace.get_current_span(
        extract_trace_context({key: incoming.get(key) for key in ("traceparent", "tracestate")})
    ).get_span_context()
    if incoming.get("traceparent") and not parent.is_valid:
        return None
    if parent.is_valid and trace.format_trace_id(parent.trace_id) != candidate:
        return None
    return candidate


def request_correlation_id(scope):
    """An actual trace ID, or an explicitly enabled opaque request ID."""
    return scope.get("orbelis.trace_id") or scope.get("orbelis.request_id")


def correlation_headers(scope):
    """Return safe response headers, explicitly distinguishing request-only IDs."""
    trace_id = scope.get("orbelis.trace_id")
    request_id = scope.get("orbelis.request_id")
    if trace_id:
        return {"X-Trace-ID": trace_id}
    if request_id:
        return {"X-Trace-ID": request_id, "X-Request-ID": request_id}
    return {}
