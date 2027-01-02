"""ASGI adapter: bounded template labels and no bodies or raw URL capture."""

import asyncio
from time import perf_counter
from uuid import uuid4
from starlette.datastructures import Headers, MutableHeaders
from starlette.routing import Match, Mount

from .http_context import finish_request

METHODS = {"GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"}


def route_template(routes, scope):
    """Resolve a registered template (including mounts), never a request path."""
    partial = None
    for route in routes:
        match, child_scope = route.matches(scope)
        template = getattr(route, "path", None)
        if match == Match.FULL:
            if isinstance(route, Mount):
                nested = route_template(route.routes, {**scope, **child_scope})
                return (
                    (template or "").rstrip("/") + nested if nested.startswith("/") else "unmatched"
                )
            return template or "unmatched"
        if match == Match.PARTIAL and partial is None:
            partial = template
    return partial or "unmatched"


class RequestTelemetry:
    def __init__(
        self,
        app,
        observer,
        excluded=("/metrics", "/healthz", "/readyz"),
        route_resolver=None,
        on_response=None,
    ):
        self.app = app
        self.observer = observer
        self.excluded = set(excluded)
        self.route_resolver = route_resolver
        self.on_response = on_response

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        telemetry = self.observer
        config = getattr(telemetry, "config", None)
        correlate = getattr(config, "correlate_untraced_requests", False)
        if scope["path"] in self.excluded:
            request_id = uuid4().hex if correlate else None
            scope["orbelis.request_id"] = request_id

            async def probe_send(message):
                if message["type"] == "http.response.start":
                    if request_id:
                        MutableHeaders(scope=message)["X-Trace-ID"] = request_id
                        MutableHeaders(scope=message)["X-Request-ID"] = request_id
                    if message["status"] >= 400 and getattr(config, "log_failed_probes", False):
                        telemetry.log_event(
                            "probe.failed",
                            "ERROR",
                            route=scope["path"],
                            status=message["status"],
                            request_id=request_id,
                        )
                await send(message)

            return await self.app(scope, receive, probe_send)
        original_scope = dict(scope) if self.route_resolver is not None else None
        method = scope["method"] if scope["method"] in METHODS else "OTHER"
        status = 500
        started = perf_counter()
        error = None
        completed = False
        with (
            telemetry.metrics.in_progress(),
            telemetry.tracing.start(method, headers=Headers(scope=scope), server=True) as span,
        ):
            trace_id = telemetry.tracing.correlation().get("trace_id")

            scope["orbelis.context"] = {}
            scope["orbelis.trace_id"] = trace_id
            request_id = uuid4().hex if correlate and not trace_id else None
            scope["orbelis.request_id"] = request_id

            async def send_wrapper(message):
                nonlocal status, completed
                if message["type"] == "http.response.start":
                    status = message["status"]
                    if trace_id or request_id:
                        MutableHeaders(scope=message)["X-Trace-ID"] = trace_id or request_id
                    if request_id:
                        MutableHeaders(scope=message)["X-Request-ID"] = request_id
                await send(message)
                if message["type"] in {
                    "http.response.body",
                    "http.response.zerocopysend",
                } and not message.get("more_body", False):
                    completed = True
                elif message["type"] == "http.response.pathsend":
                    completed = True

            try:
                await self.app(scope, receive, send_wrapper)
            except asyncio.CancelledError:
                error = "CancelledError"
                raise
            except Exception as exc:
                error = type(exc).__name__
                raise
            finally:
                route = getattr(scope.get("route"), "path", None)
                # Starlette does not populate scope["route"] on regular routes.
                if self.route_resolver is not None and (
                    not route or scope.get("root_path") != original_scope.get("root_path")
                ):
                    try:
                        route = self.route_resolver(original_scope)
                    except Exception:
                        pass
                route = route or "unmatched"
                span.update_name(f"{method} {route}")
                span.set_attribute("http.route", route)
                span.set_attribute("http.response.status_code", status)
                interrupted = not completed
                if error or status >= 500 or interrupted:
                    telemetry.tracing.mark_error(
                        span, error or ("IncompleteResponse" if interrupted else str(status))
                    )
                duration = perf_counter() - started
                if interrupted:
                    reason = (
                        "cancelled"
                        if error == "CancelledError"
                        else "error"
                        if error
                        else "incomplete"
                    )
                    telemetry.metrics.request_interrupted(method, route, reason)
                telemetry.metrics.request(method, route, status, duration, interrupted=interrupted)
                extra = await finish_request(
                    scope,
                    telemetry,
                    span,
                    self.on_response,
                    method=method,
                    route=route,
                    status=status,
                    duration_seconds=duration,
                    interrupted=interrupted,
                    error_type=error,
                    trace_id=trace_id,
                )
                fields = {
                    **extra,
                    "method": method,
                    "route": route,
                    "status": status,
                    "duration_ms": round(duration * 1000, 2),
                }
                if request_id:
                    fields["request_id"] = request_id
                if interrupted:
                    fields["outcome"] = "interrupted"
                if error:
                    fields["error_type"] = error
                telemetry.log_event(
                    "http.request",
                    "ERROR"
                    if error or status >= 500 or interrupted
                    else "WARN"
                    if status >= 400
                    else "INFO",
                    **fields,
                )
