"""Demo catalog: four buses on real streets in Belo Horizonte, Sao Paulo and Rio de Janeiro.

``python -m app.seed`` loads it into PostgreSQL (idempotent, safe to run on every
deploy). Without a database the API loads it into its in-memory catalog at startup.
Every route has a matching GPX track (``app/simulation/gpx``, see scripts/generate_tracks.py).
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

SCHOOL = Stop("Mock school", -19.924506, -43.935195)

ROUTE_1 = Route("route-1", "Centro-Sul", (
    Stop("Praca do Papa", -19.956800, -43.915520),
    Stop("Praca da Bandeira", -19.949737, -43.924435),
    Stop("Anchieta", -19.947163, -43.931170),
    Stop("Sion", -19.944005, -43.935289),
    Stop("Savassi", -19.938673, -43.934313),
    Stop("Funcionarios", -19.933471, -43.930115),
    Stop("Praca da Liberdade", -19.932172, -43.937486),
    Stop("Lourdes", -19.929277, -43.945085),
    SCHOOL,
))

ROUTE_2 = Route("route-2", "Pampulha", (
    Stop("Pampulha", -19.851669, -43.967848),
    Stop("Cidade Nova", -19.907547, -43.927208),
    Stop("Floresta", -19.916683, -43.932386),
    SCHOOL,
))

ROUTE_3 = Route("route-3", "Sao Paulo", (
    Stop("Largo da Batata", -23.567198, -46.693499),
    Stop("Oscar Freire", -23.562438, -46.670072),
    Stop("Avenida Paulista (MASP)", -23.561437, -46.655816),
    Stop("Paraiso", -23.575700, -46.640605),
    Stop("Sao Paulo school", -23.589128, -46.633980),
))

ROUTE_4 = Route("route-4", "Rio de Janeiro", (
    Stop("Leblon", -22.984492, -43.223654),
    Stop("Ipanema", -22.984620, -43.198008),
    Stop("Copacabana", -22.969962, -43.186225),
    Stop("Botafogo", -22.951007, -43.184153),
    Stop("Rio school", -22.933595, -43.176604),
))

ROUTES = (ROUTE_1, ROUTE_2, ROUTE_3, ROUTE_4)

BUSES = (
    Bus("bus-1", "Bus 1", ROUTE_1.id),
    Bus("bus-2", "Bus 2", ROUTE_2.id),
    Bus("bus-3", "Bus 3", ROUTE_3.id),
    Bus("bus-4", "Bus 4", ROUTE_4.id),
)


def _student(number: int, name: str, route: Route, pickup_stop: int) -> Student:
    return Student(f"student-{number}", name, route.id, pickup_stop)


STUDENTS = (
    _student(1, "Ana", ROUTE_1, 0),
    _student(2, "Bruno", ROUTE_1, 0),
    _student(3, "Carla", ROUTE_1, 0),
    _student(4, "Diego", ROUTE_1, 1),
    _student(5, "Elisa", ROUTE_1, 2),
    _student(6, "Felipe", ROUTE_1, 3),
    _student(7, "Gabriela", ROUTE_1, 4),
    _student(8, "Hugo", ROUTE_1, 5),
    _student(9, "Isabela", ROUTE_1, 6),
    _student(10, "Joao", ROUTE_1, 7),
    _student(11, "Lara", ROUTE_2, 0),
    _student(12, "Miguel", ROUTE_2, 0),
    _student(13, "Nina", ROUTE_2, 1),
    _student(14, "Otavio", ROUTE_2, 2),
    _student(15, "Pedro", ROUTE_3, 0),
    _student(16, "Rafaela", ROUTE_3, 1),
    _student(17, "Samuel", ROUTE_3, 2),
    _student(18, "Tais", ROUTE_3, 3),
    _student(19, "Ursula", ROUTE_4, 0),
    _student(20, "Vitor", ROUTE_4, 1),
    _student(21, "Yasmin", ROUTE_4, 2),
    _student(22, "Caio", ROUTE_4, 3),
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
        _guardian(9, "Sofia Moreira", "sofia@example.com", h, 15, 16),  # Sao Paulo
        _guardian(10, "Andre Teixeira", "andre@example.com", h, 17, 18),
        _guardian(11, "Beatriz Campos", "beatriz@example.com", h, 19, 20),  # Rio
        _guardian(12, "Marcos Freitas", "marcos@example.com", h, 21, 22),
    )


async def seed_demo_data(catalog: CatalogRepository) -> None:
    # Parents before children: routes, then the buses and students that reference them.
    for route in ROUTES:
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
    print(f"Seeded {len(BUSES)} buses, {len(ROUTES)} routes, {len(STUDENTS)} students "
          f"and {len(demo_guardians())} guardians.")


if __name__ == "__main__":
    asyncio.run(main())
