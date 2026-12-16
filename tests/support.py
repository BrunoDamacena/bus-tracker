"""Shared test data: the demo catalog expressed as trip plans and sampled routes."""
from app.api.auth import TokenService
from app.application.trips import TripController
from app.domain.buses import STEPS_PER_SEGMENT
from app.domain.geo import first_fix_within
from app.domain.models import Location, StudentDefinition, TripState
from app.domain.trips import TripPlan, plan_trip
from app.seed import ROUTE_1, STUDENTS
from app.simulation.route import interpolate_route

PLAN_1 = plan_trip("bus-1", ROUTE_1, [s for s in STUDENTS if s.route_id == ROUTE_1.id])
STUDENT_DEFINITIONS = PLAN_1.definitions
TEST_SECRET = "test-secret-test-secret-test-secret!"
TOKENS = TokenService(TEST_SECRET, 3600)


def bearer(guardian_id: str, tokens: TokenService = TOKENS) -> dict[str, str]:
    """Authorization header for a guardian, signed with the test secret."""
    return {"Authorization": f"Bearer {tokens.issue(guardian_id)}"}


DEMO_PASSWORD = "demo-password"


def login(client, email: str = "maria@example.com", password: str = DEMO_PASSWORD) -> dict[str, str]:
    """Sign a seeded guardian in through the API; returns the Authorization header."""
    response = client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


# Every GPS fix of the demo route, as a device would sample it.
ROUTE = interpolate_route(list(PLAN_1.stops), STEPS_PER_SEGMENT)

# The first fix inside the school's geofence completes the trip; later fixes are ignored.
ARRIVAL = first_fix_within(ROUTE, PLAN_1.stops[-1])
assert ARRIVAL is not None


async def start_demo(
    controller: TripController,
    definitions: tuple[StudentDefinition, ...] = STUDENT_DEFINITIONS,
    bus_id: str = "bus-1",
    stops: tuple[Location, ...] = PLAN_1.stops,
) -> TripState:
    """Start a trip on ``bus_id`` over ``stops`` (default: the demo route-1 stops)."""
    plan = TripPlan(
        bus_id=bus_id,
        route_id=f"route-of-{bus_id}",
        stops=stops,
        definitions=definitions,
    )
    return await controller.start(plan)
