"""Regression checks for public instrumentation entry points."""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import generate_latest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from orbelis import Config, create_observer, instrument, lifespan


class ReleaseRegressions(IsolatedAsyncioTestCase):
    def test_default_scrape_includes_business_metrics(self):
        observer = create_observer(config=Config("reviews"))
        app = FastAPI(lifespan=lambda app: lifespan(observer))
        instrument(app, observer)
        instrument(app, observer)

        @app.get("/work")
        @observer.observe_operation("work")
        async def work():
            return {"ok": True}

        with TestClient(app) as client:
            self.assertEqual(client.get("/work").status_code, 200)
            raw = client.get("/metrics").text
        self.assertIn('service_operations_total{operation="work",outcome="success"} 1.0', raw)
        self.assertIn(
            'service_http_requests_total{method="GET",route="/work",status="200"} 1.0', raw
        )
        self.assertIn("python_info", raw)
        self.assertEqual(raw.count("# HELP service_operations_total "), 1)

    def test_split_scrape_preserves_separate_registry(self):
        observer = create_observer(config=Config("reviews", business_metrics_port=9091))
        app = FastAPI()
        instrument(app, observer)
        observer.metrics.operation("work", "success", 0.1)
        with TestClient(app) as client:
            raw = client.get("/metrics").text
        self.assertNotIn("service_operations_total", raw)
        self.assertIn(
            b"service_operations_total", generate_latest(observer.metrics.adapter.business_registry)
        )

    def test_starlette_route_templates_and_mounts(self):
        exporter = InMemorySpanExporter()
        observer = create_observer(config=Config("starlette"), exporter=exporter)

        @observer.observe_operation("read")
        async def read(request):
            return JSONResponse({"ok": True})

        app = Starlette(
            routes=[
                Route("/items/{item_id}", read),
                Mount("/nested", routes=[Route("/things/{thing_id}", read)]),
            ],
            lifespan=lambda app: lifespan(observer),
        )
        instrument(app, observer)
        with TestClient(app) as client:
            self.assertEqual(client.get("/items/private-value?secret=private").status_code, 200)
            self.assertEqual(client.get("/nested/things/another-private").status_code, 200)
            self.assertEqual(client.get("/missing-private").status_code, 404)
            self.assertEqual(client.post("/items/private-value").status_code, 405)
            raw = client.get("/metrics").text
        self.assertIn('route="/items/{item_id}"', raw)
        self.assertIn('route="/nested/things/{thing_id}"', raw)
        self.assertIn('route="unmatched"', raw)
        self.assertIn('service_operations_total{operation="read",outcome="success"} 2.0', raw)
        self.assertNotIn("private", raw)
        self.assertNotIn(
            "private", "".join(span.to_json() for span in exporter.get_finished_spans())
        )

    async def test_existing_tracer_provider_is_reused_without_shutdown(self):
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from unittest.mock import patch

        provider = TracerProvider(shutdown_on_exit=False)
        exporter = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        observer = create_observer(config=Config("existing"), tracer_provider=provider)
        try:
            with patch.dict("os.environ", {"OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://invalid"}):
                async with lifespan(observer):
                    with observer.operation("during"):
                        pass
            with provider.get_tracer("application").start_as_current_span("after"):
                pass
            self.assertEqual([s.name for s in exporter.get_finished_spans()], ["during", "after"])
        finally:
            provider.shutdown()

    def test_config_rejects_unbounded_queue_and_invalid_values(self):
        for kwargs in (
            {"log_queue_size": 0},
            {"max_operations": 0},
            {"max_routes": -1},
            {"business_metrics_port": 65536},
            {"log_stream": "unknown"},
        ):
            with self.assertRaises(ValueError):
                Config("invalid", **kwargs)

    def test_logger_bounds_strings_and_counts_failed_output(self):
        from contextlib import redirect_stdout
        from unittest.mock import Mock
        from orbelis.logging import EventLog

        dropped = Mock()
        log = EventLog(Config("test"), on_drop=dropped)
        log.emit("event", "INFO", operation="a" * 10000, payload="secret")
        record = log.queue.get_nowait()
        self.assertEqual(len(record["operation"]), 512)
        self.assertNotIn("payload", record)
        stream = Mock()
        stream.write.side_effect = OSError("output unavailable")
        with redirect_stdout(stream), log.lifespan():
            log.emit("test", "INFO")
        dropped.assert_called_once()

    def test_generators_require_manual_instrumentation(self):
        observer = create_observer("test")
        with self.assertRaises(TypeError):

            @observer.observe_operation("stream")
            def stream():
                yield 1

        with self.assertRaises(TypeError):

            @observer.observe_operation("async-stream")
            async def stream_async():
                yield 1

    async def test_client_unknown_response_preserves_result(self):
        observer = create_observer(config=Config("client"))
        value = {"ok": True}

        @observer.observe_client("custom")
        async def client(headers=None):
            return value

        self.assertIs(await client(), value)
        raw = generate_latest(observer.metrics.adapter.business_registry)
        self.assertIn(b'service_operations_total{operation="custom",outcome="unknown"} 1.0', raw)

    async def test_http_client_classification_and_original_exception(self):
        observer = create_observer(config=Config("client"))
        failure = ValueError("original")

        @observer.observe_client("http")
        async def client(status, headers=None):
            if status is None:
                raise failure
            return SimpleNamespace(status_code=status)

        self.assertEqual((await client(201)).status_code, 201)
        self.assertEqual((await client(503)).status_code, 503)
        with self.assertRaises(ValueError) as exc:
            await client(None)
        self.assertIs(exc.exception, failure)
        raw = generate_latest(observer.metrics.adapter.business_registry)
        self.assertIn(b'service_operations_total{operation="http",outcome="success"} 1.0', raw)
        self.assertIn(b'service_operations_total{operation="http",outcome="failed"} 2.0', raw)
