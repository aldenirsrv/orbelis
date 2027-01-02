"""Service composition root. Construct once per process; no network at import."""

from contextlib import asynccontextmanager, nullcontext
import asyncio
from prometheus_client import start_http_server
from .config import Config
from .core import Observability
from .metrics import Metrics
from .tracing import Tracing
from .logging import EventLog, redact_asgi_errors
from .middleware import RequestTelemetry, route_template
from .isolated import safe_context, safe_async_context


def create_observer(
    service_name=None, *, config=None, exporter=None, tracer_provider=None, business=None
):
    config = config or Config.from_env(service_name)
    metrics = Metrics(config)
    tracing = Tracing(config, exporter, tracer_provider=tracer_provider)
    logs = EventLog(config, on_drop=metrics.log_dropped.inc)
    observer = Observability(tracing, metrics, logs, business=business)
    observer.config = config
    return observer


@asynccontextmanager
async def _business_server(observer):
    port = observer.config.business_metrics_port
    if not port:
        yield
        return
    server, thread = start_http_server(port, registry=observer.metrics.adapter.business_registry)
    try:
        yield
    finally:
        await asyncio.to_thread(server.shutdown)
        server.server_close()
        await asyncio.to_thread(thread.join, 2)


@asynccontextmanager
async def lifespan(observer):
    with (
        safe_context(observer.logs.adapter.lifespan),
        redact_asgi_errors() if observer.config.redact_asgi_errors else nullcontext(),
    ):
        async with (
            observer.tracing.lifespan(),
            safe_async_context(lambda: _business_server(observer)),
        ):
            yield


def instrument(app, observer, *, on_response=None, include_business=None):
    """Instrument a FastAPI or Starlette application before its startup.

    A single scrape endpoint serves both registries by default. An explicit
    business metrics port opts into the existing split-registry layout.
    """
    if getattr(app.state, "_orbelis_observer", None) is observer:
        return
    if getattr(app.state, "_orbelis_observer", None) is not None:
        raise ValueError("This application already has an observability observer")

    def resolve_route(scope):
        return route_template(app.routes, scope)

    def metrics_response():
        return observer.metrics.adapter.response(
            include_business=(
                not observer.config.business_metrics_port
                if include_business is None
                else include_business
            )
        )

    if callable(getattr(app, "add_api_route", None)):

        async def metrics():
            return await asyncio.to_thread(metrics_response)

        app.add_api_route("/metrics", metrics, methods=["GET"], include_in_schema=False)
    else:

        async def metrics(request):
            return await asyncio.to_thread(metrics_response)

        app.add_route("/metrics", metrics, methods=["GET"], include_in_schema=False)

    app.add_middleware(
        RequestTelemetry, observer=observer, route_resolver=resolve_route, on_response=on_response
    )
    app.state._orbelis_observer = observer
