"""The bus <-> backend messaging contract (MQTT topics) and bus identity.

    bus/{bus_id}/location   device -> API   {"trip_id", "sequence", "lat", "lon"}
    bus/{bus_id}/trip       API -> device   {"trip_id", "stops": [{"lat", "lon"}, ...], "steps_per_segment"}

The assignment carries the route's stops. A device samples ``steps_per_segment``
GPS fixes between consecutive stops, and ``sequence`` is the zero-based index of
a fix in that sampled route (boarding is derived from it until geofencing lands).
"""
import json
import math
from dataclasses import dataclass

from app.domain.models import Location

DEFAULT_BUS_ID = "bus-1"
STEPS_PER_SEGMENT = 300
MAX_STEPS_PER_SEGMENT = 10_000
# Restricted so an ID can never inject MQTT topic separators or wildcards.
BUS_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
LOCATION_SUBSCRIPTION = "bus/+/location"


def location_topic(bus_id: str) -> str:
    return f"bus/{bus_id}/location"


def trip_topic(bus_id: str) -> str:
    return f"bus/{bus_id}/trip"


def _bus_id_from_topic(topic: str, leaf: str) -> str | None:
    parts = topic.split("/")
    if len(parts) == 3 and parts[0] == "bus" and parts[2] == leaf and parts[1]:
        return parts[1]
    return None


def bus_id_from_location_topic(topic: str) -> str | None:
    return _bus_id_from_topic(topic, "location")


def bus_id_from_trip_topic(topic: str) -> str | None:
    return _bus_id_from_topic(topic, "trip")


def is_valid_coordinate(lat: float, lon: float) -> bool:
    return (math.isfinite(lat) and math.isfinite(lon)
            and -90 <= lat <= 90 and -180 <= lon <= 180)


def route_length(stop_count: int, steps_per_segment: int = STEPS_PER_SEGMENT) -> int:
    """Number of GPS fixes along a route with ``stop_count`` stops."""
    return (stop_count - 1) * steps_per_segment + 1


@dataclass(frozen=True)
class TripAssignment:
    trip_id: str
    stops: tuple[Location, ...]
    steps_per_segment: int


def trip_assignment_payload(trip_id: str, stops: tuple[Location, ...]) -> str:
    return json.dumps({
        "trip_id": trip_id,
        "stops": [{"lat": stop["lat"], "lon": stop["lon"]} for stop in stops],
        "steps_per_segment": STEPS_PER_SEGMENT,
    })


def parse_trip_assignment(payload: bytes | bytearray) -> TripAssignment | None:
    """The reader that matches ``trip_assignment_payload``; None for anything malformed."""
    try:
        raw = json.loads(payload.decode("utf-8"))
        trip_id = raw["trip_id"]
        steps = raw["steps_per_segment"]
        stops = tuple({"lat": float(s["lat"]), "lon": float(s["lon"])} for s in raw["stops"])
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None
    valid_stops = len(stops) >= 2 and all(is_valid_coordinate(s["lat"], s["lon"]) for s in stops)
    valid_steps = type(steps) is int and 1 <= steps <= MAX_STEPS_PER_SEGMENT
    if not (isinstance(trip_id, str) and trip_id.strip() and valid_stops and valid_steps):
        return None
    return TripAssignment(trip_id, stops, steps)
