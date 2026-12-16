"""Pure trip rules: no I/O, no asyncio, no locks. Unit-testable in isolation."""
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

from app.domain.catalog import Route, Student
from app.domain.events import StudentEvent, location_event, status_event
from app.domain.geo import within_fence
from app.domain.models import Location, StudentDefinition, TripState
from app.domain.status import StudentStatus, TripStatus


@dataclass(frozen=True)
class TripPlan:
    """Everything a trip needs, snapshotted from the catalog when it starts.

    Later catalog edits never change a trip that is running or already in history.
    """

    bus_id: str
    route_id: str
    stops: tuple[Location, ...]
    definitions: tuple[StudentDefinition, ...]


def student_definition(student: Student, last_stop: int) -> StudentDefinition:
    return StudentDefinition(
        id=student.id,
        name=student.name,
        parent_token_hash=student.parent_token_hash,
        pickup_stop=student.pickup_stop,
        dropoff_stop=last_stop,  # the school: the last stop of every route
    )


def plan_trip(bus_id: str, route: Route, students: Sequence[Student]) -> TripPlan:
    last = len(route.stops) - 1
    definitions = tuple(
        student_definition(student, last)
        for student in sorted(students, key=lambda s: (s.pickup_stop, s.id))
    )
    return TripPlan(
        bus_id=bus_id,
        route_id=route.id,
        stops=tuple({"lat": stop.lat, "lon": stop.lon} for stop in route.stops),
        definitions=definitions,
    )


def build_trip(
    trip_id: str, definitions: tuple[StudentDefinition, ...], bus_id: str, route_id: str
) -> TripState:
    return {
        "id": trip_id,
        "bus_id": bus_id,
        "route_id": route_id,
        "status": TripStatus.IN_PROGRESS,
        "failure_reason": None,
        "current_location": None,
        "students": {
            student["id"]: {
                "id": student["id"],
                "name": student["name"],
                "status": StudentStatus.WAITING,
                "pickup_stop": student["pickup_stop"],
                "dropoff_stop": student["dropoff_stop"],
            }
            for student in definitions
        },
    }


class LocationResult(NamedTuple):
    emitted: list[tuple[str, StudentEvent]]  # ordered (student_id, event) pairs
    next_stop: int  # the cursor: the first stop not yet reached
    completed: bool  # the bus reached the last stop


def apply_location(
    trip: TripState, stops: Sequence[Location], next_stop: int, location: Location
) -> LocationResult:
    """Record an accepted GPS fix and decide who boards, who sees it and who is dropped off.

    Stops are visited in order. A fix inside the geofence of stop ``j`` (at or after the
    cursor) reaches stop ``j`` and, if earlier stops were never seen, crosses them too, so
    students at skipped stops board rather than being stranded. The cursor only moves
    forward, so GPS jitter around a fence can never board or drop anyone twice. A fix outside
    every fence only delivers a location to students already on board. At most one fence can
    contain a fix because routes whose fences overlap are rejected when created.
    """
    trip["current_location"] = location
    reached = next(
        (j for j in range(next_stop, len(stops)) if within_fence(location, stops[j])), None
    )
    emitted: list[tuple[str, StudentEvent]] = []
    for student in trip["students"].values():
        student_id = student["id"]
        if (student["status"] == StudentStatus.WAITING
                and reached is not None and student["pickup_stop"] <= reached):
            student["status"] = StudentStatus.ON_BUS
            emitted.append((student_id, status_event(student_id, StudentStatus.ON_BUS)))
        if student["status"] == StudentStatus.ON_BUS:
            emitted.append((student_id, location_event(student_id, location)))
            if reached is not None and student["dropoff_stop"] <= reached:
                student["status"] = StudentStatus.DROPPED_OFF
                emitted.append((student_id, status_event(student_id, StudentStatus.DROPPED_OFF)))
    if reached is None:
        return LocationResult(emitted, next_stop, completed=False)
    return LocationResult(emitted, reached + 1, completed=reached == len(stops) - 1)
