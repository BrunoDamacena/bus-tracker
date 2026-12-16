"""PostgreSQL catalog stores (SQLAlchemy 2 async)."""
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.domain.catalog import Bus, Route, Stop, Student
from app.infrastructure.persistence.tables import BusRow, RouteRow, RouteStopRow, StudentRow


class PostgresBusStore:
    def __init__(self, sessions: async_sessionmaker) -> None:  # type: ignore[type-arg]
        self._sessions = sessions

    async def list(self) -> list[Bus]:
        async with self._sessions() as session:
            rows = (await session.scalars(select(BusRow).order_by(BusRow.id))).all()
        return [Bus(r.id, r.name, r.route_id) for r in rows]

    async def get(self, entity_id: str) -> Bus | None:
        async with self._sessions() as session:
            row = await session.get(BusRow, entity_id)
        return Bus(row.id, row.name, row.route_id) if row else None

    async def save(self, entity: Bus) -> None:
        stmt = insert(BusRow).values(id=entity.id, name=entity.name, route_id=entity.route_id)
        async with self._sessions.begin() as session:
            await session.execute(stmt.on_conflict_do_update(
                index_elements=[BusRow.id],
                set_={"name": stmt.excluded.name, "route_id": stmt.excluded.route_id},
            ))

    async def delete(self, entity_id: str) -> bool:
        async with self._sessions.begin() as session:
            result = await session.execute(delete(BusRow).where(BusRow.id == entity_id))
        return bool(result.rowcount)


class PostgresRouteStore:
    def __init__(self, sessions: async_sessionmaker) -> None:  # type: ignore[type-arg]
        self._sessions = sessions

    async def _load(self, session, rows: list[RouteRow]) -> list[Route]:  # type: ignore[no-untyped-def]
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

    async def list(self) -> list[Route]:
        async with self._sessions() as session:
            rows = list((await session.scalars(select(RouteRow).order_by(RouteRow.id))).all())
            return await self._load(session, rows)

    async def get(self, entity_id: str) -> Route | None:
        async with self._sessions() as session:
            row = await session.get(RouteRow, entity_id)
            routes = await self._load(session, [row] if row else [])
        return routes[0] if routes else None

    async def save(self, entity: Route) -> None:
        stmt = insert(RouteRow).values(id=entity.id, name=entity.name)
        async with self._sessions.begin() as session:
            await session.execute(stmt.on_conflict_do_update(
                index_elements=[RouteRow.id], set_={"name": stmt.excluded.name}
            ))
            # Replace the ordered stops atomically with the route row.
            await session.execute(delete(RouteStopRow).where(RouteStopRow.route_id == entity.id))
            await session.execute(insert(RouteStopRow).values([
                {"route_id": entity.id, "position": i, "name": s.name, "lat": s.lat, "lon": s.lon}
                for i, s in enumerate(entity.stops)
            ]))

    async def delete(self, entity_id: str) -> bool:
        async with self._sessions.begin() as session:
            result = await session.execute(delete(RouteRow).where(RouteRow.id == entity_id))
        return bool(result.rowcount)


StudentList = list[Student]  # `list` is shadowed by the store method inside the class


class PostgresStudentStore:
    def __init__(self, sessions: async_sessionmaker) -> None:  # type: ignore[type-arg]
        self._sessions = sessions

    @staticmethod
    def _entity(row: StudentRow) -> Student:
        return Student(row.id, row.name, row.route_id, row.pickup_stop, row.parent_token_hash)

    async def list(self) -> list[Student]:
        async with self._sessions() as session:
            rows = (await session.scalars(select(StudentRow).order_by(StudentRow.id))).all()
        return [self._entity(r) for r in rows]

    async def on_route(self, route_id: str) -> StudentList:
        async with self._sessions() as session:
            rows = (await session.scalars(
                select(StudentRow).where(StudentRow.route_id == route_id).order_by(StudentRow.id)
            )).all()
        return [self._entity(r) for r in rows]

    async def get(self, entity_id: str) -> Student | None:
        async with self._sessions() as session:
            row = await session.get(StudentRow, entity_id)
        return self._entity(row) if row else None

    async def save(self, entity: Student) -> None:
        stmt = insert(StudentRow).values(
            id=entity.id, name=entity.name, route_id=entity.route_id,
            pickup_stop=entity.pickup_stop, parent_token_hash=entity.parent_token_hash,
        )
        async with self._sessions.begin() as session:
            await session.execute(stmt.on_conflict_do_update(
                index_elements=[StudentRow.id],
                set_={c: getattr(stmt.excluded, c)
                      for c in ("name", "route_id", "pickup_stop", "parent_token_hash")},
            ))

    async def delete(self, entity_id: str) -> bool:
        async with self._sessions.begin() as session:
            result = await session.execute(delete(StudentRow).where(StudentRow.id == entity_id))
        return bool(result.rowcount)


class PostgresCatalog:
    def __init__(self, engine: AsyncEngine) -> None:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.buses = PostgresBusStore(sessions)
        self.routes = PostgresRouteStore(sessions)
        self.students = PostgresStudentStore(sessions)
