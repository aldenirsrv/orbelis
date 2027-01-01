"""Run with python examples/extensions.py after installing Orbelis."""

import asyncio
from datetime import datetime, timedelta, timezone

from orbelis import Config, IntegrationMonitor, create_observer, lifespan


async def main():
    store = create_observer(config=Config("retail", metric_prefix="retail"))
    orders = store.business.counter("orders", "Completed purchases", labels=("channel",))
    async with lifespan(store):
        orders.record(channel="web")
        store.log_event("purchase.completed")

    fleet = create_observer(config=Config("warehouse", metric_prefix="warehouse"))
    devices = IntegrationMonitor(fleet, dimensions=("site", "resource"))
    labels = dict(site="west", resource="scanner_1")

    async def check():
        # Replace this simulation with an approved, read-only device check.
        return True

    async with lifespan(fleet):
        with devices.lifecycle("scanner", "register", **labels) as result:
            result.response(201)
        with devices.operation("scanner", "read", **labels):
            await asyncio.sleep(0)
        healthy = await devices.probe("scanner", check, timeout=2, **labels)
        expires = datetime.now(timezone.utc) + timedelta(days=2)
        state = devices.credential("scanner", expires, **labels)
        devices.quota("scanner", used=8, limit=10, **labels)
        print(f"healthy={healthy} credential={state}")


if __name__ == "__main__":
    asyncio.run(main())
