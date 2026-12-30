"""OTLP/HTTP tracing with caller-owned lifecycle and W3C propagation."""

import asyncio
import os
from contextlib import asynccontextmanager
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator


class Tracing:
    def __init__(self, config, exporter=None, tracer_provider=None):
        if exporter is not None and tracer_provider is not None:
            raise ValueError("Supply an exporter or a caller-owned tracer_provider, not both")
        self.config = config
        self.exporter = exporter
        self.tracer_provider = tracer_provider
        self.propagator = TraceContextTextMapPropagator()
        self.tracer = trace.get_tracer("orbelis", tracer_provider=tracer_provider)

    @asynccontextmanager
    async def lifespan(self):
        enabled = os.getenv("OTEL_SDK_DISABLED", "").lower() != "true"
        endpoint = os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or os.getenv(
            "OTEL_EXPORTER_OTLP_ENDPOINT"
        )
        # An explicitly supplied provider remains owned by the application:
        # avoid extra processors, exporters and shutdown of its global pipeline.
        if (
            self.tracer_provider is not None
            or not enabled
            or (not endpoint and self.exporter is None)
        ):
            yield
            return
        provider = TracerProvider(
            resource=Resource.create({"service.name": self.config.service_name}),
            shutdown_on_exit=False,
        )
        exporter = self.exporter if self.exporter is not None else OTLPSpanExporter()
        provider.add_span_processor(BatchSpanProcessor(exporter))
        previous = self.tracer
        self.tracer = provider.get_tracer("orbelis")
        try:
            yield
        finally:
            self.tracer = previous
            await asyncio.to_thread(provider.shutdown)

    def correlation(self):
        ctx = trace.get_current_span().get_span_context()
        return (
            {
                "trace_id": trace.format_trace_id(ctx.trace_id),
                "span_id": trace.format_span_id(ctx.span_id),
            }
            if ctx.is_valid
            else {}
        )

    def inject(self, headers):
        self.propagator.inject(headers)

    def carrier(self):
        result = {}
        self.inject(result)
        return result

    def start(self, name, *, client=False, headers=None, server=False, **attributes):
        kind = (
            trace.SpanKind.SERVER
            if server
            else trace.SpanKind.CLIENT
            if client
            else trace.SpanKind.INTERNAL
        )
        context = self.propagator.extract(headers) if headers is not None else None
        return self.tracer.start_as_current_span(
            name,
            context=context,
            kind=kind,
            attributes=attributes,
            record_exception=False,
            set_status_on_exception=False,
        )

    def mark_error(self, span, error_type):
        span.set_attribute("error.type", error_type)
        span.set_status(trace.StatusCode.ERROR)
