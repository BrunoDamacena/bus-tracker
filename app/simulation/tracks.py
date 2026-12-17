"""The GPS fixes a simulated bus reports: a recorded GPX track when one covers the route.

A real bus knows which streets it drives; the trip assignment only names the stops. So the
simulator looks for a track in ``gpx/`` that visits exactly those stops in order, and falls
back to straight lines between them (routes created or edited through the admin API).
"""
import functools
from collections.abc import Sequence
from pathlib import Path
from xml.etree import ElementTree

from app.domain.geo import first_fence_reached, within_fence
from app.domain.models import Location
from app.simulation.route import interpolate_route

GPX_DIR = Path(__file__).parent / "gpx"
_TRACK_POINT = "{http://www.topografix.com/GPX/1/1}trkpt"


@functools.cache
def load_tracks(directory: Path = GPX_DIR) -> tuple[tuple[Location, ...], ...]:
    return tuple(
        tuple(
            {"lat": float(point.attrib["lat"]), "lon": float(point.attrib["lon"])}
            for point in ElementTree.parse(path).iter(_TRACK_POINT)
        )
        for path in sorted(directory.glob("*.gpx"))
    )


def serves(fixes: Sequence[Location], stops: Sequence[Location]) -> bool:
    """True if driving ``fixes`` reaches every stop in order, from the first to the school.

    Uses the API's own geofence rule, so a track never skips a stop or ends a trip early.
    """
    if not fixes or not within_fence(fixes[0], stops[0]):
        return False
    next_stop = 0
    for fix in fixes:
        reached = first_fence_reached(fix, stops, next_stop)
        if reached is None:
            continue
        if reached != next_stop:
            return False
        next_stop += 1
        if next_stop == len(stops):
            return True
    return False


def route_fixes(stops: Sequence[Location], steps_per_segment: int) -> list[Location]:
    for track in load_tracks():
        if serves(track, stops):
            return [fix.copy() for fix in track]
    return interpolate_route(list(stops), steps_per_segment)
