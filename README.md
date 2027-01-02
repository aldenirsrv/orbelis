# Orbelis

**Instrument once. Observe anywhere.**

Vendor-neutral observability instrumentation for Python services and distributed systems.

Orbelis gives application developers one API for HTTP telemetry, business operations,
dependency calls, execution workloads and structured events. Build on open standards,
correlate metrics, traces and logs, and choose your monitoring backend independently
of your application code.

[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://www.apache.org/licenses/LICENSE-2.0)
[![PyPI](https://img.shields.io/pypi/v/orbelis)](https://pypi.org/project/orbelis/)

```bash
python -m pip install orbelis
```

[Application metrics, verified request context, database tracing and resource monitoring](docs/extensions.md)

## Why Orbelis?

Observability should be an application capability, not a dependency on a particular
monitoring vendor. Orbelis combines a small, decorator-first API with automatic
HTTP instrumentation and explicit hooks for the application signals that generic
HTTP middleware cannot infer.

- **Open standards:** Prometheus exposition, OpenTelemetry OTLP/HTTP tracing,
  W3C trace context and structured JSON events.
- **Simple instrumentation:** one observer per process; FastAPI and Starlette
  middleware; synchronous and asynchronous operation decorators.
- **Operational visibility:** Google's Four Golden Signals, dependency latency,
  retries, circuit breakers, connection pools, cache behavior and execution
  capacity.
- **Designed for reliability:** bounded logging queues, fail-open telemetry adapters,
  configurable label budgets, worker aggregation and graceful lifecycle management.
- **Independent of infrastructure:** run locally, in containers, or on Kubernetes;
  select destinations using collectors and backend configuration.
- **Extensible:** application-owned OpenTelemetry providers and custom compatible
  adapters are supported.

Orbelis is an instrumentation library. It does not deploy a monitoring stack,
enforce rate limits or budgets, run retries, schedule workloads or replace
infrastructure monitoring.

## Quick start

Requires Python 3.11 or newer. FastAPI and Uvicorn are application dependencies,
not required by Orbelis itself.

```bash
python -m pip install orbelis fastapi uvicorn
```

Create `app.py`:

```python
from contextlib import asynccontextmanager

from fastapi import FastAPI
from orbelis import create_observer, instrument, lifespan

observer = create_observer("orders-api")


@asynccontextmanager
async def app_lifespan(app):
    async with lifespan(observer):
        yield


app = FastAPI(lifespan=app_lifespan)
instrument(app, observer)


@observer.observe_operation("order.validate")
def validate_order():
    return {"ok": True}


@app.get("/orders/{order_id}")
async def get_order(order_id: str):
    result = validate_order()
    observer.log_event("order.validated", operation="order.validate")
    return result
```

Run and exercise the service:

```bash
uvicorn app:app --host 127.0.0.1 --port 8000

# In a second terminal:
curl http://127.0.0.1:8000/orders/demo
curl http://127.0.0.1:8000/metrics
```

You now have HTTP and business-operation metrics, process metrics where
supported, and structured application events. The HTTP route is recorded as
`/orders/{order_id}`, not the raw request path. Metric names include a configurable
prefix (default `service_`), such as `service_http_requests_total` and
`service_operations_total`.

To enable trace export, set the collector endpoint before starting the app:

```bash
export OTEL_SERVICE_NAME=orders-api
export OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://localhost:4318/v1/traces
uvicorn app:app --host 127.0.0.1 --port 8000
```

This assumes a reachable OpenTelemetry Collector listening on port 4318.
Tracing export is optional; use authenticated TLS endpoints in production.

## Architecture

```text
                   Python application
                           |
            +--------------+--------------+
            |             Orbelis         |
            | HTTP middleware / decorators|
            | explicit metrics / events   |
            +-------+----------+----------+
                    |          |          |
               Prometheus    OTLP/HTTP   JSON events
                /metrics      traces     stdout/stderr
                    |          |          |
                    v          v          v
              Metrics      OpenTelemetry  Log agent /
              collector      Collector    Collector
                    |          |          |
                    v          v          v
              Metrics       Trace        Log
              backend       backend      backend
                    |          |          |
                    +----------+----------+
                               |
                      Dashboards / alerts
```

The application owns its instrumentation; collectors handle routing,
authentication, transformations, batching and forwarding as configured.
Each signal can use a different backend, including self-hosted and managed
services. See the [OpenTelemetry Collector documentation](https://opentelemetry.io/docs/collector/)
for exporter and deployment options.

## Compatibility

Orbelis decouples instrumentation from backend selection through the
Prometheus, OTLP and structured-log contracts.

| Resource | Implemented / verified baseline | Compatible alternatives (validation required) |
| --- | --- | --- |
| Metrics | Prometheus | Grafana Mimir, VictoriaMetrics, Thanos, AWS CloudWatch, Google Cloud Monitoring, Azure Monitor |
| Traces | OpenTelemetry Collector, Grafana Tempo | Jaeger, Zipkin, AWS X-Ray, Google Cloud Trace, Azure Application Insights, Honeycomb |
| Logs | Structured JSON, OpenTelemetry Collector, Grafana Loki | Elasticsearch, OpenSearch, AWS CloudWatch Logs, Google Cloud Logging, Azure Monitor Logs, Splunk |
| Dashboards | Grafana dashboard templates; PromQL/LogQL queries tested | Grafana Cloud, Datadog, New Relic, Dynatrace, Elastic Observability, Coralogix, Sumo Logic |
| AI observability | Not implemented natively in Orbelis core; can coexist with Langfuse via a separately configured LiteLLM gateway | Langfuse, Arize Phoenix, LangSmith, MLflow, Weave (future AI integration candidates) |

**Compatibility scope:** the baseline metrics, trace and log pipelines have been
tested with a synthetic workload in a local Kubernetes environment. Other
destinations are architectural candidates, not certified or bundled integrations.
They require suitable collectors/exporters, supported backend versions,
authentication and validation of signal mappings. Dashboards and alert queries
may need to be recreated for non-Grafana backends.

| Signal | Integration contract |
| --- | --- |
| Metrics | Prometheus scrape at `/metrics`; a collector or remote-write pipeline can forward/translate samples |
| Traces | OTLP over HTTP/protobuf; W3C trace propagation across instrumented boundaries |
| Logs | JSON lines on stdout or stderr; a log agent collects, parses and forwards the records |
| Dashboard and alert rules | PromQL/LogQL examples and classic Grafana JSON templates; provision separately |

For cloud platforms, the [OpenTelemetry Collector components](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/exporter)
provide a starting point for verifying appropriate exporters. The SDK itself
does not require a cloud account, Grafana, Loki, Tempo, LiteLLM or an AI provider.

## Instrument your application

### Business operations

`observe_operation` works with synchronous and asynchronous functions.
Supply an outcome classifier if a domain failure is represented by a normal
return, rather than an exception.

```python
@observer.observe_operation(
    "payment.authorize",
    outcome_classifier=lambda result: "success" if result["ok"] else "failed",
)
async def authorize_payment():
    return {"ok": True}
```

A normal return is successful by default. Exceptions and cancellations propagate
to the caller; the instrumentation records their outcome. For generators,
instrument consumption using an explicit context:

```python
with observer.operation("report.export") as finish:
    # Consume the stream here.
    finish("success")
```

### Outbound HTTP calls

The asynchronous client decorator propagates trace context and observes
dependency latency and response status. The wrapped callable must accept a
`headers` keyword. For this example, install `httpx` separately.

```python
import httpx


@observer.observe_client("catalog.read", dependency="catalog")
async def fetch_catalog(url: str, headers=None):
    async with httpx.AsyncClient(timeout=5.0) as client:
        return await client.get(url, headers=headers)
```

Responses without a valid HTTP status are classified as unknown. The wrapper
returns the original result; it does not retry the request or manage the
application's connection pool.

### Resilience, resource and execution hooks

Record these values at actual application decision or measurement boundaries:

| API on `observer.metrics` | What it observes |
| --- | --- |
| `retry(name, reason)` | An additional attempt actually started |
| `circuit_state(name, state)` | Circuit breaker state (closed, open, half_open) |
| `circuit_rejected(name)` | Rejected request |
| `pool_snapshot(name, used, capacity)` | Measured connection pool saturation |
| `pool_callbacks_register(name, used, capacity)` | Single-process pool measurement callbacks |
| `execution_change(kind, delta)` | Active workloads; decrement in a finally block |
| `execution(kind, result, seconds, cold_start=None)` | Terminal workload outcome and duration |
| `execution_capacity(pool, capacity)` | Known concurrent capacity |
| `execution_wait(pool, seconds)` | Actual time waiting for admission |
| `cache_lookup(cache, hit, count=1)` | Observed cache hit or miss |

The library observes resilience policies implemented by your application. It
does not implement exponential backoff, jitter, circuit breaking, queues or
autoscaling on your behalf.

### Structured events and tracing

```python
observer.log_event(
    "catalog.retry",
    level="WARN",
    connector="catalog",
    attempt=2,
    error_type="TimeoutError",
)
```

Events include timestamp, service, severity, and trace/span IDs when an active
span is available. Log fields are allowlisted and bounded; never pass secrets,
customer identifiers, prompts or sensitive payloads in allowed values.
Use `capture_trace_context()` and `extract_trace_context(carrier)` when propagating
W3C trace context across trusted, non-HTTP execution boundaries.

## Metrics and the Four Golden Signals

Orbelis exposes 24 application metric families across eight configurable
profiles, plus the standard process/GC collectors in supported single-process
deployments. Names below omit the configurable prefix.

| Golden signal | Example metric | Meaning |
| --- | --- | --- |
| Latency | `http_request_duration_seconds`, `http_response_duration_seconds` | Request duration and duration by terminal outcome |
| Traffic | `http_requests_total` | Request volume |
| Errors | `http_requests_total`, `http_request_interruptions_total` | HTTP failures and incomplete responses |
| Saturation | `http_in_flight`, `execution_capacity`, `connection_pool_used`, `connection_pool_capacity` | Active demand and actual known resource limits |

An interrupted response may have emitted HTTP 200 headers before failing.
Use mutually exclusive response outcomes when defining an availability SLI
so errors and interruptions are not double-counted.

| Metric profile | Coverage |
| --- | --- |
| `http` | HTTP requests, latency, active requests, outcomes, interruptions |
| `process` | Python interpreter, garbage collection and OS process statistics |
| `operations` | Business-operation latency, outcome and concurrency |
| `dependencies` | Dependency calls, latency, retries, active calls and circuit breaker hooks |
| `database` | Connection pool usage and capacity |
| `execution` | Active workloads, terminal outcomes, duration, cold starts, capacity and admission wait |
| `cache` | Cache hits and misses |
| `business` | Application metrics and integration monitoring |
| `telemetry` | Dropped operational logs |

All profiles are enabled by default. Profiles control metric registration,
not tracing or logging. Saturation requires real measurements; use
Kubernetes/node/container exporters for CPU, memory, throttling, restarts,
network and disk metrics. Do not treat missing samples as zero.

For the original methodology, see
[Monitoring Distributed Systems in the Google SRE book](https://sre.google/sre-book/monitoring-distributed-systems/).

## Configuration

Use `Config.from_env()` (the default when a config is not supplied) or
construct an immutable `Config` explicitly.

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `OTEL_SERVICE_NAME` | `unknown-service` | Service identity, unless explicitly provided |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Unset | Full OTLP/HTTP traces endpoint |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Unset | OTLP base endpoint; used if trace-specific endpoint is unset |
| `OTEL_SDK_DISABLED` | Unset | Set to `true` to disable initialization of the private trace provider |
| `OBSERVABILITY_METRIC_PREFIX` | `service` | Metric namespace; empty means no prefix |
| `OBSERVABILITY_METRIC_PROFILES` | All | Comma-separated metric profile names |
| `OBSERVABILITY_EXTRA_LOG_FIELDS` | empty | Additional permitted fields |
| `OBSERVABILITY_MAX_BUSINESS_SERIES` | 256 | Label combinations per instrument per process |
| `OBSERVABILITY_BUSINESS_METRICS_PORT` | `0` | Optional separate business metrics server |
| `OBSERVABILITY_MAX_OPERATION_LABELS` | `256` | Limit for operation-related label budgets |
| `OBSERVABILITY_MAX_ROUTE_LABELS` | `512` | Route label budget |
| `OBSERVABILITY_LOG_STREAM` | `stdout` | Output `stdout` or `stderr` |
| `OBSERVABILITY_LOG_QUEUE_SIZE` | `1024` | Maximum queued log records |

```python
from orbelis import Config, create_observer

observer = create_observer(
    config=Config(
        service_name="payments-api",
        metric_prefix="payments",
        profiles={"http", "process", "operations", "dependencies", "telemetry"},
    )
)
```

If the application already owns an OpenTelemetry tracer provider, pass
`tracer_provider=provider` to `create_observer`. Orbelis reuses the provider
without adding exporters or taking ownership of its shutdown.

## Deployment and operational guidance

### Kubernetes and containers

- Prefer one Python process per pod when practical; scale replicas independently.
- Configure a private Prometheus scrape target or ServiceMonitor for the service.
  By default `/metrics` includes HTTP, process and business metrics. If a separate
  business port is configured, scrape both endpoints.
- Configure the OpenTelemetry Collector with a reachable OTLP/HTTP endpoint.
- Collect the application's JSON logs using the platform's log agent. Configure
  service labels and trace-ID mapping to navigate from logs to traces.
- Set collector sampling, batching, TLS/authentication, retention and resource
  limits appropriate to the deployment. Monitor the telemetry pipeline itself.

### Multiple workers

When multiple workers share a single scrape endpoint, use
[Prometheus Python client multiprocess mode](https://prometheus.github.io/client_python/multiprocess/).

1. Set `PROMETHEUS_MULTIPROC_DIR` **before importing** `prometheus_client`.
   Use a writable directory unique to the application instance, cleared before
   the process-manager master starts (not by each worker).
2. Keep the separate business metrics port disabled.
3. Arrange for the process manager to call
   `prometheus_client.multiprocess.mark_process_dead(worker.pid)` on worker exit,
   for example from Gunicorn's `child_exit` hook.

Counters and histograms aggregate across workers. Active gauges sum living
workers, while breaker and capacity/pool snapshots are retained per living
worker. Without worker-exit cleanup, stale gauge values are possible.
Custom process/GC collectors and pool scrape callbacks are not aggregated in
multiprocess mode; use external infrastructure metrics and explicit pool snapshots.
Label budgets apply per worker.

### Grafana and alerting

The source distribution includes three importable classic Grafana dashboards:

| Dashboard | Focus |
| --- | --- |
| `examples/grafana/service-overview.json` | Four Golden Signals, request health and telemetry health |
| `examples/grafana/workloads-dependencies.json` | Operations, workload capacity, dependencies, retries and cache |
| `examples/grafana/correlated-logs.json` | Service and trace-ID filtering in Loki |

Choose the appropriate datasource, metric prefix and service/job selectors.
The example `examples/prometheusrule.yaml` includes illustrative SLO and health
rules; review latency goals, availability objectives and capacity measurements
before enabling them. These assets are not deployed by installing Orbelis.

## Security and reliability

- Keep metrics endpoints and telemetry collectors private or access-controlled.
- Use stable, bounded metric labels; never use trace IDs, raw URLs, user IDs or
  request payloads as metric dimensions.
- Review event values for sensitive data. Field allowlisting and length caps
  are not a general-purpose redaction or data-loss-prevention mechanism.
- The library does not capture HTTP bodies by default. It records operational
  metadata and explicitly supplied events.
- Telemetry adapters are designed to fail open. Logs use a bounded best-effort
  queue; dropped logs are measurable. Validate startup, backpressure and
  shutdown with your actual deployment and exporter settings.
- Operational telemetry is not a durable audit trail, SIEM or guaranteed
  delivery mechanism. Use separate controls for compliance-critical events.

## Release status

**0.3.0** adds atomic business snapshots, reusable label budgets and a backend-neutral
consumer boundary. Orbelis is an alpha-stage package. Public APIs are documented,
but contracts may change before a stable release. See [PyPI](https://pypi.org/project/orbelis/)
for the published version.

Local release validation has included:

- The [0.2.0 release CI](https://github.com/aldenirsrv/orbelis/actions/runs/53075714206/attempts/2)
  passed 31 automated tests on each of Python 3.11, 3.12, 3.13 and 3.14. For 0.3.0,
  38 tests passed locally on Python 3.11 with 88% statement/branch coverage; the
  release workflow independently runs all four Python versions before publication.
- Synthetic live Kubernetes telemetry: Prometheus scrape, OTLP traces in Tempo
  and correlated JSON logs in Loki.
- Local two-worker concurrency smoke test: 1,000 requests, aggregate request
  counters, zero remaining active requests and an unreachable OTLP endpoint.
- 36 PromQL and two LogQL expressions checked against live local backends.
  Grafana dashboard JSON has been structurally validated; import/rendering
  must be verified in the target installation.
- Wheel/source distribution validation, dependency checks and local advisory
  audit. These results are not a security certification or production SLA.

The project includes CI configuration for Python 3.11–3.14. The local Linux
matrix also passed linting, dashboard checks, dependency/advisory audits
and strict distribution metadata checks on all four versions. GitHub-hosted
CI has not yet completed. Exercise the chosen version,
backend configuration and expected workload before production adoption.

## Source, development and contribution

The source distribution contains the full API reference, integration guidance,
tests and example configuration in the following paths:

| Path | Contents |
| --- | --- |
| `docs/api.md` | Public interfaces, metric families and explicit hooks |
| `docs/integrations.md` | Integration topology and compatibility |
| `examples/grafana/README.md` | Dashboard import and provisioning |
| `examples/prometheusrule.yaml` | Sample Prometheus SLO and alert rules |
| `CONTRIBUTING.md` | Development and contribution guidance |
| `SECURITY.md` | Security reporting and safe telemetry guidance |
| `CHANGELOG.md` | Version history |

From a source checkout:

```bash
python -m pip install --upgrade 'pip>=26.2' 'setuptools>=84.1.0'
python -m pip install -e '.[test,release]'
ruff check .
ruff format --check .
coverage run -m unittest discover -s tests -v
coverage report
python examples/grafana/validate_dashboards.py
python -m build
python -m twine check --strict dist/*.whl dist/*.tar.gz
```

Reproduce the local multiprocess and exporter-outage smoke test with
`python examples/load_test.py` after installing the test dependencies.
This benchmark is not a production throughput or latency guarantee.

## License

Orbelis is licensed under the [Apache License, Version 2.0](https://www.apache.org/licenses/LICENSE-2.0).

Copyright 2026 Aldenir Flauzino. See the included `LICENSE` and `NOTICE` files.
