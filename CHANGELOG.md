# Changelog

## 0.2.0 — unreleased

- Add bounded business metrics and a replaceable registry.
- Add verified request context, completion hooks and configurable event fields.
- Add optional SQLAlchemy tracing for sync and async engines.
- Monitor resource lifecycle, operations, connectivity, quota and expiration.

## 0.1.0

- Generic decorators, manual operations and FastAPI/Starlette middleware.
- Prometheus exposition with configurable prefixes, metric profiles, bounded
  labels and worker aggregation.
- OpenTelemetry trace propagation, optional caller-owned provider and
  best-effort structured event logging.
- Interruption, operation, dependency, retry, circuit breaker, pool, execution,
  cache and telemetry health observations.
- Synthetic live telemetry validation with Prometheus, Tempo and Loki;
  reusable Grafana dashboards and Prometheus rule examples.
- Local load and exporter outage benchmark, CI build and validation workflow.
- Local Linux Python 3.11–3.14 checks and patched packaging-tool minimums.
- Apache-2.0 release candidate; no public distribution published yet.
