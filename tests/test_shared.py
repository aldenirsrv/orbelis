from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock
from prometheus_client import generate_latest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry import trace
from orbelis import (
    Config,
    Metrics,
    Observability,
    Tracing,
    capture_trace_context,
    extract_trace_context,
)


class Tests(IsolatedAsyncioTestCase):
    async def test_operations_and_full_context(self):
        config = Config("test", max_operations=2)
        exporter = InMemorySpanExporter()
        tracing = Tracing(config, exporter)
        metrics = Metrics(config)
        logs = Mock()
        observer = Observability(tracing, metrics, logs)

        @observer.observe_operation(
            "order.create",
            outcome_classifier=lambda value: "failed" if value["ok"] is False else "success",
        )
        async def create():
            return {"ok": False, "secret": "never emitted"}

        async with tracing.lifespan():
            with tracing.start("parent"):
                carrier = capture_trace_context()
                self.assertIn("traceparent", carrier)
                parent = trace.get_current_span().get_span_context()
                result = await create()
                self.assertFalse(result["ok"])
                with tracing.start("runner", headers=carrier):
                    self.assertEqual(
                        trace.get_current_span().get_span_context().trace_id, parent.trace_id
                    )
                self.assertEqual(
                    trace.get_current_span(extract_trace_context(carrier))
                    .get_span_context()
                    .span_id,
                    parent.span_id,
                )
        spans = {span.name: span for span in exporter.get_finished_spans()}
        self.assertEqual(spans["runner"].parent.span_id, spans["parent"].context.span_id)
        self.assertIn(
            b'service_operations_total{operation="order.create",outcome="failed"} 1.0',
            generate_latest(metrics.business_registry),
        )
        self.assertNotIn("never emitted", "".join(s.to_json() for s in spans.values()))

    async def test_failure_isolation(self):
        adapter = Mock()
        adapter.start.side_effect = RuntimeError("down")
        adapter.operation.side_effect = RuntimeError("down")
        adapter.correlation.side_effect = RuntimeError("down")
        observer = Observability(adapter, adapter, adapter)
        err = ValueError("original")

        @observer.observe_operation("operation")
        async def broken():
            raise err

        with self.assertRaises(ValueError) as caught:
            await broken()
        self.assertIs(caught.exception, err)

    def test_label_budget(self):
        m = Metrics(Config("test", max_operations=1))
        m.operation("one", "success", 0.1)
        m.operation("two", "success", 0.1)
        self.assertIn(b'operation="overflow"', generate_latest(m.business_registry))
        self.assertNotIn(b'operation="two"', generate_latest(m.business_registry))

    async def test_queued_stderr_logging_and_filtering(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        from orbelis import create_observer, lifespan

        observer = create_observer(config=Config("runtime", log_stream="stderr"))
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            async with lifespan(observer):
                observer.log_event(
                    "test.event", operation="runtime.invoke", payload="private-payload"
                )
        self.assertEqual(out.getvalue(), "")
        self.assertIn("runtime.invoke", err.getvalue())
        self.assertNotIn("private-payload", err.getvalue())

    def test_http_middleware_exposes_bounded_route_metrics(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from orbelis import create_observer, instrument, lifespan

        exporter = InMemorySpanExporter()
        observer = create_observer(config=Config("service"), exporter=exporter)
        app = FastAPI(lifespan=lambda app: lifespan(observer))
        instrument(app, observer)

        @app.get("/items/{item_id}")
        async def item(item_id: str):
            return {"ok": True}

        with TestClient(app) as client:
            result = client.get("/items/private-value?token=secret")
            self.assertEqual(result.status_code, 200)
            self.assertIn("x-trace-id", result.headers)
            body = client.get("/metrics").text
        self.assertIn('route="/items/{item_id}"', body)
        self.assertIn(
            'service_http_response_duration_seconds_count{method="GET",outcome="success",route="/items/{item_id}"} 1.0',
            body,
        )
        self.assertNotIn("private-value", body)
        spans = exporter.get_finished_spans()
        self.assertEqual([s.name for s in spans], ["GET /items/{item_id}"])
        self.assertNotIn("secret", spans[0].to_json())

    def test_queue_overflow_and_label_budget_concurrency(self):
        from concurrent.futures import ThreadPoolExecutor
        from orbelis.logging import EventLog
        from orbelis.metrics import LabelBudget

        dropped = []
        log = EventLog(Config("test", log_queue_size=1), on_drop=lambda: dropped.append(1))
        log.emit("first", "INFO")
        log.emit("second", "INFO")
        self.assertEqual(log.queue.qsize(), 1)
        self.assertEqual(dropped, [1])
        budget = LabelBudget(4)
        with ThreadPoolExecutor(max_workers=8) as pool:
            values = list(pool.map(budget.normalize, [f"operation.{i}" for i in range(100)]))
        self.assertLessEqual(len(set(values)), 5)
        self.assertIn("overflow", values)

    async def test_exporter_start_failure_does_not_block_work(self):
        from unittest.mock import patch
        from orbelis import create_observer, lifespan

        observer = create_observer(config=Config("test"))
        with (
            patch.dict(
                "os.environ", {"OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://unavailable/v1/traces"}
            ),
            patch(
                "orbelis.tracing.OTLPSpanExporter", side_effect=RuntimeError("exporter unavailable")
            ),
        ):
            async with lifespan(observer):

                @observer.observe_operation("order.create")
                async def create():
                    return {"ok": True}

                self.assertEqual(await create(), {"ok": True})

    async def test_extended_metrics_contract(self):
        from orbelis import create_observer

        observer = create_observer(config=Config("test"))
        adapter = observer.metrics.adapter

        @observer.observe_operation("call", dependency="catalog")
        async def work():
            self.assertEqual(adapter.extended.dep_active.labels("catalog")._value.get(), 1)
            self.assertEqual(adapter.extended.operation_active.labels("call")._value.get(), 1)
            raise TimeoutError("private detail")

        with self.assertRaises(TimeoutError):
            await work()
        ex = adapter.extended
        self.assertEqual(ex.dep_active.labels("catalog")._value.get(), 0)
        self.assertEqual(ex.operation_active.labels("call")._value.get(), 0)
        ex.retry("catalog", "timeout")
        ex.circuit_state("catalog", "open")
        ex.circuit_rejected("catalog")
        ex.pool_snapshot("postgres", 3, 10)
        ex.execution_change("worker", 1)
        ex.execution("worker", "success", 0.25, True)
        ex.execution_change("worker", -1)
        ex.execution_capacity("runtime", 4)
        ex.execution_wait("runtime", 0.01)
        ex.cache_lookup("product-cache", True)
        raw = generate_latest(adapter.business_registry).decode()
        for expected in (
            'service_dependency_requests_total{dependency="catalog",outcome="timeout"} 1.0',
            'service_dependency_retries_total{dependency="catalog",reason="timeout"} 1.0',
            'service_circuit_breaker_state{dependency="catalog"} 1.0',
            'service_connection_pool_used{pool="postgres"} 3.0',
            'service_connection_pool_capacity{pool="postgres"} 10.0',
            'service_executions_total{kind="worker",outcome="success"} 1.0',
            'service_execution_cold_starts_total{kind="worker"} 1.0',
            'service_execution_capacity{pool="runtime"} 4.0',
            'service_cache_lookups_total{cache="product-cache",outcome="hit"} 1.0',
        ):
            self.assertIn(expected, raw)
        self.assertNotIn("private detail", raw)
        http = generate_latest(adapter.http_registry).decode()
        self.assertIn("python_gc_objects_collected_total", http)
        self.assertIn("python_info", http)

    def test_custom_prefix_and_selected_profiles(self):
        from unittest.mock import patch

        config = Config(
            "shop-api", metric_prefix="shop", profiles=frozenset({"http", "dependencies"})
        )
        metrics = Metrics(config)
        metrics.request("GET", "/health", 200, 0.1)
        metrics.extended.dependency("redis", "success", 0.2)
        metrics.extended.execution("worker", "success", 0.3, True)
        metrics.operation("test", "success", 0.1)
        http = generate_latest(metrics.http_registry).decode()
        business = generate_latest(metrics.business_registry).decode()
        self.assertIn("shop_http_requests_total", http)
        self.assertIn("shop_dependency_requests_total", business)
        self.assertNotIn("service_", http + business)
        self.assertNotIn("shop_executions", business)
        self.assertNotIn("shop_operations", business)
        self.assertNotIn("python_info", http)
        with patch.dict(
            "os.environ",
            {
                "OBSERVABILITY_METRIC_PREFIX": "custom",
                "OBSERVABILITY_METRIC_PROFILES": "http,database",
            },
        ):
            c = Config.from_env()
            self.assertEqual(c.metric_prefix, "custom")
            self.assertEqual(c.profiles, frozenset({"http", "database"}))

    def test_invalid_configuration_fails_before_registering(self):
        with self.assertRaises(ValueError):
            Config("test", metric_prefix="bad-prefix")
        with self.assertRaises(ValueError):
            Config("test", profiles=frozenset({"invalid"}))

    def test_default_outcome_has_no_domain_assumptions(self):
        from orbelis import create_observer

        observer = create_observer(config=Config("billing"))

        @observer.observe_operation("billing.result")
        def result():
            return {"ok": False}

        self.assertEqual(result(), {"ok": False})
        raw = generate_latest(observer.metrics.adapter.business_registry)
        self.assertIn(
            b'service_operations_total{operation="billing.result",outcome="success"} 1.0', raw
        )

    def test_arbitrary_workload_and_cache_names_are_bounded(self):
        metrics = Metrics(Config("worker", max_operations=2))
        for name in ("invoice", "email", "third"):
            metrics.execution(name, "success", 0.1)
            metrics.cache_lookup(name, True)
        raw = generate_latest(metrics.business_registry).decode()
        self.assertIn('kind="invoice"', raw)
        self.assertIn('cache="email"', raw)
        self.assertIn('kind="overflow"', raw)
        self.assertIn('cache="overflow"', raw)
        self.assertNotIn('"third"', raw)
