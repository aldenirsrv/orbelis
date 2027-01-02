# API reference

Orbelis is an instrumentation SDK, not an observability backend or resilience engine.

See [application extensions](extensions.md) for MetricRegistry, RequestEvent, bind_context, instrument_sqlalchemy and IntegrationMonitor.

## Setup and lifecycle

```python
from orbelis import Config, create_observer, instrument, lifespan

observer = create_observer(config=Config(service_name="orders", metric_prefix="orders"))
instrument(app, observer)  # FastAPI or Starlette; call before startup
```

Run `async with lifespan(observer)` in your application's lifespan. It starts
bounded event logging, optionally creates a private OTLP tracing provider and,
when configured, serves the separate business metrics port. Shut down through
the same context. Create one observer per application process.

| Public API | Contract |
|---|---|
| `Config(service_name, ...)` | Immutable configuration, validates metric prefixes, profiles, queue and port bounds |
| `Config.from_env(service_name=None)` | Read standard OpenTelemetry and generic observability environment variables |
| `create_observer(service_name=None, *, config=None, exporter=None, tracer_provider=None)` | Compose the metrics, tracing and log adapters; caller-provided provider is not owned or shut down by Orbelis |
| `instrument(app, observer)` | Install route-template-aware middleware and scrape endpoint; idempotent for the same observer |
| `lifespan(observer)` | Async context for startup/shutdown |
| `Observability(tracing, metrics, logs)` | Compose custom compatible adapters; fail-open wrappers |
| `Metrics(config, http_registry=None, business_registry=None)` | Built-in Prometheus adapter; explicit registries supported only in single-process mode |
| `Tracing(config, exporter=None, tracer_provider=None)` | OpenTelemetry tracing adapter |
| `RequestTelemetry(app, observer, ...)` | Low-level ASGI middleware |
| `capture_trace_context()` / `extract_trace_context(carrier)` | W3C propagation carrier crossing authorized execution boundaries |

For complete setup, see the [README](../README.md). In multiprocess mode use a
dedicated shared Prometheus directory and process-manager exit cleanup.

## Operation instrumentation

```python
@observer.observe_operation(
    "order.place", outcome_classifier=lambda r: "success" if r["ok"] else "failed"
)
async def place_order():
    return {"ok": True}


@observer.observe_client("catalog.read", dependency="catalog")
async def fetch_catalog(headers=None):
    return await http_client.get(url, headers=headers)


with observer.operation("export.consume") as finish:
    for record in stream:
        process(record)
    finish("success")
```

- `observe_operation(name, *, outcome_classifier=None, dependency=None)`
  decorates sync or async functions and preserves result/exception semantics.
  A normal return is successful unless a classifier explicitly reports a
  different result. Valid outcomes: success, failed, timeout, cancelled, unknown.
  Use a manual operation context around generator consumption.
- `observe_client(name, *, dependency=None)` wraps an async HTTP callable
  accepting the headers keyword. It injects trace context and classifies valid
  status codes; responses without such a status are unknown.
- `operation(name, *, headers=None, client=False, server=False, dependency=None)`
  is a synchronous context manager usable within async code. The optional
  yielded finish callback overrides the terminal classification.
- `log_event(event, level="INFO", **fields)` enqueues a best-effort JSON
  operational event. A bounded allowlist of fields is supported; never pass
  secrets, payloads, identifiers or personal information in any allowed value.
  Trace and span IDs are included when available.

## Explicit metric hooks

Use these at measured application boundaries. Names must be fixed and low
cardinality. These hooks do not retry, open circuit breakers, reserve capacity
or create connections by themselves.

| Method on observer.metrics | Measurement |
|---|---|
| `retry(name, reason)` | An additional attempt has actually started |
| `circuit_state(name, state)` | Observed closed/open/half_open state |
| `circuit_rejected(name)` | Actual breaker rejection |
| `pool_snapshot(name, used, capacity)` | Measured checked-out connections and capacity |
| `pool_callbacks_register(name, used, capacity)` | Single-process scrape callbacks; no multiprocess support |
| `execution_change(kind, delta)` | Actual active execution increment/decrement |
| `execution(kind, result, seconds, cold_start=None)` | Terminal outcome, duration and confirmed cold/warm classification |
| `execution_capacity(pool, capacity)` | Known configured concurrent capacity |
| `execution_wait(pool, seconds)` | Actual wait for admission |
| `cache_lookup(cache, hit, count=1)` | Actual cache hit/miss |

Always decrement in-flight metrics in finally blocks. Never invent capacity
or a cold start when the application does not know it.

## Metric families

Names below omit the configurable prefix and the underscore separating it
(default `service_`). Counters have a _total suffix; histogram families
produce _bucket, _count and _sum samples.

| Profile | Families |
|---|---|
| http | http_requests_total, http_request_duration_seconds, http_response_duration_seconds, http_in_flight, http_request_interruptions_total |
| operations | operations_total, operation_duration_seconds, operations_in_flight |
| dependencies | dependency_requests_total, dependency_duration_seconds, dependency_in_flight, dependency_retries_total, circuit_breaker_state, circuit_breaker_rejections_total |
| database | connection_pool_used, connection_pool_capacity |
| execution | executions_in_flight, executions_total, execution_duration_seconds, execution_cold_starts_total, execution_capacity, execution_wait_duration_seconds |
| cache | cache_lookups_total |
| telemetry | telemetry_logs_dropped_total |
| process | Standard Python interpreter, GC and OS process collectors (platform-dependent; single-process only) |

HTTP status labels record the emitted status, even if a stream subsequently
fails. The request interruption counter and mutually exclusive response
duration outcome identify these cases. For availability use outcome
server_error or interrupted exactly once. A missing metric is not zero.

## Stability

Version 0.3.0 is an alpha release. Only documented APIs and
families are intended for consumers. Avoid using internal adapter attributes,
private metric objects or implementation details as an application contract.


### Consumer boundary (0.3.0)

Use `instrument(app, observer, include_business=False)` to keep private business
measurements out of the application scrape, even when the separate business
server is disabled. `Config.correlate_untraced_requests` enables opaque request
IDs for untraced requests; the compatibility X-Trace-ID header is accompanied by
X-Request-ID, and logs use request_id instead of a fabricated trace ID.
`Config.log_failed_probes` logs only failed excluded probe/scrape responses;
`Config.redact_asgi_errors` suppresses raw Uvicorn ASGI exception detail. All
three settings are opt-in (environment equivalents use OBSERVABILITY_ prefix).
`request_correlation_id(scope)` and `correlation_headers(scope)` support
application error contracts. `correlate_trace_id(request_headers,
response_headers, reported=None)` validates returned trace evidence against the
outgoing W3C parent and rejects request-only IDs. See extensions.md for snapshot
and label-budget APIs.

`orbelis.testing` contains consumer-side metric scrape, trace export and log
delivery helpers for regression tests; applications need not import the
underlying metrics or tracing SDKs.
