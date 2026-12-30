"""Bounded localhost-only multiprocess smoke benchmark with simulated OTLP outage.

Run from a clean environment with the package and its test extra installed:
    python examples/load_test.py

No external collector or existing application is used.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, ProxyHandler, build_opener

from prometheus_client.parser import text_string_to_metric_families

APP = """import os
from fastapi import FastAPI
from orbelis import Config,create_observer,instrument,lifespan
observer=create_observer(config=Config("observability-load",log_queue_size=32,metric_prefix="load_test"))
app=FastAPI(lifespan=lambda app:lifespan(observer))
instrument(app,observer)
@observer.observe_operation("load")
async def operation():
    return os.getpid()
@app.get("/healthz")
async def health():
    return {"ready":True}
@app.get("/work")
async def work():
    return {"pid":await operation()}
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def benchmark(requests, concurrency):
    # Reserve, but do not listen on, the intentionally unavailable OTLP port.
    with (
        tempfile.TemporaryDirectory(prefix="observability-load-") as temp,
        socket.socket() as outage,
    ):
        outage.bind(("127.0.0.1", 0))
        p = Path(temp)
        (p / "metrics").mkdir()
        (p / "loadapp.py").write_text(APP)
        port = free_port()
        local = f"http://127.0.0.1:{port}"
        env = {k: v for k, v in os.environ.items() if not k.startswith("OTEL_")}
        # Interpret a relative PYTHONPATH from the caller before changing cwd.
        if env.get("PYTHONPATH"):
            env["PYTHONPATH"] = os.pathsep.join(
                str(Path(part or ".").resolve()) for part in env["PYTHONPATH"].split(os.pathsep)
            )
        env.update(
            PROMETHEUS_MULTIPROC_DIR=str(p / "metrics"),
            PYTHONDONTWRITEBYTECODE="1",
            OTEL_SDK_DISABLED="false",
            OTEL_SERVICE_NAME="observability-load",
            OTEL_TRACES_SAMPLER="always_on",
            OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=f"http://127.0.0.1:{outage.getsockname()[1]}/v1/traces",
            OTEL_EXPORTER_OTLP_TRACES_TIMEOUT="1",
            OTEL_BSP_MAX_QUEUE_SIZE="128",
            OTEL_BSP_MAX_EXPORT_BATCH_SIZE="32",
            OTEL_BSP_SCHEDULE_DELAY="100",
        )

        def get(path):
            started = time.perf_counter()
            opener = build_opener(ProxyHandler({}))
            with opener.open(
                Request(local + path, headers={"Connection": "close"}), timeout=8
            ) as response:
                data = response.read()
                status = response.status
            return status, data, (time.perf_counter() - started) * 1000

        with (p / "test.log").open("w+") as logs:
            server = subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "uvicorn",
                    "loadapp:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--workers",
                    "2",
                    "--no-access-log",
                ],
                cwd=temp,
                env=env,
                stdout=logs,
                stderr=logs,
                start_new_session=True,
            )
            try:
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    try:
                        if get("/healthz")[0] == 200:
                            break
                    except OSError:
                        time.sleep(0.2)
                else:
                    raise RuntimeError("Synthetic server did not start")
                start = time.perf_counter()
                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    replies = list(pool.map(lambda _: get("/work"), range(requests)))
                duration = time.perf_counter() - start
                pids = {json.loads(body)["pid"] for _, body, _ in replies}
                latency = sorted(ms for _, _, ms in replies)
                if not all(code == 200 for code, _, _ in replies) or len(pids) != 2:
                    raise AssertionError("Expected successful requests across two workers")
                raw = get("/metrics")[1].decode()

                def values(name):
                    return [
                        s.value
                        for family in text_string_to_metric_families(raw)
                        for s in family.samples
                        if s.name == name
                    ]

                if values("load_test_operations_total") != [float(requests)] or values(
                    "load_test_http_in_flight"
                ) != [0.0]:
                    raise AssertionError("Aggregated counter or in-flight gauge mismatch")
                time.sleep(1.2)
                logs.flush()
                logs.seek(0)
                logtext = logs.read().lower()
                refused = any(
                    term in logtext
                    for term in (
                        "connection refused",
                        "failed to export",
                        "failed to establish a new connection",
                        "transient error",
                        "connectionerror",
                    )
                )
                if not refused:
                    raise AssertionError("Expected an actual local exporter failure")
                return {
                    "requests": requests,
                    "successes": requests,
                    "workers": 2,
                    "concurrency": concurrency,
                    "aggregated_operations": requests,
                    "in_flight_after_load": 0,
                    "duration_s": round(duration, 3),
                    "requests_per_second": round(requests / duration, 1),
                    "p50_ms": round(statistics.median(latency), 2),
                    "p95_ms": round(latency[max(0, int(requests * 0.95) - 1)], 2),
                    "p99_ms": round(latency[max(0, int(requests * 0.99) - 1)], 2),
                    "actual_otlp_connection_failure_observed": refused,
                }
            finally:
                try:
                    os.killpg(server.pid, signal.SIGTERM)
                    server.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(server.pid, signal.SIGKILL)
                    server.wait(timeout=5)
                except ProcessLookupError:
                    pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=1000)
    parser.add_argument("--concurrency", type=int, default=32)
    args = parser.parse_args()
    if not 100 <= args.requests <= 10000 or not 1 <= args.concurrency <= 64:
        parser.error("Use 100–10000 requests and concurrency 1–64")
    print(json.dumps(benchmark(args.requests, args.concurrency), indent=2))
