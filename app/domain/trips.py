"""Pure trip rules: no I/O, no asyncio, no locks. Unit-testable in isolation."""
from collections.abc import Sequence
from dataclasses import dataclass

from app.domain.buses import STEPS_PER_SEGMENT, route_length
from app.domain.catalog import Route, Student
from app.domain.events import StudentEvent, location_event, status_event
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
    route_length: int


def student_definition(student: Student, last_stop: int) -> StudentDefinition:
    """Stops become route indexes: stop ``k`` is the ``k * STEPS_PER_SEGMENT``-th GPS fix."""
    return StudentDefinition(
        id=student.id,
        name=student.name,
        parent_token_hash=student.parent_token_hash,
        pickup_route_index=student.pickup_stop * STEPS_PER_SEGMENT,
        dropoff_route_index=last_stop * STEPS_PER_SEGMENT,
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
        route_length=route_length(len(route.stops)),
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
                "pickup_route_index": student["pickup_route_index"],
                "dropoff_route_index": student["dropoff_route_index"],
            }
            for student in definitions
        },
    }


def apply_location(
    trip: TripState, sequence: int, location: Location
) -> list[tuple[str, StudentEvent]]:
    """Record an accepted GPS fix and return the ordered (student_id, event) pairs to emit.

    Sequence is the mock route index. Crossing a pickup boards the student
    before that student sees the location; reaching the drop-off sends the final
    location, then DROPPED_OFF. Missing positions are never synthesized.
    """
    trip["current_location"] = location
    emitted: list[tuple[str, StudentEvent]] = []
    for student in trip["students"].values():
        student_id = student["id"]
        if student["status"] == StudentStatus.WAITING and sequence >= student["pickup_route_index"]:
            student["status"] = StudentStatus.ON_BUS
            emitted.append((student_id, status_event(student_id, StudentStatus.ON_BUS)))
        if student["status"] == StudentStatus.ON_BUS and sequence <= student["dropoff_route_index"]:
            emitted.append((student_id, location_event(student_id, location)))
        if student["status"] == StudentStatus.ON_BUS and sequence >= student["dropoff_route_index"]:
            student["status"] = StudentStatus.DROPPED_OFF
            emitted.append((student_id, status_event(student_id, StudentStatus.DROPPED_OFF)))
    return emitted
