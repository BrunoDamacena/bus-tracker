"""Demo catalog: two buses, two Belo Horizonte routes, fourteen students.

``python -m app.seed`` loads it into PostgreSQL (idempotent, safe to run on every
deploy). Without a database the API loads it into its in-memory catalog at startup.
Parent tokens are the deterministic demo credentials ``<first-name>-parent-token``.
"""
import asyncio

from app.application.ports import CatalogRepository
from app.config import Settings
from app.domain.catalog import Bus, Route, Stop, Student
from app.domain.tokens import hash_token
from app.infrastructure.persistence.postgres import create_engine
from app.infrastructure.persistence.postgres_catalog import PostgresCatalog

SCHOOL = Stop("Mock school", -19.9245, -43.9352)

ROUTE_1 = Route("route-1", "Centro-Sul", (
    Stop("Praca do Papa", -19.9568, -43.9155),
    Stop("Savassi", -19.9387, -43.9342),
    Stop("Praca da Liberdade", -19.9321, -43.9378),
    Stop("Lourdes", -19.9290, -43.9450),
    SCHOOL,
))

ROUTE_2 = Route("route-2", "Pampulha", (
    Stop("Pampulha", -19.8517, -43.9677),
    Stop("Cidade Nova", -19.9075, -43.9272),
    Stop("Funcionarios", -19.9330, -43.9380),
    SCHOOL,
))

BUSES = (
    Bus("bus-1", "Bus 1", ROUTE_1.id),
    Bus("bus-2", "Bus 2", ROUTE_2.id),
)


def _student(number: int, name: str, route: Route, pickup_stop: int) -> Student:
    token = f"{name.lower()}-parent-token"
    return Student(f"student-{number}", name, route.id, pickup_stop, hash_token(token))


STUDENTS = (
    _student(1, "Ana", ROUTE_1, 0),
    _student(2, "Bruno", ROUTE_1, 0),
    _student(3, "Carla", ROUTE_1, 0),
    _student(4, "Diego", ROUTE_1, 1),
    _student(5, "Elisa", ROUTE_1, 1),
    _student(6, "Felipe", ROUTE_1, 2),
    _student(7, "Gabriela", ROUTE_1, 2),
    _student(8, "Hugo", ROUTE_1, 2),
    _student(9, "Isabela", ROUTE_1, 3),
    _student(10, "Joao", ROUTE_1, 3),
    _student(11, "Lara", ROUTE_2, 0),
    _student(12, "Miguel", ROUTE_2, 0),
    _student(13, "Nina", ROUTE_2, 1),
    _student(14, "Otavio", ROUTE_2, 2),
)


async def seed_demo_data(catalog: CatalogRepository) -> None:
    # Parents before children: routes, then the buses and students that reference them.
    for route in (ROUTE_1, ROUTE_2):
        await catalog.routes.save(route)
    for bus in BUSES:
        await catalog.buses.save(bus)
    for student in STUDENTS:
        await catalog.students.save(student)


async def main() -> None:
    url = Settings.from_env().database_url
    if not url:
        raise SystemExit("DATABASE_URL is not set; nothing to seed.")
    engine = create_engine(url)
    try:
        await seed_demo_data(PostgresCatalog(engine))
    finally:
        await engine.dispose()
    print(f"Seeded {len(BUSES)} buses, 2 routes and {len(STUDENTS)} students.")


if __name__ == "__main__":
    asyncio.run(main())
