import pytest

from app.application.catalog import CatalogService
from app.domain.catalog import Bus, Guardian, Route, Stop, Student
from app.domain.errors import CatalogConflict, CatalogInvalid, CatalogNotFound
from app.infrastructure.persistence.memory_catalog import MemoryCatalog

STOPS = (Stop("A", -19.9, -43.9), Stop("B", -19.8, -43.8), Stop("School", -19.7, -43.7))


@pytest.fixture
def catalog() -> CatalogService:
    return CatalogService(MemoryCatalog())


async def with_route(catalog: CatalogService) -> Route:
    return await catalog.create_route(Route("r1", "R1", STOPS))


@pytest.mark.asyncio
async def test_a_route_needs_two_stops_and_a_unique_id(catalog) -> None:
    with pytest.raises(CatalogInvalid):
        await catalog.create_route(Route("r1", "R1", STOPS[:1]))
    await with_route(catalog)
    with pytest.raises(CatalogConflict):
        await with_route(catalog)


@pytest.mark.asyncio
async def test_stops_whose_geofences_would_overlap_are_rejected(catalog) -> None:
    near = Stop("B2", -19.9, -43.9 + 0.0005)  # about 52 m from stop A: fences (50 m) overlap
    with pytest.raises(CatalogInvalid, match="geofences"):
        await catalog.create_route(Route("r1", "R1", (STOPS[0], near, STOPS[2])))
    # Not only neighbours: the last stop looping back next to the first is rejected too.
    back = Stop("School", -19.9, -43.9 + 0.0005)
    with pytest.raises(CatalogInvalid, match="geofences"):
        await catalog.create_route(Route("r1", "R1", (STOPS[0], STOPS[1], back)))
    assert await catalog.list_routes() == []


@pytest.mark.asyncio
async def test_students_need_a_real_route_and_a_pickup_before_the_school(catalog) -> None:
    await with_route(catalog)
    with pytest.raises(CatalogInvalid):
        await catalog.create_student(Student("s1", "S", "missing", 0))
    with pytest.raises(CatalogInvalid):
        await catalog.create_student(Student("s1", "S", "r1", 2))  # 2 is the school
    with pytest.raises(CatalogInvalid):
        await catalog.create_student(Student("s1", "S", "r1", -1))
    await catalog.create_student(Student("s1", "S", "r1", 1))
    with pytest.raises(CatalogConflict):
        await catalog.create_student(Student("s1", "S", "r1", 0))


@pytest.mark.asyncio
async def test_a_route_in_use_cannot_be_deleted(catalog) -> None:
    await with_route(catalog)
    await catalog.create_bus(Bus("b1", "B1", "r1"))
    with pytest.raises(CatalogConflict):
        await catalog.delete_route("r1")  # assigned to a bus
    await catalog.delete_bus("b1")
    await catalog.create_student(Student("s1", "S", "r1", 0))
    with pytest.raises(CatalogConflict):
        await catalog.delete_route("r1")  # has students
    await catalog.delete_student("s1")
    await catalog.delete_route("r1")
    with pytest.raises(CatalogNotFound):
        await catalog.get_route("r1")


@pytest.mark.asyncio
async def test_a_bus_must_reference_an_existing_route(catalog) -> None:
    with pytest.raises(CatalogInvalid):
        await catalog.create_bus(Bus("b1", "B1", "missing"))
    await catalog.create_bus(Bus("b1", "B1", None))


@pytest.mark.asyncio
async def test_plan_uses_the_buses_route_unless_one_is_given(catalog) -> None:
    await with_route(catalog)
    await catalog.create_route(Route("r2", "R2", STOPS[1:]))
    await catalog.create_bus(Bus("b1", "B1", "r1"))
    await catalog.create_student(Student("s1", "S", "r1", 0))
    await catalog.create_student(Student("s2", "T", "r2", 0))

    assert (await catalog.plan_trip("b1", None)).route_id == "r1"
    other = await catalog.plan_trip("b1", "r2")
    assert other.route_id == "r2" and [d["id"] for d in other.definitions] == ["s2"]


@pytest.mark.asyncio
async def test_plan_rejects_unknown_or_unusable_inputs(catalog) -> None:
    await with_route(catalog)
    await catalog.create_bus(Bus("b1", "B1", "r1"))
    await catalog.create_bus(Bus("b2", "B2", None))
    with pytest.raises(CatalogNotFound):
        await catalog.plan_trip("nope", None)
    with pytest.raises(CatalogNotFound):
        await catalog.plan_trip("b1", "nope")
    with pytest.raises(CatalogInvalid):
        await catalog.plan_trip("b2", None)  # no default route
    with pytest.raises(CatalogInvalid):
        await catalog.plan_trip("b1", None)  # route without students


async def with_student(catalog: CatalogService, student_id: str = "s1") -> None:
    await with_route(catalog)
    await catalog.create_student(Student(student_id, "S", "r1", 0))


@pytest.mark.asyncio
async def test_guardians_need_unique_ids_and_emails_and_real_students(catalog) -> None:
    await with_student(catalog)
    await catalog.create_guardian(Guardian("g1", "G", "g@example.com", "h", ("s1",)))

    with pytest.raises(CatalogConflict):
        await catalog.create_guardian(Guardian("g1", "G", "other@example.com", "h", ()))
    with pytest.raises(CatalogConflict):
        await catalog.create_guardian(Guardian("g2", "G", "g@example.com", "h", ()))
    with pytest.raises(CatalogInvalid):
        await catalog.create_guardian(Guardian("g3", "G", "g3@example.com", "h", ("nope",)))
    assert [g.id for g in await catalog.list_guardians()] == ["g1"]


@pytest.mark.asyncio
async def test_linking_is_idempotent_and_unlinking_needs_a_link(catalog) -> None:
    await with_student(catalog)
    await catalog.create_guardian(Guardian("g1", "G", "g@example.com", "h", ()))

    await catalog.link_student("g1", "s1")
    assert (await catalog.link_student("g1", "s1")).student_ids == ("s1",)
    with pytest.raises(CatalogInvalid):
        await catalog.link_student("g1", "nope")
    assert (await catalog.unlink_student("g1", "s1")).student_ids == ()
    with pytest.raises(CatalogNotFound):
        await catalog.unlink_student("g1", "s1")


@pytest.mark.asyncio
async def test_deleting_a_student_unlinks_every_guardian(catalog) -> None:
    await with_student(catalog)
    await catalog.create_guardian(Guardian("g1", "G", "g@example.com", "h", ("s1",)))
    await catalog.create_guardian(Guardian("g2", "H", "h@example.com", "h", ("s1",)))

    await catalog.delete_student("s1")

    assert [g.student_ids for g in await catalog.list_guardians()] == [(), ()]
    assert await catalog.students_of(await catalog.get_guardian("g1")) == []

