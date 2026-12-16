"""PostgreSQL implementation of the trip repository (SQLAlchemy 2 async + asyncpg)."""
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.domain.models import StudentDefinition, TripState
from app.domain.status import FAILURE_INTERRUPTED, StudentStatus, TripStatus
from app.infrastructure.persistence.tables import TripRow, TripStudentRow

Stored = tuple[TripState, tuple[StudentDefinition, ...]]


def normalize_url(url: str) -> str:
    """Accept plain ``postgresql://`` URLs and select the asyncpg driver."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix):]
    return url


def create_engine(url: str) -> AsyncEngine:
    return create_async_engine(normalize_url(url), pool_pre_ping=True)


class PostgresTripRepository:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self._sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def save(self, trip: TripState, definitions: tuple[StudentDefinition, ...]) -> None:
        location = trip["current_location"]
        trip_values = {
            "id": trip["id"],
            "bus_id": trip["bus_id"],
            "route_id": trip["route_id"],
            "status": trip["status"].value,
            "failure_reason": trip["failure_reason"],
            "current_lat": location["lat"] if location else None,
            "current_lon": location["lon"] if location else None,
        }
        student_rows = [
            {
                "trip_id": trip["id"],
                "student_id": definition["id"],
                "name": definition["name"],
                "parent_token_hash": definition["parent_token_hash"],
                "status": trip["students"][definition["id"]]["status"].value,
                "pickup_route_index": definition["pickup_route_index"],
                "dropoff_route_index": definition["dropoff_route_index"],
            }
            for definition in definitions
        ]
        # One transaction per transition keeps the trip and its students consistent.
        async with self._sessions.begin() as session:
            trip_insert = insert(TripRow).values(**trip_values)
            await session.execute(
                trip_insert.on_conflict_do_update(
                    index_elements=[TripRow.id],
                    set_={
                        "status": trip_insert.excluded.status,
                        "failure_reason": trip_insert.excluded.failure_reason,
                        "current_lat": trip_insert.excluded.current_lat,
                        "current_lon": trip_insert.excluded.current_lon,
                        "updated_at": func.now(),
                    },
                )
            )
            if student_rows:
                student_insert = insert(TripStudentRow).values(student_rows)
                await session.execute(
                    student_insert.on_conflict_do_update(
                        index_elements=[TripStudentRow.trip_id, TripStudentRow.student_id],
                        set_={"status": student_insert.excluded.status},
                    )
                )

    async def get(self, trip_id: str) -> Stored | None:
        async with self._sessions() as session:
            row = await session.get(TripRow, trip_id)
            if row is None:
                return None
            students = (
                await session.scalars(
                    select(TripStudentRow)
                    .where(TripStudentRow.trip_id == trip_id)
                    .order_by(TripStudentRow.pickup_route_index, TripStudentRow.student_id)
                )
            ).all()

        trip: TripState = {
            "id": row.id,
            "bus_id": row.bus_id,
            "route_id": row.route_id,
            "status": TripStatus(row.status),
            "failure_reason": row.failure_reason,
            "current_location": (
                {"lat": row.current_lat, "lon": row.current_lon}
                if row.current_lat is not None and row.current_lon is not None
                else None
            ),
            "students": {
                s.student_id: {
                    "id": s.student_id,
                    "name": s.name,
                    "status": StudentStatus(s.status),
                    "pickup_route_index": s.pickup_route_index,
                    "dropoff_route_index": s.dropoff_route_index,
                }
                for s in students
            },
        }
        definitions = tuple(
            StudentDefinition(
                id=s.student_id,
                name=s.name,
                parent_token_hash=s.parent_token_hash,
                pickup_route_index=s.pickup_route_index,
                dropoff_route_index=s.dropoff_route_index,
            )
            for s in students
        )
        return trip, definitions

    async def fail_interrupted(self) -> int:
        async with self._sessions.begin() as session:
            result = await session.execute(
                update(TripRow)
                .where(TripRow.status == TripStatus.IN_PROGRESS.value)
                .values(
                    status=TripStatus.FAILED.value,
                    failure_reason=FAILURE_INTERRUPTED,
                    updated_at=func.now(),
                )
            )
            return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def dispose(self) -> None:
        await self.engine.dispose()
