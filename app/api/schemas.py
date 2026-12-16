from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.domain.buses import BUS_ID_PATTERN, DEFAULT_BUS_ID
from app.domain.catalog import Bus, Guardian, Route, Stop

# IDs appear in URLs and MQTT topics, so keep them to a safe alphabet.
EntityId = Annotated[str, Field(pattern=BUS_ID_PATTERN)]
Name = Annotated[str, Field(min_length=1, max_length=200)]
# Deliberately simple: one "@", no spaces, a dot in the domain. Stored and compared lowercase.
Email = Annotated[str, StringConstraints(
    strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
)]
# Upper bound: scrypt cost grows with input, so an unbounded password is a cheap DoS.
Password = Annotated[str, Field(min_length=8, max_length=128)]


class StartTripRequest(BaseModel):
    bus_id: EntityId = DEFAULT_BUS_ID
    # Defaults to the bus's own route.
    route_id: EntityId | None = None


class StopBody(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: Name
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class RouteBody(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: EntityId
    name: Name
    stops: Annotated[list[StopBody], Field(min_length=2)]

    def to_entity(self) -> Route:
        return Route(self.id, self.name, tuple(Stop(s.name, s.lat, s.lon) for s in self.stops))



class BusBody(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: EntityId
    name: Name
    route_id: EntityId | None = None

    def to_entity(self) -> Bus:
        return Bus(self.id, self.name, self.route_id)



class StudentBody(BaseModel):
    id: EntityId
    name: Name
    route_id: EntityId
    pickup_stop: int = Field(ge=0)


class StudentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    route_id: str
    pickup_stop: int


class ChildView(StudentView):
    """A guardian's student and the trip to follow right now, if their route has one running."""

    active_trip_id: str | None = None


class GuardianBody(BaseModel):
    """Request body. The password is write-only: only its scrypt hash is stored."""

    id: EntityId
    name: Name
    email: Email
    password: Password
    student_ids: list[EntityId] = []

    def to_entity(self, password_hash: str) -> Guardian:
        return Guardian(
            self.id, self.name, self.email, password_hash, tuple(dict.fromkeys(self.student_ids))
        )


class GuardianView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    email: str
    student_ids: list[str]


class LoginRequest(BaseModel):
    email: Email
    password: Annotated[str, Field(min_length=1, max_length=128)]


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
