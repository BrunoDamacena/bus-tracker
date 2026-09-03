"""In-memory trip, student, and location types."""

from typing import TypedDict

from app.entities.status import StudentStatus, TripStatus

Location = dict[str, float]


class StudentDefinition(TypedDict):
    id: str
    name: str
    parent_token: str
    pickup_route_index: int
    dropoff_route_index: int


class StudentState(TypedDict):
    id: str
    name: str
    status: StudentStatus
    pickup_route_index: int
    dropoff_route_index: int


class TripState(TypedDict):
    id: str
    status: TripStatus
    current_location: Location | None
    students: dict[str, StudentState]
