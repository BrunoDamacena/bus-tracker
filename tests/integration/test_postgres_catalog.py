"""PostgreSQL catalog stores. Needs TEST_DATABASE_URL (migrations applied)."""
import os

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.application.catalog import CatalogService
from app.domain.catalog import Bus, Guardian, Route, Stop, Student
from app.infrastructure.persistence.postgres import create_engine
from app.infrastructure.persistence.postgres_catalog import PostgresCatalog
from app.seed import BUSES, ROUTE_1, STUDENTS, seed_demo_data

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not set"),
]


@pytest_asyncio.fixture
async def catalog():
    assert DATABASE_URL
    engine = create_engine(DATABASE_URL)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE guardians, students, buses, route_stops, routes CASCADE"))
    yield PostgresCatalog(engine)
    await engine.dispose()


@pytest.mark.asyncio
async def test_route_round_trip_preserves_stop_order(catalog) -> None:
    await catalog.routes.save(ROUTE_1)

    assert await catalog.routes.get("route-1") == ROUTE_1
    assert await catalog.routes.list() == [ROUTE_1]


@pytest.mark.asyncio
async def test_saving_a_route_again_replaces_its_stops(catalog) -> None:
    await catalog.routes.save(ROUTE_1)
    shorter = Route("route-1", "Renamed", ROUTE_1.stops[:2])
    await catalog.routes.save(shorter)

    assert await catalog.routes.get("route-1") == shorter


@pytest.mark.asyncio
async def test_seed_is_idempotent_and_complete(catalog) -> None:
    await seed_demo_data(catalog)
    await seed_demo_data(catalog)

    assert len(await catalog.students.list()) == len(STUDENTS)
    assert len(await catalog.buses.list()) == len(BUSES)
    on_route = await catalog.students.on_route("route-2")
    assert {s.id for s in on_route} == {"student-11", "student-12", "student-13", "student-14"}


@pytest.mark.asyncio
async def test_database_enforces_references_as_a_backstop(catalog) -> None:
    with pytest.raises(IntegrityError):
        await catalog.students.save(Student("s", "S", "missing-route", 0))
    await catalog.routes.save(ROUTE_1)
    await catalog.students.save(Student("s", "S", "route-1", 0))
    with pytest.raises(IntegrityError):
        await catalog.routes.delete("route-1")  # RESTRICT: students still reference it


@pytest.mark.asyncio
async def test_service_rules_hold_against_postgres(catalog) -> None:
    service = CatalogService(catalog)
    await service.create_route(Route("r", "R", (Stop("A", 1, 1), Stop("S", 2, 2))))
    await service.create_bus(Bus("b", "B", "r"))
    await service.create_student(Student("s", "S", "r", 0))

    plan = await service.plan_trip("b", None)

    assert plan.route_id == "r" and len(plan.stops) == 2
    assert [d["id"] for d in plan.definitions] == ["s"]
    await service.delete_student("s")
    assert await catalog.students.get("s") is None


@pytest.mark.asyncio
async def test_guardian_links_round_trip_and_are_replaced_together(catalog) -> None:
    await seed_demo_data(catalog)
    guardian = Guardian("g", "G", "g@example.com", "hash", ("student-1", "student-4"))
    await catalog.guardians.save(guardian)

    assert await catalog.guardians.get("g") == guardian
    assert await catalog.guardians.by_email("g@example.com") == guardian
    assert [g.id for g in await catalog.guardians.with_student("student-4")] == [
        "g", "guardian-2", "guardian-3",
    ]

    await catalog.guardians.save(Guardian("g", "G", "g@example.com", "hash", ("student-2",)))
    assert (await catalog.guardians.get("g")).student_ids == ("student-2",)  # type: ignore[union-attr]
    assert await catalog.guardians.by_email("nobody@example.com") is None


@pytest.mark.asyncio
async def test_guardian_email_is_unique_and_links_must_reference_students(catalog) -> None:
    await seed_demo_data(catalog)
    with pytest.raises(IntegrityError):
        await catalog.guardians.save(Guardian("dup", "D", "maria@example.com", "h", ()))
    with pytest.raises(IntegrityError):
        await catalog.guardians.save(Guardian("g", "G", "g@example.com", "h", ("nope",)))
    assert await catalog.guardians.get("g") is None  # the failed save rolled back entirely


@pytest.mark.asyncio
async def test_deleting_a_student_or_guardian_cascades_to_the_links(catalog) -> None:
    await seed_demo_data(catalog)
    service = CatalogService(catalog)

    await service.delete_student("student-4")
    assert "student-4" not in (await catalog.guardians.get("guardian-2")).student_ids  # type: ignore[union-attr]

    await catalog.guardians.delete("guardian-1")
    async with catalog.guardians._sessions() as session:  # noqa: SLF001
        count = await session.scalar(text("SELECT count(*) FROM guardian_students WHERE guardian_id = 'guardian-1'"))
    assert count == 0

