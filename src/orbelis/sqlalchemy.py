"""Opt-in engine-local SQLAlchemy instrumentation without SQL text or bound values."""

from contextlib import contextmanager
from threading import Lock
from weakref import WeakKeyDictionary

from .isolated import _call

_lock = Lock()
_engines = WeakKeyDictionary()
_VERBS = frozenset({"SELECT", "INSERT", "UPDATE", "DELETE", "WITH", "SET", "MERGE", "CALL"})


@contextmanager
def instrument_sqlalchemy(engine, observer):
    """Attach once per engine, within the observer lifespan, and detach on exit."""
    from sqlalchemy import event

    engine = getattr(engine, "sync_engine", engine)
    name = engine.dialect.name
    key = "_orbelis_sql_span"
    with _lock:
        if engine in _engines:
            raise ValueError("SQLAlchemy engine is already instrumented")
        _engines[engine] = True

    def before(conn, cursor, statement, parameters, context, executemany):
        if context is None:
            return
        try:
            words = statement[:64].split(None, 1)
            verb = words[0].upper() if words else ""
            if verb not in _VERBS:
                verb = "QUERY"
            manager = observer.tracing.start(
                f"{name} {verb}",
                client=True,
                **{"db.system.name": name, "db.operation.name": verb},
            )
            span = manager.__enter__()
        except Exception:
            return
        try:
            setattr(context, key, (manager, span))
        except Exception:
            _call(manager.__exit__, None, None, None)

    def finish(context, error=None):
        current = getattr(context, key, None)
        if current:
            manager, span = current
            delattr(context, key)
            try:
                if error is not None:
                    _call(observer.tracing.mark_error, span, type(error).__name__)
            finally:
                _call(manager.__exit__, None, None, None)

    def after(conn, cursor, statement, parameters, context, executemany):
        _call(finish, context)

    def failed(exception_context):
        _call(finish, exception_context.execution_context, exception_context.original_exception)

    registered = []
    try:
        for signal, callback in (
            ("before_cursor_execute", before),
            ("after_cursor_execute", after),
            ("handle_error", failed),
        ):
            event.listen(engine, signal, callback)
            registered.append((signal, callback))
        yield engine
    finally:
        for signal, callback in reversed(registered):
            event.remove(engine, signal, callback)
        with _lock:
            _engines.pop(engine, None)
