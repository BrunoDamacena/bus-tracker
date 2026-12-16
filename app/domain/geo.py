"""Distance and geofence math. Pure functions over ``{"lat", "lon"}`` points."""
import math
from collections.abc import Sequence

from app.domain.models import Location

# A fixed domain rule, not a deployment setting: the API, the catalog validation and
# the end-to-end verifier must all agree on it.
GEOFENCE_RADIUS_M = 50.0
_EARTH_RADIUS_M = 6_371_000.0


def distance_m(a: Location, b: Location) -> float:
    """Great-circle (haversine) distance in metres."""
    lat1, lat2 = math.radians(a["lat"]), math.radians(b["lat"])
    d_lat = lat2 - lat1
    d_lon = math.radians(b["lon"] - a["lon"])
    h = math.sin(d_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(d_lon / 2) ** 2
    return 2 * _EARTH_RADIUS_M * math.asin(math.sqrt(h))


def within_fence(point: Location, center: Location, radius_m: float = GEOFENCE_RADIUS_M) -> bool:
    return distance_m(point, center) <= radius_m


def first_fix_within(
    fixes: Sequence[Location], center: Location, start: int = 0
) -> int | None:
    """Index of the first fix at or after ``start`` inside the fence around ``center``."""
    return next((i for i in range(start, len(fixes)) if within_fence(fixes[i], center)), None)


def fences_overlap(stops: Sequence[Location], radius_m: float = GEOFENCE_RADIUS_M) -> bool:
    """True if any two stops are close enough for one fix to fall inside both fences."""
    return any(
        distance_m(stops[i], stops[j]) <= 2 * radius_m
        for i in range(len(stops))
        for j in range(i + 1, len(stops))
    )
