import asyncio
import json

import pytest
from app.entities.models import StudentDefinition
from app.entities.events import StudentEvent
from app.entities.status import StudentStatus, TripStatus
from app.mocks.students import STUDENT_DEFINITIONS
from app.services.trips import TripController, TripInProgress, TripNotFound
from app.mocks.route import Location, STEPS_PER_SEGMENT


class FakeMQTT:
    def __init__(self) -> None:
        self.connected = asyncio.Event()
        self.connected.set()
        self.published: list[dict[str, float]] = []

    def publish(self, topic: str, payload: str) -> None:
        assert topic == "bus/1/location"
        self.published.append(json.loads(payload))

    @property
    def is_connected(self) -> bool:
        return self.connected.is_set()


class RecordingWebSockets:
    def __init__(self) -> None:
        self.locations: dict[tuple[str, str], list[Location]] = {}
        self.events: dict[tuple[str, str], list[StudentEvent]] = {}

    async def broadcast(self, connection_key: tuple[str, str], event: StudentEvent) -> None:
        self.events.setdefault(connection_key, []).append(event)
        if event["type"] == "location":
            self.locations.setdefault(connection_key, []).append(event["location"])


def make_controller(interval_seconds: float = 60) -> TripController:
    return TripController(
        FakeMQTT(), RecordingWebSockets(), interval_seconds=interval_seconds
    )


async def cancel_publisher(controller: TripController) -> None:
    task = controller.simulation_task
    if task is not None:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        controller.simulation_task = None


@pytest.mark.asyncio
async def test_start_creates_a_trip_with_ten_waiting_students() -> None:
    controller = make_controller()
    state = await controller.start()

    assert state["id"]
    assert state["status"] is TripStatus.IN_PROGRESS
    assert len(state["students"]) == 10
    assert {student["status"] for student in state["students"].values()} == {"WAITING"}
    assert all(s["status"] is StudentStatus.WAITING for s in state["students"].values())
    assert (
        state["students"]["student-1"]["pickup_route_index"]
        == state["students"]["student-2"]["pickup_route_index"]
    )
    await controller.stop()


@pytest.mark.asyncio
async def test_prevent_overlapping_trips() -> None:
    controller = make_controller()
    await controller.start()

    with pytest.raises(TripInProgress):
        await controller.start()
    await controller.stop()


@pytest.mark.asyncio
async def test_completed_trip_remains_queryable_and_next_trip_gets_new_id() -> None:
    controller = make_controller()
    first = await controller.start()
    await cancel_publisher(controller)

    for location in controller.route:
        await controller._process_location(location)

    completed = controller.snapshot(first["id"])
    assert completed["status"] == "COMPLETED"
    assert completed["current_location"] == controller.route[-1]

    second = await controller.start()
    assert second["id"] != first["id"]
    assert controller.snapshot(first["id"])["status"] == "COMPLETED"
    await controller.stop()


@pytest.mark.asyncio
async def test_pickups_control_trip_scoped_parent_location_windows() -> None:
    controller = make_controller()
    state = await controller.start()
    await cancel_publisher(controller)

    for location in controller.route:
        await controller._process_location(location)

    trip_id = state["id"]
    recorder = controller.websockets
    ana_key = (trip_id, "student-1")
    bruno_key = (trip_id, "student-2")
    diego_key = (trip_id, "student-4")
    assert len(recorder.locations[ana_key]) == 1201  # type: ignore[attr-defined]
    assert len(recorder.locations[diego_key]) == 901  # type: ignore[attr-defined]
    assert recorder.locations[diego_key][0] == controller.route[STEPS_PER_SEGMENT]  # type: ignore[attr-defined]
    assert recorder.locations[ana_key] == recorder.locations[bruno_key]  # type: ignore[attr-defined]
    for key in (ana_key, bruno_key, diego_key):
        events = recorder.events[key]
        assert events[0] == {
            "type": "student_status", "student_id": key[1], "status": StudentStatus.ON_BUS
        }
        assert events[-1] == {
            "type": "student_status", "student_id": key[1],
            "status": StudentStatus.DROPPED_OFF,
        }
        assert all(event["type"] == "location" for event in events[1:-1])
    count = len(recorder.events[ana_key])
    await controller._process_location(controller.route[-1])
    assert len(recorder.events[ana_key]) == count


@pytest.mark.asyncio
async def test_start_accepts_a_custom_student_roster() -> None:
    controller = make_controller()
    custom_student = StudentDefinition(
        id="custom-student",
        name="Marina",
        parent_token="marina-token",
        pickup_route_index=2 * STEPS_PER_SEGMENT,
        dropoff_route_index=4 * STEPS_PER_SEGMENT,
    )

    state = await controller.start((custom_student,))

    assert list(state["students"]) == ["custom-student"]
    assert controller.parent_is_authorized(
        state["id"], "custom-student", "marina-token"
    )
    await controller.stop()


@pytest.mark.asyncio
async def test_parent_authorization_is_trip_specific() -> None:
    controller = make_controller()
    first = await controller.start()
    await cancel_publisher(controller)
    controller.active_trip_id = None
    second = await controller.start(STUDENT_DEFINITIONS)

    assert controller.parent_is_authorized(
        first["id"], "student-1", "ana-parent-token"
    )
    assert not controller.parent_is_authorized(
        first["id"], "student-2", "ana-parent-token"
    )
    assert controller.parent_is_authorized(
        second["id"], "student-1", "ana-parent-token"
    )
    await controller.stop()


def test_unknown_trip_returns_not_found() -> None:
    controller = make_controller()
    with pytest.raises(TripNotFound):
        controller.snapshot("missing")
