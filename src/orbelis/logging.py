"""Bounded best-effort structured event logging with service-specific output."""

from contextlib import contextmanager
from datetime import datetime, timezone
from queue import Queue, Full, Empty
from threading import Event, Thread
import json
import logging
import sys

# Only low-risk operational fields are accepted. No user payloads or credentials.
FIELDS = frozenset(
    {
        "trace_id",
        "request_id",
        "span_id",
        "operation",
        "method",
        "route",
        "status",
        "error_type",
        "duration_ms",
        "outcome",
        "connector",
        "stage",
        "attempt",
    }
)


class EventLog:
    def __init__(self, config, on_drop=lambda: None):
        self.config = config
        self.fields = FIELDS | config.extra_log_fields
        self.on_drop = on_drop
        self.queue = Queue(maxsize=config.log_queue_size)
        self.stopping = Event()
        self.worker = None

    def _dropped(self):
        try:
            self.on_drop()
        except Exception:
            pass

    def emit(self, event, level, **fields):
        # Bound individual records as well as the number of queued records.
        # Allowed fields still must contain non-sensitive, low-cardinality values.
        def bounded(value):
            return value[:512] if isinstance(value, str) else value

        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "service": bounded(self.config.service_name),
            "event": bounded(event) if isinstance(event, str) else "unknown",
            "level": level
            if isinstance(level, str)
            and level in {"DEBUG", "INFO", "WARN", "WARNING", "ERROR", "CRITICAL"}
            else "INFO",
            **{
                k: bounded(v)
                for k, v in fields.items()
                if k in self.fields and isinstance(v, (str, int, float, bool, type(None)))
            },
        }
        try:
            self.queue.put_nowait(record)
        except Full:
            self._dropped()

    def _run(self):
        while not self.stopping.is_set() or not self.queue.empty():
            try:
                record = self.queue.get(timeout=0.05)
            except Empty:
                continue
            try:
                stream = sys.stderr if self.config.log_stream == "stderr" else sys.stdout
                stream.write(json.dumps(record) + "\n")
                stream.flush()
            except Exception:
                self._dropped()

    @contextmanager
    def lifespan(self):
        self.stopping.clear()
        self.worker = Thread(target=self._run, daemon=True, name="service-event-log")
        self.worker.start()
        try:
            yield
        finally:
            self.stopping.set()
            self.worker.join(timeout=2)


@contextmanager
def redact_asgi_errors(logger_name="uvicorn.error"):
    """Suppress raw ASGI exception messages; Orbelis records the safe error type."""

    def sanitize(record):
        if record.exc_info and "Exception in ASGI application" in record.getMessage():
            record.msg = "ASGI request failed (%s). See the correlated http.request event."
            record.args = (record.exc_info[0].__name__,)
            record.exc_info = record.exc_text = None
        return True

    logger = logging.getLogger(logger_name)
    logger.addFilter(sanitize)
    try:
        yield
    finally:
        logger.removeFilter(sanitize)
