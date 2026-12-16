"""Distance and geofence math. Pure functions over ``{"lat", "lon"}`` points."""
import math
from collections.abc import Sequence
from itertools import combinations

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


def within_fence(point: Location, center: Location) -> bool:
    return distance_m(point, center) <= GEOFENCE_RADIUS_M


def first_fix_within(fixes: Sequence[Location], center: Location) -> int | None:
    """Index of the first fix inside the fence around ``center``."""
    return next((i for i, fix in enumerate(fixes) if within_fence(fix, center)), None)


def first_fence_reached(point: Location, stops: Sequence[Location], start: int = 0) -> int | None:
    """Index of the first stop at or after ``start`` whose fence contains ``point``."""
    return next((j for j in range(start, len(stops)) if within_fence(point, stops[j])), None)


def fences_overlap(stops: Sequence[Location]) -> bool:
    """True if any two stops are close enough for one fix to fall inside both fences."""
    return any(distance_m(a, b) <= 2 * GEOFENCE_RADIUS_M for a, b in combinations(stops, 2))
