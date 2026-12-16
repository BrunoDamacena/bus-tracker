"""The administrable catalog: what exists, independent of any trip."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Stop:
    name: str
    lat: float
    lon: float

    @property
    def location(self) -> dict[str, float]:
        return {"lat": self.lat, "lon": self.lon}


@dataclass(frozen=True)
class Route:
    """Ordered stops; the last stop is the school and every student's drop-off."""

    id: str
    name: str
    stops: tuple[Stop, ...]


@dataclass(frozen=True)
class Bus:
    id: str
    name: str
    route_id: str | None  # the route this bus drives unless a trip names another


@dataclass(frozen=True)
class Student:
    id: str
    name: str
    route_id: str
    pickup_stop: int  # index into the route's stops; never the last one (the school)
    parent_token_hash: str
