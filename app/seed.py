"""Demo catalog: two buses, two Belo Horizonte routes, fourteen students, eight guardians.

``python -m app.seed`` loads it into PostgreSQL (idempotent, safe to run on every
deploy). Without a database the API loads it into its in-memory catalog at startup.
Every guardian signs in with ``<id>@example.com``-style emails (see demo_guardians) and the shared
demo password below: demo data only, never load it into a real deployment.
"""
import asyncio
import functools

from app.application.ports import CatalogRepository
from app.config import Settings
from app.domain.catalog import Bus, Guardian, Route, Stop, Student
from app.domain.passwords import hash_password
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
    return Student(f"student-{number}", name, route.id, pickup_stop)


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


DEMO_PASSWORD = "demo-password"


def _guardian(number: int, name: str, email: str, password_hash: str, *student_numbers: int) -> Guardian:
    return Guardian(
        f"guardian-{number}", name, email, password_hash,
        tuple(f"student-{n}" for n in student_numbers),
    )


@functools.cache
def demo_guardians() -> tuple[Guardian, ...]:
    """Built on first use: scrypt is slow on purpose, so importing this module stays cheap.

    One hash is shared by every demo guardian (they all use the same demo password).
    """
    h = hash_password(DEMO_PASSWORD)
    return (
        _guardian(1, "Maria Silva", "maria@example.com", h, 1, 2),  # siblings Ana and Bruno
        _guardian(2, "Carlos Lima", "carlos@example.com", h, 3, 4),
        _guardian(3, "Paula Souza", "paula@example.com", h, 4, 5),  # Diego has two guardians
        _guardian(4, "Roberto Alves", "roberto@example.com", h, 6, 7),
        _guardian(5, "Julia Rocha", "julia@example.com", h, 8, 9, 10),
        _guardian(6, "Fernanda Dias", "fernanda@example.com", h, 11, 12),
        _guardian(7, "Tiago Nunes", "tiago@example.com", h, 13),
        _guardian(8, "Luisa Prado", "luisa@example.com", h, 14),
    )


async def seed_demo_data(catalog: CatalogRepository) -> None:
    # Parents before children: routes, then the buses and students that reference them.
    for route in (ROUTE_1, ROUTE_2):
        await catalog.routes.save(route)
    for bus in BUSES:
        await catalog.buses.save(bus)
    for student in STUDENTS:
        await catalog.students.save(student)
    for guardian in demo_guardians():
        await catalog.guardians.save(guardian)


async def main() -> None:
    url = Settings.from_env().database_url
    if not url:
        raise SystemExit("DATABASE_URL is not set; nothing to seed.")
    engine = create_engine(url)
    try:
        await seed_demo_data(PostgresCatalog(engine))
    finally:
        await engine.dispose()
    print(f"Seeded {len(BUSES)} buses, 2 routes, {len(STUDENTS)} students "
          f"and {len(demo_guardians())} guardians.")


if __name__ == "__main__":
    asyncio.run(main())
