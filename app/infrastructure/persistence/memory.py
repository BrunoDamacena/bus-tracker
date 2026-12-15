"""Database-free repository: the default when DATABASE_URL is unset, and the test fake."""
import copy

from app.application.ports import TripRepository
from app.domain.models import StudentDefinition, TripState
from app.domain.status import FAILURE_INTERRUPTED, TripStatus

Stored = tuple[TripState, tuple[StudentDefinition, ...]]


class InMemoryTripRepository:
    def __init__(self) -> None:
        self._trips: dict[str, Stored] = {}

    async def save(self, trip: TripState, definitions: tuple[StudentDefinition, ...]) -> None:
        self._trips[trip["id"]] = (copy.deepcopy(trip), definitions)

    async def get(self, trip_id: str) -> Stored | None:
        stored = self._trips.get(trip_id)
        return copy.deepcopy(stored) if stored is not None else None

    async def fail_interrupted(self) -> int:
        count = 0
        for trip, _ in self._trips.values():
            if trip["status"] == TripStatus.IN_PROGRESS:
                trip["status"] = TripStatus.FAILED
                trip["failure_reason"] = FAILURE_INTERRUPTED
                count += 1
        return count


_: type[TripRepository] = InMemoryTripRepository  # structural conformance check
