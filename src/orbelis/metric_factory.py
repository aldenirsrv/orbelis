"""Optional metrics and namespace configuration."""

from contextlib import nullcontext

ALL_PROFILES = frozenset(
    {
        "business",
        "http",
        "process",
        "operations",
        "dependencies",
        "database",
        "execution",
        "cache",
        "telemetry",
    }
)


class DisabledMetric:
    """Metric facade that does not create any time series for disabled profiles."""

    def labels(self, *args, **kwargs):
        return self

    def inc(self, *args, **kwargs):
        pass

    def dec(self, *args, **kwargs):
        pass

    def observe(self, *args, **kwargs):
        pass

    def set(self, *args, **kwargs):
        pass

    def set_function(self, *args, **kwargs):
        pass

    def track_inprogress(self):
        return nullcontext()


def metric_factory(prefix, profiles):
    def register(metric, name, description, *args, profile, **kwargs):
        if profile not in profiles:
            return DisabledMetric()
        return metric(name, description, *args, namespace=prefix, **kwargs)

    return register
