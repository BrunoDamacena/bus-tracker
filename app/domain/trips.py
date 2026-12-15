"""Pure trip rules: no I/O, no asyncio, no locks. Unit-testable in isolation."""
from app.domain.buses import DEFAULT_BUS_ID
from app.domain.events import StudentEvent, location_event, status_event
from app.domain.models import Location, StudentDefinition, TripState
from app.domain.status import StudentStatus, TripStatus


def build_trip(
    trip_id: str, definitions: tuple[StudentDefinition, ...], bus_id: str = DEFAULT_BUS_ID
) -> TripState:
    return {
        "id": trip_id,
        "bus_id": bus_id,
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
