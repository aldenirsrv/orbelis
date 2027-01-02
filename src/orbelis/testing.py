"""Testing helpers for consumer applications. Never used on the hot path."""

from contextlib import contextmanager
from unittest.mock import patch

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from prometheus_client.parser import text_string_to_metric_families


def metric_samples(text):
    """Inspect scraped values without importing the exporter in consumers."""
    return {
        (s.name, tuple(sorted(s.labels.items()))): s.value
        for family in text_string_to_metric_families(text)
        for s in family.samples
    }


def sample_value(observer, name, labels=None, *, business=False):
    response = observer.metrics.adapter.response(business=business)
    return metric_samples(response.body.decode()).get((name, tuple(sorted((labels or {}).items()))))


def metrics_text(observer, *, business=False):
    return observer.metrics.adapter.response(business=business).body.decode()


@contextmanager
def capture_spans(observer):
    exporter = InMemorySpanExporter()
    with patch.object(observer.tracing.adapter, "exporter", exporter):
        yield exporter


@contextmanager
def capture_log_delivery(observer):
    with observer.logs.adapter.lifespan():
        yield


@contextmanager
def mock_backend(observer, signal, method, **options):
    """Inject adapter failures at the library boundary during integration tests."""
    adapter = getattr(observer, signal).adapter
    with patch.object(adapter, method, **options) as mocked:
        yield mocked


def decode_otlp_request(payload):
    request = ExportTraceServiceRequest()
    request.ParseFromString(payload)
    return request
