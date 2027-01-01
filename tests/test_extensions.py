import asyncio
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine
from orbelis import (
    Config,
    IntegrationMonitor,
    bind_context,
    classify_error,
    create_observer,
    credential_state,
    instrument,
    instrument_sqlalchemy,
    lifespan,
)


class Extensions(IsolatedAsyncioTestCase):
    def setUp(self):
        self.exporter = InMemorySpanExporter()
        self.obs = create_observer(
            config=Config("shop", metric_prefix="shop", extra_log_fields={"plan"}),
            exporter=self.exporter,
        )
        self.sample = self.obs.metrics.adapter.business_registry.get_sample_value

    def test_registration(self):
        b = create_observer(config=Config("worker", max_business_series=1)).business
        count = b.counter("jobs", "Processed jobs", labels=("kind",))
        self.assertTrue(count.record(kind="first"))
        self.assertFalse(count.record(kind="second"))
        self.assertTrue(count.record(kind="first"))
        self.assertFalse(count.record(wrong="first"))
        self.assertFalse(count.record(kind=""))
        self.assertFalse(count.record(-1, kind="first"))
        self.assertTrue(b.histogram("weight", "Weight", buckets=[1, 5]).record(2))
        self.assertFalse(b.gauge("cost", "Cost").record(float("nan")))
        with self.assertRaises(ValueError):
            b.counter("bad-name", "bad")
        for field in ["trace_id", "api_key", "access_token", "password"]:
            with self.assertRaises(ValueError):
                Config("worker", extra_log_fields={field})
        disabled = create_observer(config=Config("off", profiles=frozenset()))
        self.assertFalse(disabled.business.counter("jobs", "Jobs").record())

    def test_request(self):
        events = []

        async def hook(event):
            events.append(event)
            raise RuntimeError("sensitive")

        app = FastAPI(lifespan=lambda app: lifespan(self.obs))

        @app.get("/items/{item}")
        def read(item: str, request: Request):
            if item == "a":
                self.assertTrue(bind_context(request.scope, plan="gold", account="private"))
            return "ok"

        instrument(app, self.obs, on_response=hook)
        out = StringIO()
        with redirect_stdout(out), TestClient(app) as client:
            for item in ("a", "b"):
                self.assertEqual(
                    client.get("/items/" + item, headers={"plan": "fake"}).json(), "ok"
                )
        self.assertEqual(events[0].context["account"], "private")
        self.assertEqual(events[0].route, "/items/{item}")
        self.assertEqual(events[1].context, {})
        with self.assertRaises(TypeError):
            events[0].context["plan"] = "new"
        self.assertFalse(bind_context({}, plan="foo"))
        self.assertIn("gold", out.getvalue())
        self.assertNotIn("private", out.getvalue())
        self.assertNotIn("sensitive", out.getvalue())
        self.assertEqual(self.exporter.get_finished_spans()[0].attributes["app.plan"], "gold")

    async def test_sql(self):
        engine = create_engine("sqlite://")
        other = create_async_engine("sqlite+aiosqlite://")
        async with lifespan(self.obs):
            with engine.connect() as conn:
                with instrument_sqlalchemy(engine, self.obs), self.obs.tracing.start("parent"):
                    with self.assertRaises(ValueError), instrument_sqlalchemy(engine, self.obs):
                        pass
                    conn.execute(text("select :value"), {"value": "private"})
                    with self.assertRaises(OperationalError):
                        conn.execute(text("select * from private"))
                conn.execute(text("select 2"))
            with instrument_sqlalchemy(other, self.obs):
                async with other.connect() as conn:
                    await conn.execute(text("select 1"))
        await other.dispose()
        engine.dispose()
        spans = self.exporter.get_finished_spans()
        self.assertEqual(len(spans), 4)
        self.assertEqual(spans[0].parent.span_id, spans[2].context.span_id)
        self.assertFalse(spans[1].status.is_ok)
        self.assertNotIn("private", "".join(span.to_json() for span in spans))

    async def test_resources(self):
        m = IntegrationMonitor(self.obs, dimensions=("resource",))
        base = dict(provider="mail", resource="r1")
        with m.lifecycle(stage="create", **base) as result:
            result.response(429)
        self.assertEqual(
            self.sample(
                "shop_integration_lifecycle_total",
                dict(**base, stage="create", outcome="failed", error_class="rate_limit"),
            ),
            1,
        )
        with m.operation(operation="send", **base):
            self.assertEqual(
                self.sample("shop_integration_in_flight", dict(**base, source="operation")), 1
            )
        self.assertEqual(
            self.sample("shop_integration_in_flight", dict(**base, source="operation")), 0
        )
        self.assertTrue(m.quota(**base, used=8, limit=10))
        self.assertEqual(self.sample("shop_integration_quota_used_ratio", base), 0.8)
        self.assertFalse(m.quota(**base, used=8, limit=0))
        now = datetime.now(timezone.utc)
        for days, state in [(8, "active"), (7, "expiring"), (0, "expired")]:
            self.assertEqual(
                m.credential(**base, expires_at=now + timedelta(days=days), now=now), state
            )
        self.assertEqual(
            self.sample("shop_integration_credential_state", dict(**base, state="active")), 0
        )
        self.assertEqual(credential_state(None), "unknown")
        self.assertEqual(credential_state(None, revoked=True), "revoked")
        with self.assertRaises(ValueError):
            credential_state(datetime.now())
        self.assertTrue(await m.probe(**base, check=lambda: asyncio.sleep(0, True)))
        self.assertFalse(await m.probe(**base, check=lambda: asyncio.sleep(1), timeout=0.001))
        self.assertEqual(self.sample("shop_integration_probe_success", base), 0)
        self.assertEqual(
            self.sample(
                "shop_integration_operations_total",
                dict(
                    **base,
                    operation="connectivity",
                    source="probe",
                    outcome="failed",
                    error_class="timeout",
                ),
            ),
            1,
        )

        async def cancel():
            raise asyncio.CancelledError()

        with self.assertRaises(asyncio.CancelledError):
            await m.probe(**base, check=cancel)

    def test_backend(self):
        backend = Mock()
        backend.counter.return_value.record.side_effect = RuntimeError("offline")
        m = IntegrationMonitor(
            create_observer("worker", business=backend),
            classifier=lambda error, status: "authentication",
        )
        with self.assertRaisesRegex(ValueError, "original"):
            with m.operation("queue", "read"):
                raise ValueError("original")
        self.assertEqual(
            backend.counter.return_value.record.call_args.kwargs["error_class"], "authentication"
        )
        for status, label in [
            (401, "authentication"),
            (403, "permission"),
            (504, "timeout"),
            (500, "provider"),
            (400, "client"),
            (None, "unknown"),
        ]:
            self.assertEqual(classify_error(status=status), label)
        self.assertEqual(classify_error(ConnectionError()), "network")
