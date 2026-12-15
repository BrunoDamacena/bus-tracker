"""Mock bus: publishes the interpolated route to MQTT, one location per interval."""
import asyncio
import json
from collections.abc import Callable

from app.config import MQTT_TOPIC
from app.domain.models import Location


async def simulate_trip(
    publish: Callable[[str, str], None],
    route: list[Location],
    interval_seconds: float = 1.0,
    *,
    trip_id: str,
) -> None:
    if not route:
        return

    # The trip ID is returned before telemetry begins, giving clients time to
    # establish their trip-scoped WebSocket connections.
    await asyncio.sleep(max(interval_seconds, 1.0))
    for index, location in enumerate(route):
        publish(MQTT_TOPIC, json.dumps({"trip_id": trip_id, "sequence": index, **location}))
        if index < len(route) - 1:
            await asyncio.sleep(interval_seconds)
