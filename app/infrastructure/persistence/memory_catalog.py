"""Database-free catalog: the default without DATABASE_URL, and the test fake."""
from collections.abc import Sequence
from typing import Generic, TypeVar

from app.domain.catalog import Bus, Route, Student

T = TypeVar("T", Bus, Route, Student)


class MemoryStore(Generic[T]):
    def __init__(self) -> None:
        self._items: dict[str, T] = {}

    async def list(self) -> list[T]:
        return sorted(self._items.values(), key=lambda item: item.id)

    async def get(self, entity_id: str) -> T | None:
        return self._items.get(entity_id)

    async def save(self, entity: T) -> None:
        self._items[entity.id] = entity

    async def delete(self, entity_id: str) -> bool:
        return self._items.pop(entity_id, None) is not None


class MemoryStudentStore(MemoryStore[Student]):
    async def on_route(self, route_id: str) -> Sequence[Student]:
        return [s for s in await self.list() if s.route_id == route_id]


class MemoryCatalog:
    def __init__(self) -> None:
        self.buses: MemoryStore[Bus] = MemoryStore()
        self.routes: MemoryStore[Route] = MemoryStore()
        self.students = MemoryStudentStore()
