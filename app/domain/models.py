"""In-memory trip, student, and location types."""

from typing import TypedDict

from app.domain.status import StudentStatus, TripStatus

Location = dict[str, float]


class Telemetry(TypedDict):
    bus_id: str
    trip_id: str
    sequence: int
    lat: float
    lon: float


class StudentDefinition(TypedDict):
    id: str
    name: str
    parent_token_hash: str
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
    bus_id: str
    route_id: str
    status: TripStatus
    failure_reason: str | None
    current_location: Location | None
    students: dict[str, StudentState]
