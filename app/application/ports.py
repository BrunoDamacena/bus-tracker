"""Interfaces the application layer depends on; infrastructure implements them."""
from typing import Protocol

from app.domain.events import StudentEvent
from app.domain.models import StudentDefinition, TripState


class BusDispatcher(Protocol):
    """Tells a bus which trip it is driving; the bus then reports telemetry for it."""

    @property
    def is_connected(self) -> bool: ...

    def dispatch_trip(self, bus_id: str, trip_id: str) -> None: ...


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
