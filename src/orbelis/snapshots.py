"""Atomic, bounded snapshots for periodically measured business state."""

from dataclasses import dataclass
from math import isfinite
from threading import Lock
from typing import Mapping, Iterable, Protocol

from prometheus_client.core import GaugeMetricFamily

from .business import validate_names


@dataclass(frozen=True)
class SnapshotGauge:
    name: str
    description: str
    labels: tuple[str, ...] = ()

    def __post_init__(self):
        validate_names([self.name])
        object.__setattr__(self, "labels", validate_names(self.labels))
        if not isinstance(self.description, str) or not self.description:
            raise ValueError("Snapshot gauge description must be nonempty")


class Snapshot(Protocol):
    def replace(self, values: Mapping[str, Iterable[tuple[float, Mapping[str, str]]]]) -> bool:
        """Replace every family together. Invalid input preserves the previous snapshot."""
        ...


class _GaugeSnapshot:
    def __init__(self, definitions, config):
        self.definitions = tuple(definitions)
        if not self.definitions or not all(isinstance(d, SnapshotGauge) for d in self.definitions):
            raise ValueError("Provide one or more SnapshotGauge definitions")
        validate_names(d.name for d in self.definitions)
        self.limit = config.max_business_series
        self.prefix = config.metric_prefix
        self.enabled = "business" in config.profiles
        self._values = ()
        self._lock = Lock()

    def _family(self, definition):
        name = f"{self.prefix}_{definition.name}" if self.prefix else definition.name
        return GaugeMetricFamily(name, definition.description, labels=definition.labels)

    def describe(self):
        return [self._family(definition) for definition in self.definitions]

    def collect(self):
        with self._lock:
            return self._values

    def replace(self, values):
        if not self.enabled:
            return False
        try:
            if set(values) != {d.name for d in self.definitions}:
                return False
            next_values = []
            for definition in self.definitions:
                family = self._family(definition)
                seen = set()
                for value, labels in values[definition.name]:
                    if type(value) not in (int, float) or not isfinite(value):
                        return False
                    if set(labels) != set(definition.labels):
                        return False
                    key = tuple(labels[label] for label in definition.labels)
                    if any(not isinstance(v, str) or not v or len(v) > 128 for v in key):
                        return False
                    if key in seen or len(seen) >= self.limit:
                        return False
                    seen.add(key)
                    family.add_metric(key, value)
                next_values.append(family)
            with self._lock:
                self._values = tuple(next_values)
            return True
        except Exception:
            return False
