"""Interfaces the application layer depends on; infrastructure implements them."""
from collections.abc import Sequence
from typing import Protocol, TypeVar

from app.domain.catalog import Bus, Guardian, Route, Student
from app.domain.events import StudentEvent
from app.domain.models import Location, StudentDefinition, TripState

T = TypeVar("T")


class BusDispatcher(Protocol):
    """Tells a bus which trip it is driving; the bus then reports telemetry for it."""

    @property
    def is_connected(self) -> bool: ...

    def dispatch_trip(self, bus_id: str, trip_id: str, stops: tuple[Location, ...]) -> None: ...


class StudentEventBroadcaster(Protocol):
    async def broadcast(self, key: tuple[str, str], event: StudentEvent) -> None: ...


class TripRepository(Protocol):
    """Durable trip history.

    The controller keeps the active trip in memory and writes here only on
    transitions (start, boarding, drop-off, completion, failure), never per GPS fix.
    """

    async def save(self, trip: TripState, definitions: tuple[StudentDefinition, ...]) -> None: ...

    async def get(
        self, trip_id: str
    ) -> tuple[TripState, tuple[StudentDefinition, ...]] | None: ...

    async def fail_interrupted(self) -> int:
        """Mark trips left IN_PROGRESS by a previous process as FAILED/INTERRUPTED."""
        ...


class Store(Protocol[T]):
    """Keyed storage for one catalog entity. ``save`` is an upsert."""

    async def list(self) -> Sequence[T]: ...

    async def get(self, entity_id: str) -> T | None: ...

    async def save(self, entity: T) -> None: ...

    async def delete(self, entity_id: str) -> bool: ...


class StudentStore(Store[Student], Protocol):
    async def on_route(self, route_id: str) -> Sequence[Student]: ...


class GuardianStore(Store[Guardian], Protocol):
    async def by_email(self, email: str) -> Guardian | None: ...

    async def with_student(self, student_id: str) -> Sequence[Guardian]: ...


class CatalogRepository(Protocol):
    # Read-only members, so concrete stores (subtypes) satisfy the protocol.
    @property
    def buses(self) -> Store[Bus]: ...

    @property
    def routes(self) -> Store[Route]: ...

    @property
    def students(self) -> StudentStore: ...

    @property
    def guardians(self) -> GuardianStore: ...
