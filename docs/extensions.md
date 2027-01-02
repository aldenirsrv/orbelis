# Adapting Orbelis to a service

See [two runnable examples](../examples/extensions.py) for a retail service and a warehouse worker.
The application owns identity, business rules, credentials, network calls and scheduling.
Create one observer per service process and register instruments once at startup.

## Application metrics

```python
from orbelis import Config, create_observer

observer = create_observer(
    config=Config(
        "orders",
        metric_prefix="orders",
        extra_log_fields={"plan"},
    )
)
requests = observer.business.counter("requests_by_plan", "Responses", labels=("plan",))
```

Use counter for increments, gauge for snapshots, updown for signed changes and
histogram for samples (optional buckets). Call `record(value, **labels)` with a
finite number (default 1) and the exact declared labels. The built-in adapter
returns False for invalid input, disabled instruments, a full label budget or
recording errors. Registration errors surface at startup.

The default Prometheus adapter exposes these instruments through the business
registry. Include `business` if selecting profiles explicitly.
`OBSERVABILITY_MAX_BUSINESS_SERIES` defaults to 256 distinct label combinations
per instrument per process, retained for its lifetime. Histograms produce several
series per combination. Use short stable strings (1 to 128 characters). Avoid
unbounded IDs, secrets and personal data. Use aggregates for large populations.
Pass `business=my_registry` to create_observer to implement MetricRegistry
with another backend. Implement all four factories returning Instrument objects.
That backend owns its exports, label budget and failure handling. The built-in
HTTP and runtime metrics continue using Prometheus.

## Atomic inventories and state snapshots

For periodic measurements, use a snapshot group instead of individually updating
gauges. The entire group is published atomically; absent series from the previous
snapshot are removed. No database I/O occurs during export.

```python
from orbelis import SnapshotGauge

inventory = observer.business.snapshot_group(
    SnapshotGauge("orders_pending", "Pending orders", ("region",)),
    SnapshotGauge("inventory_timestamp_seconds", "Last successful refresh"),
)

success = inventory.replace(
    {
        "orders_pending": [(12, {"region": "west"}), (0, {"region": "east"})],
        "inventory_timestamp_seconds": [(timestamp, {})],
    }
)
```

Define each family once. Each replacement must include every declared family;
an empty list removes all of that family's previous samples. Zero is a valid
value. Missing families, duplicate series, invalid labels, non-finite values or
more than max_business_series combinations in a family reject the entire
replacement and preserve the last successful snapshot. Include the timestamp in
the same group to detect stale measurements. The built-in adapter supports
single-process snapshots; multiprocess snapshots require a caller-owned
aggregation backend.

`LabelBudget(limit, reserved=("unknown",))` provides a reusable bounds policy;
call `normalize(value)`. Reserved values do not consume capacity; new values
past the limit map to `overflow`. This is independent of the per-instrument
series budget.

## Verified request context

```python
from orbelis import bind_context, instrument


def on_response(event):
    requests.record(plan=event.context.get("plan", "anonymous"))


instrument(app, observer, on_response=on_response)

# Inside an authenticated endpoint or dependency after authorization
bind_context(request.scope, plan=verified_account.plan, account=verified_account.alias)
```

The sync or async hook runs inline at request completion with a RequestEvent
and a read-only context snapshot. Keep it fast. Hook exceptions are isolated.
Orbelis accepts up to 16 fields and derives no identity from headers.
Only explicitly allowed additional fields such as plan flow to logs and
app.* trace attributes. Use OBSERVABILITY_EXTRA_LOG_FIELDS for a comma-separated
list. Field names cannot guarantee safe values. Never bind sensitive values.

## Database tracing

Install `orbelis[sqlalchemy]` and supply your engine. Async engines also need
their database driver. Enter the context once before accepting traffic.

```python
from orbelis import instrument_sqlalchemy, lifespan

async with lifespan(observer):
    with instrument_sqlalchemy(engine, observer):
        yield  # inside the application's async lifespan context manager
```

Cursor spans include dialect and a bounded operation verb. SQL text, parameters
and exception messages are excluded. Context exit removes the listeners.

## Integrations and resource health

Create an IntegrationMonitor per distinct metric prefix. The default prefix is
integration. The provider label is always present. Add fixed dimensions such as
account and resource for a small inventory. Pass the same dimensions on every
call. Aggregate over these labels for global totals. Use a separate prefix for
independent global measurements if detailed labels may exhaust their budget.

- Wrap create, configure, rotate, validate or delete in lifecycle. Wrap logical
  requests in operation. Both preserve exceptions. For returned failures call
  result.response(status) or result.fail(error, status=code) inside the block.
- A classifier(error, status) can map SDK exceptions to authentication, permission,
  timeout, rate_limit, network, provider, client, cancelled or unknown. Other
  values fall back to classify_error. Supply HTTP statuses explicitly.
- Schedule probe with an asynchronous read-only check that returns True on success.
  Each call runs once with a cooperative timeout in seconds. Failures return False.
  Cancellation propagates. Alert on stale probe timestamps as well as failures.
- Refresh credential with timezone-aware expiration metadata periodically and
  after rotation. The default warning window is seven days. Unknown expiry uses
  timestamp zero. State gauges consume five label combinations per resource.
- Report quota from real usage and positive limits. The ratio can exceed one.

For the warehouse example, query throughput by site with
`sum by (site) (rate(warehouse_integration_operations_total{source="operation"}[5m]))`.
Filter by resource for a single device. The latency_seconds histogram, in_flight
gauge and quota_used_ratio gauge measure duration and saturation. Separate
lifecycle_total, probe_success, probe_timestamp_seconds, credential_state and
credential_expiration_timestamp_seconds families track changes and health.
