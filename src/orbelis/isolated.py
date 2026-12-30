"""Fail-open adapters: instrumentation must not replace application outcomes."""

from contextlib import asynccontextmanager, contextmanager
import sys


class NoopSpan:
    def set_attribute(self, *args, **kwargs):
        pass

    def update_name(self, *args, **kwargs):
        pass


def _call(fn, *args, fallback=None, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:
        return fallback


@contextmanager
def safe_context(factory, fallback=None):
    try:
        context = factory()
        value = context.__enter__()
    except Exception:
        yield fallback
        return
    try:
        yield value
    except BaseException:
        _call(context.__exit__, *sys.exc_info())
        raise
    else:
        _call(context.__exit__, None, None, None)


@asynccontextmanager
async def safe_async_context(factory):
    try:
        context = factory()
        value = await context.__aenter__()
    except Exception:
        yield None
        return
    try:
        yield value
    except BaseException:
        try:
            await context.__aexit__(*sys.exc_info())
        except Exception:
            pass
        raise
    else:
        try:
            await context.__aexit__(None, None, None)
        except Exception:
            pass


class _SafeSpan:
    def __init__(self, span):
        self.span = span

    def set_attribute(self, *args, **kwargs):
        _call(self.span.set_attribute, *args, **kwargs)

    def update_name(self, *args, **kwargs):
        _call(self.span.update_name, *args, **kwargs)


class SafeTracing:
    def __init__(self, adapter):
        self.adapter = adapter

    def lifespan(self):
        return safe_async_context(self.adapter.lifespan)

    @contextmanager
    def start(self, *args, **kwargs):
        with safe_context(lambda: self.adapter.start(*args, **kwargs), NoopSpan()) as span:
            yield _SafeSpan(span)

    def correlation(self):
        return _call(self.adapter.correlation, fallback={}) or {}

    def inject(self, headers):
        _call(self.adapter.inject, headers)

    def mark_error(self, span, error_type):
        _call(self.adapter.mark_error, getattr(span, "span", span), error_type)


class SafeMetrics:
    def __init__(self, adapter):
        self.adapter = adapter

    def in_progress(self):
        return safe_context(self.adapter.in_progress)

    def __getattr__(self, name):
        method = getattr(self.adapter, name, lambda *args, **kwargs: None)
        return lambda *args, **kwargs: _call(method, *args, **kwargs)


class SafeLog:
    def __init__(self, adapter):
        self.adapter = adapter

    def emit(self, *args, **kwargs):
        _call(self.adapter.emit, *args, **kwargs)
