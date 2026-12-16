"""PostgreSQL catalog stores (SQLAlchemy 2 async)."""
from collections.abc import Sequence
from typing import Any, Generic, TypeVar

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.domain.catalog import Bus, Guardian, Route, Stop, Student
from app.infrastructure.persistence.tables import (
    BusRow,
    GuardianRow,
    GuardianStudentRow,
    RouteRow,
    RouteStopRow,
    StudentRow,
)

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
        return Student(row.id, row.name, row.route_id, row.pickup_stop)

    def _values(self, entity: Student) -> dict[str, Any]:
        return {
            "id": entity.id, "name": entity.name, "route_id": entity.route_id,
            "pickup_stop": entity.pickup_stop,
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


class PostgresGuardianStore(_PostgresStore[Guardian]):
    """A guardian is its row plus its student links, read and replaced together."""

    row = GuardianRow

    def _values(self, entity: Guardian) -> dict[str, Any]:
        return {
            "id": entity.id, "name": entity.name, "email": entity.email,
            "password_hash": entity.password_hash,
        }

    @staticmethod
    async def _guardians(session: AsyncSession, rows: Sequence[GuardianRow]) -> list[Guardian]:
        if not rows:
            return []
        links = (await session.scalars(
            select(GuardianStudentRow)
            .where(GuardianStudentRow.guardian_id.in_([r.id for r in rows]))
            .order_by(GuardianStudentRow.guardian_id, GuardianStudentRow.student_id)
        )).all()
        by_guardian: dict[str, list[str]] = {r.id: [] for r in rows}
        for link in links:
            by_guardian[link.guardian_id].append(link.student_id)
        return [
            Guardian(r.id, r.name, r.email, r.password_hash, tuple(by_guardian[r.id])) for r in rows
        ]

    @classmethod
    async def _one(cls, session: AsyncSession, row: GuardianRow | None) -> Guardian | None:
        return (await cls._guardians(session, [row]))[0] if row else None

    async def list(self) -> Sequence[Guardian]:
        async with self._sessions() as session:
            rows = (await session.scalars(select(GuardianRow).order_by(GuardianRow.id))).all()
            return await self._guardians(session, rows)

    async def get(self, entity_id: str) -> Guardian | None:
        async with self._sessions() as session:
            return await self._one(session, await session.get(GuardianRow, entity_id))

    async def by_email(self, email: str) -> Guardian | None:
        async with self._sessions() as session:
            row = await session.scalar(select(GuardianRow).where(GuardianRow.email == email))
            return await self._one(session, row)

    async def with_student(self, student_id: str) -> Sequence[Guardian]:
        async with self._sessions() as session:
            rows = (await session.scalars(
                select(GuardianRow)
                .join(GuardianStudentRow, GuardianStudentRow.guardian_id == GuardianRow.id)
                .where(GuardianStudentRow.student_id == student_id)
                .order_by(GuardianRow.id)
            )).all()
            return await self._guardians(session, rows)

    async def _upsert(self, session: AsyncSession, entity: Guardian) -> None:
        await super()._upsert(session, entity)
        await session.execute(
            delete(GuardianStudentRow).where(GuardianStudentRow.guardian_id == entity.id)
        )
        if entity.student_ids:
            await session.execute(insert(GuardianStudentRow).values([
                {"guardian_id": entity.id, "student_id": student_id}
                for student_id in entity.student_ids
            ]))


class PostgresCatalog:
    def __init__(self, engine: AsyncEngine) -> None:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.buses = PostgresBusStore(sessions)
        self.routes = PostgresRouteStore(sessions)
        self.students = PostgresStudentStore(sessions)
        self.guardians = PostgresGuardianStore(sessions)
