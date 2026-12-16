"""PostgreSQL catalog stores (SQLAlchemy 2 async)."""
from collections.abc import Sequence
from typing import Any, Generic, TypeVar

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.domain.catalog import Bus, Route, Stop, Student
from app.infrastructure.persistence.tables import BusRow, RouteRow, RouteStopRow, StudentRow

Sessions = async_sessionmaker[AsyncSession]
E = TypeVar("E")


class _PostgresStore(Generic[E]):
    """get / list / upsert / delete for one table; subclasses map rows to entities."""

    row: Any  # the mapped class; its primary key is ``id``

    def __init__(self, sessions: Sessions) -> None:
        self._sessions = sessions

    def _entity(self, row: Any) -> E:
        raise NotImplementedError

    def _values(self, entity: E) -> dict[str, Any]:
        raise NotImplementedError

    async def list(self) -> Sequence[E]:
        async with self._sessions() as session:
            rows = (await session.scalars(select(self.row).order_by(self.row.id))).all()
        return [self._entity(r) for r in rows]

    async def get(self, entity_id: str) -> E | None:
        async with self._sessions() as session:
            row = await session.get(self.row, entity_id)
        return self._entity(row) if row else None

    async def save(self, entity: E) -> None:
        async with self._sessions.begin() as session:
            await self._upsert(session, entity)

    async def _upsert(self, session: AsyncSession, entity: E) -> None:
        values = self._values(entity)
        stmt = insert(self.row).values(**values)
        await session.execute(stmt.on_conflict_do_update(
            index_elements=[self.row.id],
            set_={k: stmt.excluded[k] for k in values if k != "id"},
        ))

    async def delete(self, entity_id: str) -> bool:
        async with self._sessions.begin() as session:
            result = await session.execute(delete(self.row).where(self.row.id == entity_id))
        return bool(result.rowcount)  # type: ignore[attr-defined]


class PostgresBusStore(_PostgresStore[Bus]):
    row = BusRow

    def _entity(self, row: BusRow) -> Bus:
        return Bus(row.id, row.name, row.route_id)

    def _values(self, entity: Bus) -> dict[str, Any]:
        return {"id": entity.id, "name": entity.name, "route_id": entity.route_id}


class PostgresStudentStore(_PostgresStore[Student]):
    row = StudentRow

    def _entity(self, row: StudentRow) -> Student:
        return Student(row.id, row.name, row.route_id, row.pickup_stop, row.parent_token_hash)

    def _values(self, entity: Student) -> dict[str, Any]:
        return {
            "id": entity.id, "name": entity.name, "route_id": entity.route_id,
            "pickup_stop": entity.pickup_stop, "parent_token_hash": entity.parent_token_hash,
        }

    async def on_route(self, route_id: str) -> Sequence[Student]:
        async with self._sessions() as session:
            rows = (await session.scalars(
                select(StudentRow).where(StudentRow.route_id == route_id).order_by(StudentRow.id)
            )).all()
        return [self._entity(r) for r in rows]


class PostgresRouteStore(_PostgresStore[Route]):
    """A route is its row plus ordered stops, read and replaced together."""

    row = RouteRow

    def _values(self, entity: Route) -> dict[str, Any]:
        return {"id": entity.id, "name": entity.name}

    async def _routes(self, session: AsyncSession, rows: Sequence[RouteRow]) -> list[Route]:
        if not rows:
            return []
        stops = (await session.scalars(
            select(RouteStopRow)
            .where(RouteStopRow.route_id.in_([r.id for r in rows]))
            .order_by(RouteStopRow.route_id, RouteStopRow.position)
        )).all()
        by_route: dict[str, list[Stop]] = {r.id: [] for r in rows}
        for stop in stops:
            by_route[stop.route_id].append(Stop(stop.name, stop.lat, stop.lon))
        return [Route(r.id, r.name, tuple(by_route[r.id])) for r in rows]

    async def list(self) -> Sequence[Route]:
        async with self._sessions() as session:
            rows = (await session.scalars(select(RouteRow).order_by(RouteRow.id))).all()
            return await self._routes(session, rows)

    async def get(self, entity_id: str) -> Route | None:
        async with self._sessions() as session:
            row = await session.get(RouteRow, entity_id)
            routes = await self._routes(session, [row] if row else [])
        return routes[0] if routes else None

    async def _upsert(self, session: AsyncSession, entity: Route) -> None:
        await super()._upsert(session, entity)
        # Replace the ordered stops atomically with the route row.
        await session.execute(delete(RouteStopRow).where(RouteStopRow.route_id == entity.id))
        await session.execute(insert(RouteStopRow).values([
            {"route_id": entity.id, "position": i, "name": s.name, "lat": s.lat, "lon": s.lon}
            for i, s in enumerate(entity.stops)
        ]))


class PostgresCatalog:
    def __init__(self, engine: AsyncEngine) -> None:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.buses = PostgresBusStore(sessions)
        self.routes = PostgresRouteStore(sessions)
        self.students = PostgresStudentStore(sessions)
