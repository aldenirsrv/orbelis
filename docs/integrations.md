# Integration topology and compatibility

Instrument once and configure destinations independently.

```text
Python application + Orbelis
    |-- /metrics -------------------> Prometheus / metrics collector
    |-- OTLP/HTTP spans ------------> OpenTelemetry Collector
    |-- structured JSON stdout -----> Log collector
                                         |
                                         +--> configured trace/log stores
                                         +--> dashboards, alerts, SLO evaluation
```

The SDK implements Prometheus exposition, OTLP/HTTP trace export and
structured JSON logs. It does not require a particular trace or log storage
vendor. A standard telemetry collector/agent or backend adapter is responsible
for translating and forwarding signals where needed.

| Signal | Live tested baseline | Compatible destination candidates (require configuration and verification) |
|---|---|---|
| Metrics | Prometheus | Grafana Mimir, VictoriaMetrics, Thanos, AWS CloudWatch, Google Cloud Monitoring, Azure Monitor |
| Traces | OpenTelemetry Collector, Grafana Tempo | Jaeger, Zipkin, AWS X-Ray, Google Cloud Trace, Azure Application Insights, Honeycomb |
| Logs | OpenTelemetry Collector, Grafana Loki | Elasticsearch, OpenSearch, AWS CloudWatch Logs, Google Cloud Logging, Azure Monitor Logs, Splunk |
| Dashboards | Grafana dashboard JSON; PromQL/LogQL validated | Grafana Cloud, Datadog, New Relic, Dynatrace, Elastic Observability, Coralogix, Sumo Logic |
| AI observability | Not implemented in the core | Langfuse, Arize Phoenix, LangSmith, MLflow, Weave (future optional AI extension) |

These are architecture-level candidates, not certified direct integrations.
Metrics use the Prometheus exposition contract; remote write or cloud
monitoring requires an external adapter. Logs are collected from stdout/stderr,
not necessarily emitted as OTLP log records by the SDK. Consult the relevant
collector exporter and destination documentation; validate ingestion,
authentication, retention and field mapping for your deployment.

## Minimal production setup

- Keep scrape endpoints private and scrape both HTTP/business ports if split.
- Use collector endpoints appropriate to the trust boundary. Set standard
  OTLP endpoint, TLS/auth, timeout and sampling options through environment or
  application-owned OpenTelemetry providers. No backend credentials belong in
  application log events or source code.
- Use structured log collection and indexing; propagate trace IDs across
  service boundaries and configure cross-datasource links in the dashboard.
- Use stable bounded metric labels, explicit capacity measurements, and
  collector health alerts. Kubernetes node and container monitoring is external.
- Review the [examples](../examples/grafana/README.md) and
  [Prometheus rules](../examples/prometheusrule.yaml). They are optional,
  illustrative configuration, not automatically deployed by the SDK.

The SDK provides operational telemetry only. It is not a durable security
audit trail, SIEM, LLM gateway, or provider usage/budget authority.
