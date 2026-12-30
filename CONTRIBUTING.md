# Contributing

Keep the core generic and avoid vendor-specific or application-specific behavior
in public APIs. Integrations are optional configurations unless they need a
separate adapter with a documented contract.

From a clean checkout:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test,release]'
ruff check .
ruff format --check .
coverage run -m unittest discover -s tests -v
coverage report
python examples/grafana/validate_dashboards.py
python -m build
python -m twine check --strict dist/*
```

For changes to telemetry contracts, add a regression test, document signal
semantics and ensure instrumentation failure never changes business outcomes.
Use synthetic data and fixed labels. Never commit secrets, real customer
payloads or cloud credentials. Contributions are offered under Apache-2.0.
