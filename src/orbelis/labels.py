"""Bounded label dimensions independent of telemetry backends."""

from threading import Lock


class LabelBudget:
    def __init__(self, limit, *, reserved=(), overflow="overflow"):
        if type(limit) is not int or limit < 1:
            raise ValueError("Label limit must be a positive integer")
        self.limit = limit
        self.overflow = overflow
        self.reserved = frozenset((*reserved, overflow))
        self._seen = set()
        self._lock = Lock()

    def normalize(self, value):
        if value in self.reserved:
            return value
        with self._lock:
            if value in self._seen:
                return value
            if len(self._seen) >= self.limit:
                return self.overflow
            self._seen.add(value)
            return value
