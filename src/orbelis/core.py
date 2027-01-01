"""Telemetry facade that preserves business exceptions and return values."""

import asyncio
from contextlib import contextmanager
from functools import wraps
import inspect
from opentelemetry import trace
from time import perf_counter

from .isolated import SafeTracing, SafeMetrics, SafeLog


def _outcome(result, classifier):
    try:
        if classifier is not None:
            value = classifier(result)
            return value if value in {"success", "failed", "timeout", "cancelled"} else "unknown"
        return "success"
    except Exception:
        return "unknown"


class Observability:
    def __init__(self, tracing, metrics, logs, *, business=None):
        self.business = business if business is not None else getattr(metrics, "business", None)
        self.tracing = SafeTracing(tracing)
        self.metrics = SafeMetrics(metrics)
        self.logs = SafeLog(logs)

    def log_event(self, event, level="INFO", **fields):
        self.logs.emit(event, level, **{**fields, **self.tracing.correlation()})

    @contextmanager
    def operation(
        self, name, *, headers=None, client=False, server=False, dependency=None, attributes=None
    ):
        with self.tracing.start(name, headers=headers, client=client, server=server) as span:
            for key, value in (attributes or {}).items():
                span.set_attribute(key, value)
            started = perf_counter()
            outcome = None
            self.metrics.operation_change(name, 1)
            if dependency:
                self.metrics.dependency_change(dependency, 1)

            def finish(value):
                nonlocal outcome
                outcome = (
                    value
                    if value in {"success", "failed", "timeout", "cancelled", "unknown"}
                    else "unknown"
                )
                if outcome in {"failed", "timeout"}:
                    self.tracing.mark_error(span, "OperationFailed")

            try:
                yield finish
                if outcome is None:
                    finish("success")
            except asyncio.CancelledError:
                finish("cancelled")
                raise
            except BaseException as exc:
                outcome = (
                    "timeout"
                    if isinstance(exc, TimeoutError) or "Timeout" in type(exc).__name__
                    else "failed"
                )
                self.tracing.mark_error(span, type(exc).__name__)
                self.log_event(
                    "operation.failed", "ERROR", operation=name, error_type=type(exc).__name__
                )
                raise
            finally:
                elapsed = perf_counter() - started
                self.metrics.operation_change(name, -1)
                self.metrics.operation(name, outcome, elapsed)
                if dependency:
                    self.metrics.dependency_change(dependency, -1)
                    self.metrics.dependency(dependency, outcome, elapsed)

    def observe_operation(self, name, *, outcome_classifier=None, dependency=None):
        if not isinstance(name, str) or not name or len(name) > 100:
            raise ValueError(
                "Operation names must be fixed nonempty strings of at most 100 characters"
            )

        def decorate(fn):
            if inspect.isgeneratorfunction(fn) or inspect.isasyncgenfunction(fn):
                raise TypeError(
                    "Generator functions need an explicit operation context around consumption"
                )
            if inspect.iscoroutinefunction(fn):

                @wraps(fn)
                async def wrapped(*args, **kwargs):
                    with self.operation(
                        name, dependency=dependency, client=bool(dependency)
                    ) as finish:
                        result = await fn(*args, **kwargs)
                        finish(_outcome(result, outcome_classifier))
                        return result

                return wrapped

            @wraps(fn)
            def wrapped(*args, **kwargs):
                with self.operation(name, dependency=dependency, client=bool(dependency)) as finish:
                    result = fn(*args, **kwargs)
                    finish(_outcome(result, outcome_classifier))
                    return result

            return wrapped

        return decorate

    def observe_client(self, name, *, dependency=None):
        def decorate(fn):
            @wraps(fn)
            async def wrapped(*args, headers=None, **kwargs):
                try:
                    outgoing = dict(headers or {})
                except Exception:
                    outgoing = headers
                with self.operation(name, client=True, dependency=dependency or name) as finish:
                    if isinstance(outgoing, dict):
                        self.tracing.inject(outgoing)
                    response = await fn(*args, headers=outgoing, **kwargs)
                    result = "unknown"
                    try:
                        status = response.status_code
                        if (
                            isinstance(status, int)
                            and not isinstance(status, bool)
                            and 100 <= status <= 599
                        ):
                            result = "failed" if status >= 400 else "success"
                            trace.get_current_span().set_attribute(
                                "http.response.status_code", status
                            )
                    except Exception:
                        pass
                    finish(result)
                    return response

            return wrapped

        return decorate
