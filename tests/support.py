"""Shared test data: the demo catalog expressed as trip plans and sampled routes."""
from app.application.trips import TripController
from app.domain.buses import STEPS_PER_SEGMENT
from app.domain.models import StudentDefinition, TripState
from app.domain.tokens import hash_token
from app.domain.trips import TripPlan, plan_trip
from app.seed import ROUTE_1, STUDENTS
from app.simulation.route import interpolate_route

PLAN_1 = plan_trip("bus-1", ROUTE_1, [s for s in STUDENTS if s.route_id == ROUTE_1.id])
STUDENT_DEFINITIONS = PLAN_1.definitions
# Every GPS fix of the demo route, as a device would sample it.
ROUTE = interpolate_route(list(PLAN_1.stops), STEPS_PER_SEGMENT)


def build_student_definition(
    student_id: str, name: str, parent_token: str, pickup_stop: int
) -> StudentDefinition:
    return StudentDefinition(
        id=student_id, name=name, parent_token_hash=hash_token(parent_token),
        pickup_route_index=pickup_stop * STEPS_PER_SEGMENT,
        dropoff_route_index=(len(ROUTE_1.stops) - 1) * STEPS_PER_SEGMENT,
    )


async def start_demo(
    controller: TripController,
    definitions: tuple[StudentDefinition, ...] = STUDENT_DEFINITIONS,
    bus_id: str = "bus-1",
    route_length: int | None = None,
) -> TripState:
    """Start a trip on ``bus-N`` driving ``route-N`` (route length overridable for short routes)."""
    plan = TripPlan(
        bus_id=bus_id,
        route_id=f"route-{bus_id.removeprefix('bus-')}",
        stops=PLAN_1.stops,
        definitions=definitions,
        route_length=route_length or PLAN_1.route_length,
    )
    return await controller.start(plan)
