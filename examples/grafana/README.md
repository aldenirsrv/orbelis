# Orbelis Grafana examples

These dashboards are optional and do not add Grafana, Loki or Tempo dependencies to
the SDK. Import the JSON files using Grafana **Dashboards → New → Import**.
Choose the associated datasource in the dashboard variables.

| File | Purpose |
|---|---|
| service-overview.json | Four Golden Signals, request health, measured saturation and telemetry health |
| workloads-dependencies.json | Operation and execution metrics, dependencies, retries, breakers and cache lookups |
| correlated-logs.json | Loki log filtering by indexed service label and trace ID |

## Configuration

For the Prometheus dashboards choose your datasource, metric prefix (including
its trailing underscore, e.g. `service_`), namespace and job. Use the same prefix
you configured in your observer. If the prefix is empty, clear the textbox.
In an environment without a namespace label, leave Namespace on All. The
dashboards assume targets include the usual Prometheus job and instance labels.
When separate HTTP and business endpoints are scraped under different job names,
select both values (or use consistent labels assigned during service discovery).
Use narrow selectors to avoid aggregating unrelated services.

Panels display no data if a profile is disabled, scrape series are absent, a
capacity measurement is not supplied, or no traffic exists for a ratio. Do not
replace these with false zeros. Histograms are aggregated by bucket before
quantiles; pool capacity and breaker state are per worker when appropriate.
Container saturation measurements belong in your infrastructure dashboards.
The availability thresholds and example rules are illustrative, not universal SLOs.

For correlated logs choose Loki and enter the actual indexed `service_name`
label value. The expected body is the SDK's structured JSON logs. Depending on
your collector, you might need to normalize the service resource attribute or
adapt the label selector. Optionally enter a 32-character lowercase hexadecimal
trace ID. To navigate directly from Loki logs to Tempo, configure a Loki derived
field for the JSON `trace_id` and select your Tempo datasource. See the
[Grafana Loki datasource documentation](https://grafana.com/docs/grafana/latest/datasources/loki/configure-loki-data-source/).

## Provisioning and regeneration

The JSON uses the classic Grafana dashboard model, importable without a dashboard
plugin. Import into a dedicated folder, or provision the files through your own
Grafana file provider or GitOps process. Do not hard-code datasource UIDs or
tenant IDs into the SDK. The dashboard UIDs are stable; import with a new UID if
you already have a dashboard with that UID you do not want to overwrite.

Regenerate deterministically using:

```bash
python examples/grafana/generate_dashboards.py
```

For release checks, validate the expressions against your Prometheus and Loki
versions, then verify the panels populate with a controlled synthetic workload.

Run `python examples/grafana/validate_dashboards.py` to verify unique dashboard
and panel IDs, non-overlapping layouts and declared query variables. CI
regenerates dashboard JSON and checks for drift from the committed files.

A live validation in a local monitoring stack checked all 36 PromQL and two
LogQL expressions using synthetic service data (Grafana 13.4.1). The log
queries returned the same correlated trace records from the synthetic workload.
Some panels correctly had no samples because the workload exercised only its
HTTP and simple dependency path. Rendering/import in a particular Grafana
installation must still be checked after selecting your real datasource.
