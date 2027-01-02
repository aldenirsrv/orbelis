"""Atomic snapshot and vendor-neutral consumer interface regressions."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
import json
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from orbelis import (
    Config,
    LabelBudget,
    SnapshotGauge,
    correlate_trace_id,
    create_observer,
    instrument,
    lifespan,
    request_correlation_id,
)
from orbelis.testing import metric_samples, metrics_text, sample_value


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.observer = create_observer(
            config=Config("inventory", metric_prefix="shop", max_business_series=2)
        )
        self.snapshot = self.observer.business.snapshot_group(
            SnapshotGauge("count", "Current inventory", ("warehouse",)),
            SnapshotGauge("generation", "Snapshot generation"),
        )

    def sample(self, name, labels=None):
        return sample_value(self.observer, "shop_" + name, labels, business=True)

    def replace(self, generation, warehouse="one"):
        return self.snapshot.replace(
            {
                "count": [(generation, {"warehouse": warehouse})],
                "generation": [(generation, {})],
            }
        )

    def test_atomic_replacement_removes_stale_series_and_retains_zero(self):
        self.assertTrue(self.replace(1))
        self.assertTrue(self.replace(0, "two"))
        self.assertIsNone(self.sample("count", {"warehouse": "one"}))
        self.assertEqual(self.sample("count", {"warehouse": "two"}), 0)
        self.assertEqual(self.sample("generation"), 0)
        self.assertTrue(self.snapshot.replace({"count": [], "generation": [(2, {})]}))
        self.assertIsNone(self.sample("count", {"warehouse": "two"}))

    def test_invalid_replacement_preserves_all_previous_values(self):
        self.assertTrue(self.replace(1))
        for rows in (
            [(2, {"warehouse": "one"}), (2, {"warehouse": "one"})],
            [(2, {"warehouse": "one"}), (2, {"warehouse": "two"}), (2, {"warehouse": "three"})],
            [(float("nan"), {"warehouse": "one"})],
            [(2, {"unknown": "one"})],
            [(2, {"warehouse": "x" * 129})],
        ):
            self.assertFalse(self.snapshot.replace({"count": rows, "generation": [(9, {})]}))
            self.assertEqual(self.sample("generation"), 1)
            self.assertEqual(self.sample("count", {"warehouse": "one"}), 1)
        self.assertFalse(self.snapshot.replace({"generation": [(9, {})]}))

    def test_concurrent_scrapes_never_mix_generations(self):
        self.assertTrue(self.replace(0))

        def write():
            for generation in range(100):
                self.assertTrue(self.replace(generation))

        def read():
            for _ in range(100):
                values = metric_samples(metrics_text(self.observer, business=True))
                self.assertEqual(
                    values[("shop_generation", ())], values[("shop_count", (("warehouse", "one"),))]
                )

        with ThreadPoolExecutor(max_workers=3) as pool:
            for future in (pool.submit(write), pool.submit(read), pool.submit(read)):
                future.result()

    def test_registration_collision_and_disabled_profiles(self):
        with self.assertRaises(ValueError):
            self.observer.business.gauge("generation", "Duplicate")
        disabled = create_observer(config=Config("off", profiles={"http"}))
        snap = disabled.business.snapshot_group(SnapshotGauge("count", "Count"))
        self.assertFalse(snap.replace({"count": [(1, {})]}))
        self.assertNotIn("service_count", metrics_text(disabled, business=True))

    def test_multiprocess_rejected_and_reserved_label_budget(self):
        with patch.dict(os.environ, {"PROMETHEUS_MULTIPROC_DIR": "/unused"}):
            with self.assertRaises(ValueError):
                self.observer.business.snapshot_group(SnapshotGauge("other", "Other"))
        budget = LabelBudget(1, reserved=("unknown",))
        self.assertEqual(budget.normalize("unknown"), "unknown")
        self.assertEqual(budget.normalize("one"), "one")
        self.assertEqual(budget.normalize("two"), "overflow")
        self.assertEqual(budget.normalize("one"), "one")


class ConsumerTests(unittest.TestCase):
    def test_private_metrics_and_untraced_request_correlation(self):
        config = Config("service", correlate_untraced_requests=True, log_failed_probes=True)
        observer = create_observer(config=config)
        observer.business.counter("private", "Business").record()
        app = FastAPI(lifespan=lambda _: lifespan(observer))
        instrument(app, observer, include_business=False)

        @app.get("/items")
        async def items():
            return {}

        @app.get("/readyz")
        async def ready():
            from fastapi import HTTPException

            raise HTTPException(503)

        logs = StringIO()
        with (
            patch.dict(os.environ, {"OTEL_SDK_DISABLED": "true"}),
            redirect_stdout(logs),
            TestClient(app) as client,
        ):
            response = client.get("/items", headers={"X-Trace-ID": "untrusted"})
            request_id = response.headers["X-Request-ID"]
            self.assertEqual(response.headers["X-Trace-ID"], request_id)
            self.assertNotEqual(request_id, "untrusted")
            self.assertEqual(len(request_id), 32)
            self.assertNotIn("service_private_total", client.get("/metrics").text)
            self.assertEqual(client.get("/readyz").status_code, 503)
        events = [json.loads(line) for line in logs.getvalue().splitlines()]
        self.assertTrue(
            any(e["event"] == "http.request" and e.get("request_id") == request_id for e in events)
        )
        self.assertTrue(any(e["event"] == "probe.failed" for e in events))
        self.assertIn("service_private_total", metrics_text(observer, business=True))
        self.assertIsNone(correlate_trace_id({}, response.headers))
        self.assertEqual(request_correlation_id({"orbelis.request_id": request_id}), request_id)

    def test_trace_evidence_is_verified(self):
        trace_id = "0123456789abcdef" * 2
        request = {"traceparent": f"00-{trace_id}-0123456789abcdef-01"}
        self.assertEqual(correlate_trace_id(request, {"X-Trace-ID": trace_id}), trace_id)
        self.assertIsNone(correlate_trace_id(request, {"X-Trace-ID": "f" * 32}))
        self.assertIsNone(correlate_trace_id({"traceparent": "invalid"}, {"X-Trace-ID": trace_id}))
        self.assertIsNone(correlate_trace_id(request, {"X-Trace-ID": trace_id}, "e" * 32))
