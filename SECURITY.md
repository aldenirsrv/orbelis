# Security

Orbelis collects best-effort operational telemetry. It is not a security
audit system, secret scanner, data loss prevention tool or SIEM.

Keep telemetry endpoints private, authenticate exporters and collectors,
and review destinations, retention and access controls. Only supply fixed,
non-sensitive operation and event names/fields. Field allowlisting and
cardinality limits do not make arbitrary values safe to export.

Do not put credentials or personal/customer data in public issue reports.
For potential vulnerabilities, use the repository's private security reporting
channel once it is enabled. Before that channel is available, contact the
project maintainer privately rather than submitting exploit details publicly.
