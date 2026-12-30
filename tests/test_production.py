"""Concurrent, worker and failure-mode tests using synthetic data only."""

import asyncio
from collections import Counter
from contextlib import redirect_stdout
import os
import subprocess
import sys
import tempfile
from threading import Event
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from prometheus_client import generate_latest
from prometheus_client.parser import text_string_to_metric_families

from orbelis import Config, create_observer, instrument, lifespan
from orbelis.middleware import RequestTelemetry


def samples(raw, name, labels=None):
    if isinstance(raw, bytes):
        raw = raw.decode()
    return [
        s.value
        for f in text_string_to_metric_families(raw)
        for s in f.samples
        if s.name == name
        and (labels is None or all(s.labels.get(k) == v for k, v in labels.items()))
    ]


class DiscardOutput:
    def write(self, text):
        return len(text)

    def flush(self):
        pass


class ProductionTests(IsolatedAsyncioTestCase):
    async def test_concurrent_requests_and_measured_capacity(self):
        observer = create_observer(config=Config("load", log_queue_size=64))
        app = FastAPI(lifespan=lambda app: lifespan(observer))
        instrument(app, observer)
        slots = asyncio.Semaphore(12)
        peak = 0
        current = 0

        @observer.observe_operation("work", dependency="synthetic")
        async def op():
            nonlocal peak, current
            before = asyncio.get_running_loop().time()
            async with slots:
                observer.metrics.execution_wait(
                    "worker", asyncio.get_running_loop().time() - before
                )
                current += 1
                peak = max(peak, current)
                observer.metrics.pool_snapshot("worker", current, 12)
                observer.metrics.execution_change("worker", 1)
                try:
                    await asyncio.sleep(0.002)
                    return {"ok": True}
                finally:
                    current -= 1
                    observer.metrics.pool_snapshot("worker", current, 12)
                    observer.metrics.execution_change("worker", -1)

        @app.get("/work")
        async def work():
            return await op()

        with redirect_stdout(DiscardOutput()):
            async with lifespan(observer):
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:

                    async def hit():
                        return (await client.get("/work")).status_code

                    statuses = []
                    for _ in range(10):
                        statuses.extend(await asyncio.gather(*(hit() for _ in range(100))))
                    body = (await client.get("/metrics")).text
        self.assertEqual(Counter(statuses), {200: 1000})
        self.assertEqual(peak, 12)
        self.assertEqual(
            samples(body, "service_http_requests_total", {"status": "200", "route": "/work"}),
            [1000],
        )
        self.assertEqual(
            samples(body, "service_operations_total", {"operation": "work", "outcome": "success"}),
            [1000],
        )
        self.assertEqual(samples(body, "service_http_in_flight"), [0])
        self.assertEqual(samples(body, "service_operations_in_flight", {"operation": "work"}), [0])
        self.assertEqual(samples(body, "service_executions_in_flight", {"kind": "worker"}), [0])
        self.assertEqual(samples(body, "service_connection_pool_used", {"pool": "worker"}), [0])
        self.assertEqual(
            samples(body, "service_connection_pool_capacity", {"pool": "worker"}), [12]
        )
        self.assertEqual(
            samples(body, "service_execution_wait_duration_seconds_count", {"pool": "worker"}),
            [1000],
        )

    async def test_operation_cancellation_and_timeout(self):
        observer = create_observer("cancel")
        started = asyncio.Event()

        @observer.observe_operation("cancel", dependency="external")
        async def blocked():
            started.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(blocked())
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        @observer.observe_operation("timeout")
        async def timeout():
            raise TimeoutError("private detail")

        with self.assertRaises(TimeoutError):
            await timeout()

        raw = generate_latest(observer.metrics.adapter.business_registry)
        self.assertEqual(
            samples(
                raw, "service_operations_total", {"operation": "cancel", "outcome": "cancelled"}
            ),
            [1],
        )
        self.assertEqual(
            samples(
                raw, "service_operations_total", {"operation": "timeout", "outcome": "timeout"}
            ),
            [1],
        )
        self.assertEqual(
            samples(raw, "service_dependency_in_flight", {"dependency": "external"}), [0]
        )
        self.assertNotIn(b"private detail", raw)

    async def test_interrupted_stream_not_classified_success(self):
        async def broken(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"part", "more_body": True})
            raise RuntimeError("synthetic failure")

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(msg):
            pass

        observer = create_observer("stream")
        adapter = RequestTelemetry(broken, observer)
        with self.assertRaises(RuntimeError):
            await adapter(
                {"type": "http", "path": "/stream", "method": "GET", "headers": []}, receive, send
            )
        raw = generate_latest(observer.metrics.adapter.http_registry)
        self.assertEqual(
            samples(raw, "service_http_request_interruptions_total", {"reason": "error"}), [1]
        )
        self.assertEqual(
            samples(
                raw, "service_http_response_duration_seconds_count", {"outcome": "interrupted"}
            ),
            [1],
        )
        self.assertFalse(
            samples(raw, "service_http_response_duration_seconds_count", {"outcome": "success"})
        )
        self.assertEqual(samples(raw, "service_http_in_flight"), [0])

    async def test_slow_failing_exporter_does_not_block_operations(self):
        started = Event()
        release = Event()

        class FailingExporter(SpanExporter):
            def export(self, spans):
                started.set()
                release.wait(5)
                return SpanExportResult.FAILURE

            def shutdown(self):
                pass

        with patch.dict(
            os.environ,
            {
                "OTEL_BSP_MAX_EXPORT_BATCH_SIZE": "1",
                "OTEL_BSP_MAX_QUEUE_SIZE": "16",
                "OTEL_BSP_SCHEDULE_DELAY": "20",
            },
        ):
            observer = create_observer(
                config=Config("outage", log_queue_size=4), exporter=FailingExporter()
            )

            @observer.observe_operation("business")
            async def work():
                return 42

            with redirect_stdout(DiscardOutput()):
                async with lifespan(observer):
                    try:
                        self.assertEqual(await work(), 42)
                        self.assertTrue(await asyncio.to_thread(started.wait, 2))
                        results = await asyncio.wait_for(
                            asyncio.gather(*(work() for _ in range(200))), 2
                        )
                        self.assertEqual(results, [42] * 200)
                    finally:
                        release.set()
            raw = generate_latest(observer.metrics.adapter.business_registry)
            self.assertEqual(
                samples(
                    raw, "service_operations_total", {"operation": "business", "outcome": "success"}
                ),
                [201],
            )

    def test_multiprocess_counter_and_live_gauge_aggregation(self):
        worker = """
import os
from orbelis import Config,create_observer
o=create_observer(config=Config("multi"))
for _ in range(3):
    o.metrics.operation("worker","success",0.01)
o.metrics.operation_change("worker",1)
o.metrics.pool_snapshot("pool",1,4)
print(os.getpid())
"""
        scrape = """
from fastapi import FastAPI
from fastapi.testclient import TestClient
from orbelis import Config,create_observer,instrument
o=create_observer(config=Config("multi"))
a=FastAPI()
instrument(a,o)
with TestClient(a) as c:
    print(c.get("/metrics").text)
"""
        cleanup = """
from prometheus_client import multiprocess
import sys
multiprocess.mark_process_dead(int(sys.argv[1]))
"""
        with tempfile.TemporaryDirectory(prefix="observability-multiproc-") as directory:
            env = {
                **os.environ,
                "PROMETHEUS_MULTIPROC_DIR": directory,
                "PYTHONDONTWRITEBYTECODE": "1",
            }

            def child(code, *args):
                return subprocess.run(
                    [sys.executable, "-B", "-c", code, *args],
                    env=env,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=20,
                ).stdout

            a = child(worker).strip()
            b = child(worker).strip()
            self.assertNotEqual(a, b)
            raw = child(scrape)
            self.assertEqual(
                samples(
                    raw, "service_operations_total", {"operation": "worker", "outcome": "success"}
                ),
                [6],
            )
            self.assertEqual(
                samples(raw, "service_operations_in_flight", {"operation": "worker"}), [2]
            )
            self.assertEqual(
                len(samples(raw, "service_connection_pool_capacity", {"pool": "pool"})), 2
            )
            child(cleanup, a)
            raw = child(scrape)
            self.assertEqual(
                samples(
                    raw, "service_operations_total", {"operation": "worker", "outcome": "success"}
                ),
                [6],
            )
            self.assertEqual(
                samples(raw, "service_operations_in_flight", {"operation": "worker"}), [1]
            )
            child(cleanup, b)
            raw = child(scrape)
            self.assertEqual(
                samples(
                    raw, "service_operations_total", {"operation": "worker", "outcome": "success"}
                ),
                [6],
            )
            self.assertFalse(samples(raw, "service_operations_in_flight", {"operation": "worker"}))
            self.assertNotIn("python_info", raw)
