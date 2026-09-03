from typing import Literal, TypedDict

from app.entities.models import Location
from app.entities.status import StudentStatus, TripStatus


class StudentStatusEvent(TypedDict):
    type: Literal["student_status"]
    student_id: str
    status: StudentStatus


class LocationEvent(TypedDict):
    type: Literal["location"]
    student_id: str
    location: Location


class TripStatusEvent(TypedDict):
    type: Literal["trip_status"]
    trip_id: str
    status: TripStatus
    failure_reason: str | None


StudentEvent = StudentStatusEvent | LocationEvent | TripStatusEvent


def trip_status_event(trip_id: str, status: TripStatus, reason: str | None) -> TripStatusEvent:
    return {"type": "trip_status", "trip_id": trip_id,
            "status": status, "failure_reason": reason}


def status_event(student_id: str, status: StudentStatus) -> StudentStatusEvent:
    return {"type": "student_status", "student_id": student_id, "status": status}


def location_event(student_id: str, location: Location) -> LocationEvent:
    return {"type": "location", "student_id": student_id, "location": location.copy()}
