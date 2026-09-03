import asyncio
import json
from collections.abc import Callable


from app.core.config import MQTT_TOPIC
from app.entities.models import Location
STEPS_PER_SEGMENT = 300

MOCK_ROUTE: list[Location] = [
    {"lat": -19.9568, "lon": -43.9155},  # Praca do Papa
    {"lat": -19.9387, "lon": -43.9342},  # Savassi
    {"lat": -19.9321, "lon": -43.9378},  # Praca da Liberdade
    {"lat": -19.9290, "lon": -43.9450},  # Lourdes
    {"lat": -19.9245, "lon": -43.9352},  # Mock school
]


def interpolate_route(
    points: list[Location], steps_per_segment: int = 10
) -> list[Location]:
    if steps_per_segment <= 0:
        raise ValueError("steps_per_segment must be greater than zero")
    if not points:
        return []

    route: list[Location] = []
    for index in range(len(points) - 1):
        start = points[index]
        end = points[index + 1]
        for step in range(steps_per_segment):
            progress = step / steps_per_segment
            route.append(
                {
                    "lat": start["lat"] + (end["lat"] - start["lat"]) * progress,
                    "lon": start["lon"] + (end["lon"] - start["lon"]) * progress,
                }
            )
    route.append(points[-1].copy())
    return route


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
