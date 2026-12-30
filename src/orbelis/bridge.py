"""W3C propagation carrier for the trusted execution boundary.

Only forward traceparent/tracestate. Never include auth headers, baggage or payloads.
This does not change the deployed runner wire protocol by itself.
"""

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
