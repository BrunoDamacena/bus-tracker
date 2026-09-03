from typing import Literal, TypedDict

from app.entities.models import Location
from app.entities.status import StudentStatus


class StudentStatusEvent(TypedDict):
    type: Literal["student_status"]
    student_id: str
    status: StudentStatus


class LocationEvent(TypedDict):
    type: Literal["location"]
    student_id: str
    location: Location


StudentEvent = StudentStatusEvent | LocationEvent


def status_event(student_id: str, status: StudentStatus) -> StudentStatusEvent:
    return {"type": "student_status", "student_id": student_id, "status": status}


def location_event(student_id: str, location: Location) -> LocationEvent:
    return {"type": "location", "student_id": student_id, "location": location.copy()}
