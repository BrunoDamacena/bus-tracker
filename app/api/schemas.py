from typing import Annotated

from pydantic import BaseModel, Field

from app.domain.buses import BUS_ID_PATTERN, DEFAULT_BUS_ID
from app.domain.catalog import Bus, Route, Stop, Student

# IDs appear in URLs and MQTT topics, so keep them to a safe alphabet.
EntityId = Annotated[str, Field(pattern=BUS_ID_PATTERN)]
Name = Annotated[str, Field(min_length=1, max_length=200)]


class StartTripRequest(BaseModel):
    bus_id: EntityId = DEFAULT_BUS_ID
    # Defaults to the bus's own route.
    route_id: EntityId | None = None


class StopBody(BaseModel):
    name: Name
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class RouteBody(BaseModel):
    id: EntityId
    name: Name
    stops: Annotated[list[StopBody], Field(min_length=2)]

    def to_entity(self) -> Route:
        return Route(self.id, self.name, tuple(Stop(s.name, s.lat, s.lon) for s in self.stops))

    @classmethod
    def of(cls, route: Route) -> "RouteBody":
        return cls(
            id=route.id, name=route.name,
            stops=[StopBody(name=s.name, lat=s.lat, lon=s.lon) for s in route.stops],
        )


class BusBody(BaseModel):
    id: EntityId
    name: Name
    route_id: EntityId | None = None

    def to_entity(self) -> Bus:
        return Bus(self.id, self.name, self.route_id)

    @classmethod
    def of(cls, bus: Bus) -> "BusBody":
        return cls(id=bus.id, name=bus.name, route_id=bus.route_id)


class StudentBody(BaseModel):
    """Request body. The parent token is write-only: only its digest is stored."""

    id: EntityId
    name: Name
    route_id: EntityId
    pickup_stop: int = Field(ge=0)
    parent_token: str = Field(min_length=1)


class StudentView(BaseModel):
    id: str
    name: str
    route_id: str
    pickup_stop: int

    @classmethod
    def of(cls, student: Student) -> "StudentView":
        return cls(
            id=student.id, name=student.name,
            route_id=student.route_id, pickup_stop=student.pickup_stop,
        )
