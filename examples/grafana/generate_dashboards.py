"""Generate importable Grafana classic JSON dashboards for the generic SDK."""

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent
PROM = {"type": "prometheus", "uid": "${prometheus_ds}"}
LOKI = {"type": "loki", "uid": "${loki_ds}"}
PREFIX = "${metric_prefix:raw}"
INTERVAL = "$__rate_interval"


def metric(name, extra=""):
    selectors = 'namespace=~"${namespace:regex}",job=~"${job:regex}"'
    if extra:
        selectors += "," + extra
    return PREFIX + name + "{" + selectors + "}"


def raw_metric(name):
    return name + '{namespace=~"${namespace:regex}",job=~"${job:regex}"}'


def rate(name, extra=""):
    return "rate(" + metric(name, extra) + "[" + INTERVAL + "])"


def total(name, extra=""):
    return "sum(" + rate(name, extra) + ")"


def by(labels, name, extra=""):
    return "sum by (" + labels + ") (" + rate(name, extra) + ")"


def quantile(q, name, labels="le", extra=""):
    return "histogram_quantile(" + str(q) + ", " + by(labels, name + "_bucket", extra) + ")"


def ratio(num, den):
    # No traffic => no series. Missing numerator => zero only when denominator exists.
    return "((" + num + " or on() (0 * " + den + ")) / (" + den + " > 0))"


def series_target(expr, legend="", instant=False, source=PROM):
    return {
        "expr": expr,
        "legendFormat": legend,
        "refId": "",
        "datasource": source,
        "editorMode": "code",
        "range": not instant,
        "instant": instant,
        "format": "time_series",
    }


def datasource_variable(name, source_type, label):
    return {
        "name": name,
        "label": label,
        "type": "datasource",
        "query": source_type,
        "refresh": 1,
        "hide": 0,
        "multi": False,
        "includeAll": False,
        "current": {},
        "options": [],
        "regex": "",
    }


def textbox(name, label, value):
    return {
        "name": name,
        "label": label,
        "type": "textbox",
        "query": value,
        "current": {"text": value, "value": value},
        "options": [{"text": value, "value": value}],
        "hide": 0,
        "skipUrlSync": False,
    }


def query_variable(name, label, query):
    return {
        "name": name,
        "label": label,
        "type": "query",
        "query": {"query": query, "refId": "VariableQuery"},
        "definition": query,
        "datasource": PROM,
        "includeAll": True,
        "allValue": ".*",
        "multi": True,
        "refresh": 1,
        "sort": 1,
        "current": {"text": ["All"], "value": ["$__all"]},
        "options": [],
        "hide": 0,
    }


metric_filter = '__name__=~"${metric_prefix:raw}(http_requests_total|operations_total|dependency_requests_total|executions_total)"'
VARS = [
    datasource_variable("prometheus_ds", "prometheus", "Prometheus"),
    textbox("metric_prefix", "Metric prefix (include trailing underscore)", "service_"),
    query_variable("namespace", "Namespace", "label_values({" + metric_filter + "}, namespace)"),
    query_variable(
        "job", "Job", "label_values({" + metric_filter + ',namespace=~"${namespace:regex}"}, job)'
    ),
]


class Dashboard:
    def __init__(self, uid, title, description, variables=VARS):
        self.model = {
            "id": None,
            "uid": uid,
            "title": title,
            "description": description,
            "schemaVersion": 39,
            "version": 1,
            "editable": True,
            "tags": ["orbelis", "observability"],
            "timezone": "browser",
            "refresh": "30s",
            "time": {"from": "now-1h", "to": "now"},
            "timepicker": {},
            "annotations": {"list": []},
            "templating": {"list": variables},
            "panels": [],
            "links": [],
            "graphTooltip": 1,
        }
        self.y = 0
        self.x = 0
        self.row_height = 0

    def panel(
        self,
        title,
        kind,
        targets,
        description,
        unit="short",
        width=12,
        height=8,
        source=PROM,
        thresholds=None,
        mappings=None,
        custom=None,
    ):
        if self.x + width > 24:
            self.y += self.row_height
            self.x = self.row_height = 0
        pos = {"x": self.x, "y": self.y, "w": width, "h": height}
        self.x += width
        self.row_height = max(self.row_height, height)
        if self.x == 24:
            self.y += self.row_height
            self.x = self.row_height = 0
        for i, t in enumerate(targets):
            t["refId"] = chr(65 + i)
        defaults = {
            "unit": unit,
            "color": {"mode": "palette-classic"},
            "thresholds": thresholds
            or {"mode": "absolute", "steps": [{"color": "green", "value": None}]},
            "noValue": "No data",
            "mappings": mappings or [],
        }
        options = {}
        if kind == "timeseries":
            defaults["custom"] = {
                "drawStyle": "line",
                "lineInterpolation": "linear",
                "lineWidth": 1,
                "fillOpacity": 12,
                "showPoints": "never",
                "spanNulls": False,
                "stacking": {"mode": "none", "group": "A"},
                "axisPlacement": "auto",
                **(custom or {}),
            }
            options = {
                "legend": {
                    "displayMode": "table",
                    "placement": "bottom",
                    "calcs": ["lastNotNull", "max"],
                },
                "tooltip": {"mode": "multi", "sort": "desc"},
            }
        elif kind == "stat":
            options = {
                "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                "orientation": "auto",
                "textMode": "auto",
                "graphMode": "none",
                "colorMode": "value",
                "justifyMode": "auto",
            }
            defaults["color"] = (
                {"mode": "thresholds"} if thresholds else {"mode": "fixed", "fixedColor": "blue"}
            )
        elif kind == "logs":
            options = {
                "showTime": True,
                "showLabels": False,
                "showCommonLabels": False,
                "wrapLogMessage": True,
                "prettifyLogMessage": False,
                "sortOrder": "Descending",
                "enableLogDetails": True,
                "dedupStrategy": "none",
            }
        p = {
            "id": len(self.model["panels"]) + 1,
            "title": title,
            "type": kind,
            "description": description,
            "gridPos": pos,
            "datasource": source,
            "targets": targets,
            "options": options,
            "fieldConfig": {"defaults": defaults, "overrides": []},
        }
        self.model["panels"].append(p)

    def row(self, title):
        if self.x:
            self.y += self.row_height
            self.x = self.row_height = 0
        self.model["panels"].append(
            {
                "id": len(self.model["panels"]) + 1,
                "type": "row",
                "title": title,
                "collapsed": False,
                "panels": [],
                "gridPos": {"x": 0, "y": self.y, "w": 24, "h": 1},
            }
        )
        self.y += 1

    def stat(self, title, expr, desc, unit="short", thresholds=None):
        self.panel(
            title,
            "stat",
            [series_target(expr, instant=True)],
            desc,
            unit,
            6,
            4,
            thresholds=thresholds,
        )

    def chart(self, title, targets, desc, unit="short", width=12, **kwargs):
        self.panel(
            title,
            "timeseries",
            [series_target(*t) for t in targets],
            desc,
            unit,
            width,
            8,
            **kwargs,
        )

    def save(self, filename):
        (OUT / filename).write_text(json.dumps(self.model, indent=2) + "\n")


def service_dashboard():
    d = Dashboard(
        "orbelis-service-overview",
        "Orbelis | Service overview",
        "Four Golden Signals, request health, and measured saturation. Prometheus-compatible datasource.",
    )
    all_responses = total("http_response_duration_seconds_count")
    failures = total("http_response_duration_seconds_count", 'outcome=~"server_error|interrupted"')
    availability = "100 * (1 - " + ratio(failures, all_responses) + ")"
    success = 'outcome="success"'
    d.stat(
        "Requests / second",
        total("http_requests_total"),
        "Global selected-service throughput (rate).",
        "reqps",
    )
    d.stat(
        "HTTP availability",
        availability,
        "5xx or interrupted response counted once; 4xx excluded. No traffic returns no data.",
        "percent",
        {
            "mode": "absolute",
            "steps": [
                {"color": "red", "value": None},
                {"color": "orange", "value": 99.0},
                {"color": "green", "value": 99.9},
            ],
        },
    )
    d.stat(
        "p95 successful latency",
        quantile(0.95, "http_response_duration_seconds", extra=success),
        "Classic histogram quantile of completed successful requests.",
        "s",
    )
    d.stat(
        "Active requests",
        "sum(" + metric("http_in_flight") + ")",
        "Measured in-flight requests across selected targets.",
        "short",
    )
    d.row("Traffic and errors")
    d.chart(
        "Request rate by status",
        [(by("status", "http_requests_total"), "HTTP {{status}}")],
        "Actual HTTP status sent; interrupted 2xx responses are captured separately.",
        "reqps",
    )
    d.chart(
        "HTTP availability over time",
        [(availability, "Availability %")],
        "No-traffic windows are gaps, not artificial 100%. Thresholds are example objectives.",
        "percent",
    )
    d.chart(
        "Request rate by route",
        [("topk(10," + by("method,route", "http_requests_total") + ")", "{{method}} {{route}}")],
        "Top ten registered route templates. No raw identifiers are used.",
        "reqps",
    )
    d.chart(
        "Interrupted responses by reason",
        [(by("reason", "http_request_interruptions_total"), "{{reason}}")],
        "Includes cancelled, failed, or incomplete bodies, even after 200 headers.",
        "reqps",
    )
    d.row("Latency")
    d.chart(
        "Successful request latency",
        [
            (quantile(q, "http_response_duration_seconds", extra=success), name)
            for q, name in [(0.5, "p50"), (0.95, "p95"), (0.99, "p99")]
        ],
        "Percentiles aggregate classic histogram buckets before quantile calculation.",
        "s",
    )
    d.chart(
        "p95 latency by route",
        [
            (
                quantile(0.95, "http_request_duration_seconds", "le,method,route"),
                "{{method}} {{route}}",
            )
        ],
        "All observed requests including failures; route labels are bounded templates.",
        "s",
    )
    d.row("Saturation and telemetry health")
    d.chart(
        "Concurrent workloads",
        [
            ("sum(" + metric(n) + ")", label)
            for n, label in [
                ("http_in_flight", "HTTP"),
                ("operations_in_flight", "Operations"),
                ("dependency_in_flight", "Dependencies"),
                ("executions_in_flight", "Executions"),
            ]
        ],
        "Distinct concurrency scopes; do not add these values together.",
        "short",
    )
    cap = metric("connection_pool_capacity")
    used = metric("connection_pool_used")
    d.chart(
        "Measured pool utilization",
        [
            (
                "(100 * " + used + " / " + cap + ") and (" + cap + " > 0)",
                "{{pool}} {{instance}} {{pid}}",
            )
        ],
        "Capacity must be measured and positive. Per-worker pool snapshots are preserved.",
        "percent",
    )
    d.chart(
        "Process CPU cores",
        [
            (
                "sum(rate(" + raw_metric("process_cpu_seconds_total") + "[" + INTERVAL + "]))",
                "CPU cores",
            )
        ],
        "Python process collector only in single-process mode, not CPU saturation. Use container metrics for deployment capacity.",
        "short",
    )
    d.chart(
        "Resident process memory",
        [("sum(" + raw_metric("process_resident_memory_bytes") + ")", "Resident memory")],
        "Process-level memory measured on Linux; absent in multiprocess mode.",
        "bytes",
    )
    d.chart(
        "Telemetry logs dropped",
        [(total("telemetry_logs_dropped_total"), "Dropped logs / second")],
        "Output failures or bounded queue saturation. Missing series does not prove zero loss.",
        "ops",
    )
    d.chart(
        "Measured execution admission delay",
        [(quantile(0.95, "execution_wait_duration_seconds", "le,pool"), "p95 {{pool}}")],
        "Instrument the actual admission wait; absence indicates no sample rather than zero latency.",
        "s",
    )
    d.save("service-overview.json")


def workload_dashboard():
    d = Dashboard(
        "orbelis-workloads",
        "Orbelis | Workloads and dependencies",
        "Business operations, downstream reliability, execution and cache metrics.",
    )
    d.row("Business operations")
    d.chart(
        "Operation rate by result",
        [(by("operation,outcome", "operations_total"), "{{operation}} / {{outcome}}")],
        "Success, failed, timeout, cancelled and unknown are separate business outcomes.",
        "ops",
    )
    d.chart(
        "Operation p95 latency",
        [
            (
                quantile(0.95, "operation_duration_seconds", "le,operation,outcome"),
                "{{operation}} / {{outcome}}",
            )
        ],
        "Logical operation duration, grouped by classified outcome.",
        "s",
    )
    d.row("Dependency reliability")
    d.chart(
        "Dependency calls by outcome",
        [(by("dependency,outcome", "dependency_requests_total"), "{{dependency}} / {{outcome}}")],
        "Logical calls, not the number of physical attempts.",
        "ops",
    )
    d.chart(
        "Dependency p95 latency",
        [(quantile(0.95, "dependency_duration_seconds", "le,dependency"), "{{dependency}}")],
        "Logical dependency duration can include retries.",
        "s",
    )
    d.chart(
        "Retry attempt rate",
        [(by("dependency,reason", "dependency_retries_total"), "{{dependency}} / {{reason}}")],
        "Counts extra attempts started at the actual decision boundary.",
        "ops",
    )
    d.chart(
        "Circuit breaker rejections",
        [(by("dependency", "circuit_breaker_rejections_total"), "{{dependency}}")],
        "Calls actually rejected by caller-owned circuit breakers.",
        "ops",
    )
    d.chart(
        "Circuit breaker state",
        [(metric("circuit_breaker_state"), "{{dependency}} {{instance}} {{pid}}")],
        "Per-worker state. 0 = closed, 1 = open, 2 = half-open. Missing means not instrumented.",
        "short",
        width=24,
        custom={"lineInterpolation": "stepAfter", "fillOpacity": 0},
        mappings=[
            {
                "type": "value",
                "options": {
                    "0": {"text": "Closed", "color": "green"},
                    "1": {"text": "Open", "color": "red"},
                    "2": {"text": "Half-open", "color": "orange"},
                },
            }
        ],
    )
    d.row("Database saturation")
    d.chart(
        "Checked-out connections",
        [(metric("connection_pool_used"), "{{pool}} {{instance}} {{pid}}")],
        "Actual snapshot or scrape-time callback in single-worker mode.",
        "short",
    )
    d.chart(
        "Configured pool capacity",
        [(metric("connection_pool_capacity"), "{{pool}} {{instance}} {{pid}}")],
        "Capacity is provided by the application; do not sum shared limits across workers.",
        "short",
    )
    d.row("Execution and cache")
    d.chart(
        "Execution result rate",
        [(by("kind,outcome", "executions_total"), "{{kind}} / {{outcome}}")],
        "Terminal outcomes of observed executions.",
        "ops",
    )
    d.chart(
        "Execution p95 latency",
        [
            (
                quantile(0.95, "execution_duration_seconds", "le,kind,temperature"),
                "{{kind}} / {{temperature}}",
            )
        ],
        "Cold, warm and unknown are separate labels; classification is caller-provided.",
        "s",
    )
    d.chart(
        "Cold starts",
        [(by("kind", "execution_cold_starts_total"), "{{kind}}")],
        "Only confirmed cold starts are counted.",
        "ops",
    )
    d.chart(
        "Execution capacity",
        [(metric("execution_capacity"), "{{pool}} {{instance}} {{pid}}")],
        "Actual caller-provided concurrent capacity. May be per worker or a shared limit.",
        "short",
    )
    d.chart(
        "Cache lookup distribution",
        [(by("cache,outcome", "cache_lookups_total"), "{{cache}} / {{outcome}}")],
        "Observed hit and miss rates.",
        "ops",
    )
    hits = by("cache", "cache_lookups_total", 'outcome="hit"')
    den = by("cache", "cache_lookups_total")
    hit_ratio = "100 * (" + hits + " or on(cache) (0 * " + den + ")) / (" + den + " > 0)"
    d.chart(
        "Cache hit percentage",
        [(hit_ratio, "{{cache}}")],
        "No lookups means no data; missing hit series counts as zero only when traffic exists.",
        "percent",
    )
    d.save("workloads-dependencies.json")


def logs_dashboard():
    variables = [
        datasource_variable("loki_ds", "loki", "Loki"),
        textbox("log_service", "Indexed service_name (required)", "replace-with-service"),
        textbox("trace_id", "Trace ID (optional; 32 lowercase hex characters)", ""),
    ]
    d = Dashboard(
        "orbelis-correlated-logs",
        "Orbelis | Correlated logs",
        "Optional Loki dashboard. Set service_name to the indexed value in your logging pipeline. Trace IDs correlate logs with Tempo.",
        variables,
    )
    logql = '{service_name=~"${log_service:regex}"} |= "${trace_id:raw}"'
    counts = (
        "sum by (orbelis_level) (count_over_time("
        + logql
        + ' | json orbelis_level="level" | __error__="" [$__interval]))'
    )
    d.panel(
        "Log events by level",
        "timeseries",
        [series_target(counts, "{{orbelis_level}}", source=LOKI)],
        "JSON logs parsed at query time. Labels and body depend on your collector's normalization. Choose a narrow service.",
        "short",
        24,
        8,
        source=LOKI,
    )
    d.panel(
        "Trace-correlated log records",
        "logs",
        [
            {
                "expr": logql,
                "datasource": LOKI,
                "refId": "A",
                "queryType": "range",
                "editorMode": "code",
                "legendFormat": "",
            }
        ],
        "Enter a trace ID to find related log lines. Configure a Loki derived field to navigate trace IDs directly to your Tempo datasource.",
        width=24,
        height=16,
        source=LOKI,
    )
    d.save("correlated-logs.json")


if __name__ == "__main__":
    service_dashboard()
    workload_dashboard()
    logs_dashboard()
