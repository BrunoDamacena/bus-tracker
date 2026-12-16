"""Needs PostgreSQL. Set TEST_DATABASE_URL, e.g.
postgresql://bus:bus@localhost:5432/bus_test, with migrations applied
(``DATABASE_URL=$TEST_DATABASE_URL alembic upgrade head``)."""
import os

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.application.trips import TripController
from app.domain.status import StudentStatus, TripStatus
from app.domain.trips import build_trip
from app.infrastructure.persistence.postgres import PostgresTripRepository, create_engine
from tests.support import STUDENT_DEFINITIONS, start_demo

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not set"),
]


@pytest_asyncio.fixture
async def repository():
    assert DATABASE_URL
    repo = PostgresTripRepository(create_engine(DATABASE_URL))
    async with repo.engine.begin() as connection:
        await connection.execute(text("TRUNCATE trips CASCADE"))
    yield repo
    await repo.dispose()


@pytest.mark.asyncio
async def test_round_trip_preserves_state_and_hashes_tokens(repository) -> None:
    trip = build_trip("trip-1", STUDENT_DEFINITIONS, "bus-7", "route-7")
    trip["current_location"] = {"lat": -19.9, "lon": -43.9}
    trip["students"]["student-1"]["status"] = StudentStatus.ON_BUS

    await repository.save(trip, STUDENT_DEFINITIONS)
    stored = await repository.get("trip-1")

    assert stored is not None
    loaded, definitions = stored
    assert loaded == trip
    assert loaded["bus_id"] == "bus-7" and loaded["route_id"] == "route-7"
    assert {d["id"] for d in definitions} == {d["id"] for d in STUDENT_DEFINITIONS}
    async with repository.engine.connect() as connection:
        tokens = (await connection.execute(text("SELECT parent_token_hash FROM trip_students"))).scalars()
        assert all(len(value) == 64 and "token" not in value for value in tokens)


@pytest.mark.asyncio
async def test_save_is_an_upsert(repository) -> None:
    trip = build_trip("trip-1", STUDENT_DEFINITIONS, "bus-1", "route-1")
    await repository.save(trip, STUDENT_DEFINITIONS)
    trip["status"] = TripStatus.FAILED
    trip["failure_reason"] = "TELEMETRY_TIMEOUT"
    await repository.save(trip, STUDENT_DEFINITIONS)

    stored = await repository.get("trip-1")
    assert stored is not None
    assert stored[0]["failure_reason"] == "TELEMETRY_TIMEOUT"
    assert len(stored[0]["students"]) == len(STUDENT_DEFINITIONS)


@pytest.mark.asyncio
async def test_missing_trip_is_none(repository) -> None:
    assert await repository.get("nope") is None


@pytest.mark.asyncio
async def test_restart_reconciliation_fails_only_in_progress_trips(repository) -> None:
    running = build_trip("running", STUDENT_DEFINITIONS, "bus-1", "route-1")
    done = build_trip("done", STUDENT_DEFINITIONS, "bus-1", "route-1")
    done["status"] = TripStatus.COMPLETED
    await repository.save(running, STUDENT_DEFINITIONS)
    await repository.save(done, STUDENT_DEFINITIONS)

    assert await repository.fail_interrupted() == 1

    interrupted = (await repository.get("running"))[0]  # type: ignore[index]
    assert interrupted["status"] is TripStatus.FAILED
    assert interrupted["failure_reason"] == "INTERRUPTED"
    assert (await repository.get("done"))[0]["status"] is TripStatus.COMPLETED  # type: ignore[index]


class _Mqtt:
    is_connected = True

    def dispatch_trip(self, bus_id: str, trip_id: str, stops) -> None:
        pass


class _Sockets:
    async def broadcast(self, key, event) -> None:
        pass


@pytest.mark.asyncio
async def test_history_survives_a_new_controller(repository) -> None:
    """A fresh process (new controller) serves a trip persisted by the old one."""
    first = TripController(_Mqtt(), _Sockets(), repository=repository)
    trip = await start_demo(first)
    await first.stop()

    second = TripController(_Mqtt(), _Sockets(), repository=repository)
    await second.recover()
    await second.load_trip(trip["id"])

    restored = second.snapshot(trip["id"])
    assert restored["status"] is TripStatus.FAILED
    assert restored["failure_reason"] == "INTERRUPTED"
    assert second.parent_is_authorized(trip["id"], "student-1", "ana-parent-token")
    assert not second.parent_is_authorized(trip["id"], "student-1", "wrong")
