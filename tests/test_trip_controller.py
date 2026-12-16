import asyncio

import pytest

from app.application.trips import TripController
from app.domain.buses import STEPS_PER_SEGMENT
from app.domain.errors import TripInProgress, TripNotFound
from app.domain.events import StudentEvent
from app.domain.geo import first_fix_within, within_fence
from app.domain.models import Location, StudentDefinition
from app.domain.status import StudentStatus, TripStatus
from app.domain.tokens import hash_token
from tests.support import ARRIVAL, PLAN_1, ROUTE, STUDENT_DEFINITIONS, start_demo


class FakeMQTT:
    def __init__(self) -> None:
        self.connected = asyncio.Event()
        self.connected.set()
        self.dispatched: list[tuple[str, str]] = []

    def dispatch_trip(self, bus_id: str, trip_id: str, stops) -> None:
        self.dispatched.append((bus_id, trip_id))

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


def make_controller() -> TripController:
    return TripController(FakeMQTT(), RecordingWebSockets())


@pytest.mark.asyncio
async def test_start_creates_a_trip_with_ten_waiting_students() -> None:
    controller = make_controller()
    state = await start_demo(controller)

    assert state["id"]
    assert state["status"] is TripStatus.IN_PROGRESS
    assert len(state["students"]) == 10
    assert {student["status"] for student in state["students"].values()} == {"WAITING"}
    assert all(s["status"] is StudentStatus.WAITING for s in state["students"].values())
    assert (
        state["students"]["student-1"]["pickup_stop"]
        == state["students"]["student-2"]["pickup_stop"]
    )
    await controller.stop()


@pytest.mark.asyncio
async def test_prevent_overlapping_trips() -> None:
    controller = make_controller()
    await start_demo(controller)

    with pytest.raises(TripInProgress):
        await start_demo(controller)
    await controller.stop()


@pytest.mark.asyncio
async def test_completed_trip_remains_queryable_and_next_trip_gets_new_id() -> None:
    controller = make_controller()
    first = await start_demo(controller)

    for sequence, location in enumerate(ROUTE):
        await controller._process_location({"bus_id": "bus-1", "trip_id": first["id"], "sequence": sequence, **location})

    completed = controller.snapshot(first["id"])
    assert completed["status"] == "COMPLETED"
    assert completed["current_location"] == ROUTE[ARRIVAL]  # the first fix inside the school fence

    second = await start_demo(controller)
    assert second["id"] != first["id"]
    assert controller.snapshot(first["id"])["status"] == "COMPLETED"
    await controller.stop()


@pytest.mark.asyncio
async def test_pickups_control_trip_scoped_parent_location_windows() -> None:
    controller = make_controller()
    state = await start_demo(controller)

    for sequence, location in enumerate(ROUTE):
        await controller._process_location({"bus_id": "bus-1", "trip_id": state["id"], "sequence": sequence, **location})

    trip_id = state["id"]
    recorder = controller.websockets
    ana_key = (trip_id, "student-1")
    bruno_key = (trip_id, "student-2")
    diego_key = (trip_id, "student-4")
    diego_boarding = first_fix_within(ROUTE, PLAN_1.stops[1])
    assert diego_boarding is not None and 0 < diego_boarding < STEPS_PER_SEGMENT
    assert len(recorder.locations[ana_key]) == ARRIVAL + 1  # type: ignore[attr-defined]
    assert len(recorder.locations[diego_key]) == ARRIVAL - diego_boarding + 1  # type: ignore[attr-defined]
    assert recorder.locations[diego_key][0] == ROUTE[diego_boarding]  # type: ignore[attr-defined]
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
    await controller._process_location({"bus_id": "bus-1", "trip_id": state["id"], "sequence": len(ROUTE) - 1, **ROUTE[-1]})  # after completion
    assert len(recorder.events[ana_key]) == count


@pytest.mark.asyncio
async def test_start_accepts_a_custom_student_roster() -> None:
    controller = make_controller()
    custom_student = StudentDefinition(
        id="custom-student",
        name="Marina",
        parent_token_hash=hash_token("marina-token"),
        pickup_stop=2,
        dropoff_stop=4,
    )

    state = await start_demo(controller, (custom_student,))

    assert list(state["students"]) == ["custom-student"]
    assert controller.parent_is_authorized(
        state["id"], "custom-student", "marina-token"
    )
    await controller.stop()


@pytest.mark.asyncio
async def test_parent_authorization_is_trip_specific() -> None:
    controller = make_controller()
    first = await start_demo(controller)
    controller.active.clear()
    second = await start_demo(controller, STUDENT_DEFINITIONS)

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


def stop_reached(index: int) -> int | None:
    """The demo stop whose geofence contains fix ``index`` of the sampled route."""
    return next(
        (j for j, stop in enumerate(PLAN_1.stops) if within_fence(ROUTE[index], stop)), None
    )


def first_board(sequences: list[int], pickup_stop: int) -> int:
    """Position in ``sequences`` of the first fix that reaches the student's pickup stop or later."""
    return next(
        i for i, index in enumerate(sequences)
        if (reached := stop_reached(index)) is not None and reached >= pickup_stop
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("sequences", [[0, 299, 301, 1200], [601, 1200], [1200]])
async def test_gaps_cross_shared_pickups_without_replaying_gps(sequences, caplog) -> None:
    controller = make_controller()
    first = await start_demo(controller)
    try:
        for sequence in sequences:
            await controller._process_location({
                "bus_id": "bus-1", "trip_id": first["id"], "sequence": sequence, **ROUTE[sequence],
            })
        completed = controller.snapshot(first["id"])
        assert completed["status"] == TripStatus.COMPLETED
        assert completed["current_location"] == ROUTE[-1]
        assert "skipped telemetry sequences" in caplog.text
        for student in completed["students"].values():
            events = controller.websockets.events[(first["id"], student["id"])]
            assert events[0]["status"] == StudentStatus.ON_BUS
            assert events[-1]["status"] == StudentStatus.DROPPED_OFF
            assert [event["location"] for event in events[1:-1]] == [
                ROUTE[index] for index in sequences[first_board(sequences, student["pickup_stop"]):]
            ]
        second = await start_demo(controller)
        assert second["id"] != first["id"]
    finally:
        await controller.stop()


@pytest.mark.asyncio
async def test_sequence_orders_fixes_and_geofences_decide_progress() -> None:
    controller = make_controller()
    trip = await start_demo(controller)
    try:
        # Two accepted fixes may carry identical GPS: the sequence only orders them.
        location = ROUTE[300]  # exactly on stop 1
        for sequence in (300, 301):
            await controller._process_location({
                "bus_id": "bus-1", "trip_id": trip["id"], "sequence": sequence, **location,
            })
        key = (trip["id"], "student-4")
        assert controller.websockets.locations[key] == [location, location]
        before = controller.snapshot(trip["id"])
        event_count = len(controller.websockets.events[key])
        progress = controller.active_trip(trip["id"]).last_progress  # type: ignore[union-attr]
        # Stale, repeated or malformed sequences are ignored whatever coordinates they carry.
        for sequence in (301, 300, 0, -1, True, 302.0):
            await controller._process_location({
                "bus_id": "bus-1", "trip_id": trip["id"], "sequence": sequence, **ROUTE[-1],
            })
        assert controller.snapshot(trip["id"]) == before
        assert controller.active_trip(trip["id"]).last_progress == progress  # type: ignore[union-attr]
        assert len(controller.websockets.events[key]) == event_count
    finally:
        await controller.stop()


@pytest.mark.asyncio
async def test_a_device_need_not_know_the_route_length() -> None:
    controller = make_controller()
    trip = await start_demo(controller)
    try:
        # Sequences far beyond any sampled route are fine: only the geofences count.
        for sequence, fix in ((10_000, ROUTE[0]), (20_000, ROUTE[-1])):
            await controller._process_location({
                "bus_id": "bus-1", "trip_id": trip["id"], "sequence": sequence, **fix,
            })
        assert controller.snapshot(trip["id"])["status"] == TripStatus.COMPLETED
    finally:
        await controller.stop()


@pytest.mark.asyncio
async def test_fixes_outside_every_geofence_only_deliver_locations() -> None:
    controller = make_controller()
    trip = await start_demo(controller)
    try:
        await controller._process_location({"bus_id": "bus-1", "trip_id": trip["id"], "sequence": 0, **ROUTE[0]})
        between = ROUTE[150]  # halfway between stops 0 and 1: far outside both fences
        await controller._process_location({"bus_id": "bus-1", "trip_id": trip["id"], "sequence": 150, **between})

        state = controller.snapshot(trip["id"])
        assert state["students"]["student-1"]["status"] == StudentStatus.ON_BUS
        assert state["students"]["student-4"]["status"] == StudentStatus.WAITING
        assert controller.websockets.locations[(trip["id"], "student-1")][-1] == between
        assert controller.websockets.locations.get((trip["id"], "student-4"), []) == []
    finally:
        await controller.stop()


@pytest.mark.asyncio
async def test_jitter_around_a_fence_never_boards_or_drops_twice() -> None:
    controller = make_controller()
    trip = await start_demo(controller)
    try:
        # Enter stop 1's fence, leave it, re-enter it, then go back to stop 0's fence.
        for sequence, fix in enumerate((ROUTE[300], ROUTE[200], ROUTE[300], ROUTE[0], ROUTE[301])):
            await controller._process_location({
                "bus_id": "bus-1", "trip_id": trip["id"], "sequence": sequence, **fix,
            })
        for student_id in ("student-1", "student-4"):
            events = controller.websockets.events[(trip["id"], student_id)]
            assert [e["status"] for e in events if e["type"] == "student_status"] == [StudentStatus.ON_BUS]
    finally:
        await controller.stop()
