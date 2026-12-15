"""Regression coverage for telemetry failures and slow-client isolation."""

import asyncio

import pytest

from app.application.trips import TripController
from app.domain.errors import BrokerUnavailable, TripInProgress
from app.domain.events import StudentEvent, status_event
from app.domain.models import StudentDefinition
from app.domain.status import StudentStatus
from app.domain.tokens import hash_token
from app.infrastructure.websockets import WebSocketManager


class FakeDispatcher:
    is_connected = True

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.dispatched: list[tuple[str, str]] = []

    def dispatch_trip(self, bus_id: str, trip_id: str) -> None:
        if self.fail:
            raise RuntimeError("Injected dispatch failure")
        self.dispatched.append((bus_id, trip_id))


class RecordingSocket:
    def __init__(self, stall: bool = False) -> None:
        self.stall = stall
        self.send_started = asyncio.Event()
        self.location_received = asyncio.Event()
        self.messages: list[StudentEvent] = []

    async def accept(self) -> None:
        pass

    async def close(self, code=1000) -> None:
        pass

    async def send_json(self, event: StudentEvent) -> None:
        # Allow the initial snapshot through; stall only live updates.
        if self.stall and self.messages:
            self.send_started.set()
            await asyncio.Event().wait()
        self.messages.append(event)
        if event["type"] == "location":
            self.location_received.set()


ROSTER = tuple(
    StudentDefinition(
        id=student_id,
        name=student_id,
        parent_token_hash=hash_token(f"{student_id}-token"),
        pickup_route_index=0,
        dropoff_route_index=2,
    )
    for student_id in ("student-1", "student-2")
)


def make_controller(dispatcher: FakeDispatcher | None = None) -> TripController:
    controller = TripController(
        dispatcher if dispatcher is not None else FakeDispatcher(),
        WebSocketManager(),
    )
    controller.route = [
        {"lat": -19.95, "lon": -43.91},
        {"lat": -19.94, "lon": -43.92},
        {"lat": -19.93, "lon": -43.93},
    ]
    return controller


@pytest.mark.asyncio
async def test_missing_intermediate_location_does_not_stall_trip() -> None:
    controller = make_controller()
    first = await controller.start(ROSTER)
    try:
        # Feed received telemetry explicitly, without a concurrent producer.
        await controller.stop()
        await controller._process_location({"bus_id": "bus-1", "trip_id": first["id"], "sequence": 0, **controller.route[0]})
        await controller._process_location({"bus_id": "bus-1", "trip_id": first["id"], "sequence": 2, **controller.route[2]})

        completed = controller.snapshot(first["id"])
        assert completed["status"] == "COMPLETED", (
            "Receiving the final point after a gap must not leave the bus occupied"
        )
        assert completed["current_location"] == controller.route[-1]
        assert all(
            student["status"] == StudentStatus.DROPPED_OFF
            for student in completed["students"].values()
        )
        second = await controller.start(ROSTER)
        assert second["id"] != first["id"]
    finally:
        await controller.stop()


@pytest.mark.asyncio
async def test_dispatch_failure_rejects_the_trip_and_leaves_the_bus_free() -> None:
    dispatcher = FakeDispatcher(fail=True)
    controller = make_controller(dispatcher)
    try:
        with pytest.raises(BrokerUnavailable):
            await controller.start(ROSTER)
        assert controller.trips == {} and controller.active == {}

        dispatcher.fail = False
        trip = await controller.start(ROSTER)
        assert dispatcher.dispatched == [("bus-1", trip["id"])]
    finally:
        await controller.stop()


@pytest.mark.asyncio
async def test_buses_run_concurrent_trips_but_only_one_each() -> None:
    dispatcher = FakeDispatcher()
    controller = make_controller(dispatcher)
    try:
        first = await controller.start(ROSTER, "bus-1")
        second = await controller.start(ROSTER, "bus-2")
        with pytest.raises(TripInProgress):
            await controller.start(ROSTER, "bus-1")
        assert dispatcher.dispatched == [("bus-1", first["id"]), ("bus-2", second["id"])]

        # Telemetry only advances the trip of the bus that reported it.
        await controller._process_location(
            {"bus_id": "bus-2", "trip_id": second["id"], "sequence": 0, **controller.route[0]}
        )
        await controller._process_location(  # bus-2 claiming bus-1's trip is ignored
            {"bus_id": "bus-2", "trip_id": first["id"], "sequence": 0, **controller.route[0]}
        )
        assert controller.snapshot(second["id"])["current_location"] == controller.route[0]
        assert controller.snapshot(first["id"])["current_location"] is None

        # Finishing bus-2 does not free or disturb bus-1.
        for sequence, location in enumerate(controller.route[1:], start=1):
            await controller._process_location(
                {"bus_id": "bus-2", "trip_id": second["id"], "sequence": sequence, **location}
            )
        assert controller.snapshot(second["id"])["status"] == "COMPLETED"
        assert controller.snapshot(first["id"])["status"] == "IN_PROGRESS"
        with pytest.raises(TripInProgress):
            await controller.start(ROSTER, "bus-1")
        await controller.start(ROSTER, "bus-2")
    finally:
        await controller.stop()


@pytest.mark.asyncio
async def test_one_buses_timeout_does_not_fail_another() -> None:
    controller = make_controller()
    controller.telemetry_timeout_seconds = 0.05
    try:
        silent = await controller.start(ROSTER, "bus-1")
        reporting = await controller.start(ROSTER, "bus-2")
        watchdog = controller.active_trip(silent["id"]).timeout_task  # type: ignore[union-attr]
        await controller._process_location(
            {"bus_id": "bus-2", "trip_id": reporting["id"], "sequence": 0, **controller.route[0]}
        )
        await asyncio.wait_for(asyncio.shield(watchdog), timeout=1)  # type: ignore[arg-type]
        assert controller.snapshot(silent["id"])["failure_reason"] == "TELEMETRY_TIMEOUT"
        assert "bus-1" not in controller.active
    finally:
        await controller.stop()


@pytest.mark.asyncio
async def test_stalled_socket_does_not_block_other_students() -> None:
    controller = make_controller()
    trip = await controller.start(ROSTER)
    manager = controller.websockets
    slow, healthy = RecordingSocket(stall=True), RecordingSocket()
    tasks: list[asyncio.Task] = []
    try:
        await controller.stop()

        for student_id, socket in (("student-1", slow), ("student-2", healthy)):
            await manager.connect(
                (trip["id"], student_id), socket,
                status_event(student_id, StudentStatus.WAITING),
            )

        processing = asyncio.create_task(controller._process_location({"bus_id": "bus-1", "trip_id": trip["id"], "sequence": 0, **controller.route[0]}))
        tasks.append(processing)
        await asyncio.wait_for(slow.send_started.wait(), timeout=1)

        async def subscribe_other_student() -> None:
            async with controller.student_subscription(trip["id"], "student-2"):
                pass

        subscription = asyncio.create_task(subscribe_other_student())
        delivery = asyncio.create_task(healthy.location_received.wait())
        tasks.extend((subscription, delivery))
        _, pending = await asyncio.wait((subscription, delivery), timeout=0.5)
        assert not pending, (
            "A stalled student-1 socket must not block student-2 subscriptions or GPS"
        )
        await subscription
        await asyncio.wait_for(processing, timeout=1)
        await controller._process_location({"bus_id": "bus-1", "trip_id": trip["id"], "sequence": 2,
                                            **controller.route[-1]})
        await asyncio.wait_for(manager.connections[(trip["id"], "student-2")][healthy].queue.join(), 1)
        assert controller.snapshot(trip["id"])["status"] == "COMPLETED"
        assert healthy.messages[-1]["status"] == StudentStatus.DROPPED_OFF
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for student_id, socket in (("student-1", slow), ("student-2", healthy)):
            manager.disconnect((trip["id"], student_id), socket)
        await manager.stop()
        await controller.stop()

@pytest.mark.asyncio
@pytest.mark.parametrize("receive_first", [False, True])
async def test_telemetry_timeout_preserves_state_and_allows_new_trip(receive_first) -> None:
    controller = make_controller()
    controller.telemetry_timeout_seconds = 0.05
    first = await controller.start(ROSTER)
    watchdog = controller.active_trip(first["id"]).timeout_task  # type: ignore[union-attr]
    socket = RecordingSocket()
    key = (first["id"], "student-1")
    try:
        await controller.websockets.connect(
            key, socket, status_event("student-1", StudentStatus.WAITING)
        )
        if receive_first:
            await controller._process_location({"bus_id": "bus-1", "trip_id": first["id"], "sequence": 0, **controller.route[0]})
        await asyncio.wait_for(asyncio.shield(watchdog), timeout=1)
        failed = controller.snapshot(first["id"])
        assert failed["status"] == "FAILED"
        assert failed["failure_reason"] == "TELEMETRY_TIMEOUT"
        assert failed["current_location"] == (controller.route[0] if receive_first else None)
        expected = StudentStatus.ON_BUS if receive_first else StudentStatus.WAITING
        assert all(student["status"] == expected for student in failed["students"].values())
        assert socket.messages[-1] == {
            "type": "trip_status", "trip_id": first["id"],
            "status": "FAILED", "failure_reason": "TELEMETRY_TIMEOUT",
        }

        second = await controller.start(ROSTER)
        await controller._process_location({"bus_id": "bus-1", "trip_id": first["id"], "sequence": 0, **controller.route[0]})
        await controller._fail_trip(first["id"], "TELEMETRY_PROCESSING_FAILED")
        assert controller.active_trip(second["id"]) is not None
        assert controller.snapshot(second["id"])["current_location"] is None
        assert controller.snapshot(first["id"]) == failed
    finally:
        controller.websockets.disconnect(key, socket)
        await controller.websockets.stop()
        await controller.stop()


@pytest.mark.asyncio
async def test_only_valid_progress_refreshes_timeout() -> None:
    controller = make_controller()
    trip = await controller.start(ROSTER)
    try:
        active = controller.active_trip(trip["id"])
        assert active is not None
        active.last_progress -= 1
        before = active.last_progress
        first = {"bus_id": "bus-1", "trip_id": trip["id"], "sequence": 0, **controller.route[0]}
        await controller._process_location(first)
        progress = active.last_progress
        assert progress > before
        for telemetry in (
            first,
            {"bus_id": "bus-1", "trip_id": "old-trip", "sequence": 1, **controller.route[1]},
            {"bus_id": "bus-1", "trip_id": trip["id"], "sequence": len(controller.route), **controller.route[2]},
        ):
            await controller._process_location(telemetry)
            assert active.last_progress == progress
    finally:
        await controller.stop()


@pytest.mark.asyncio
async def test_completion_cancels_watchdog() -> None:
    controller = make_controller()
    first = await controller.start(ROSTER)
    watchdog = controller.active_trip(first["id"]).timeout_task  # type: ignore[union-attr]
    try:
        for sequence, location in enumerate(controller.route):
            await controller._process_location({"bus_id": "bus-1", "trip_id": first["id"], "sequence": sequence, **location})
        await asyncio.gather(watchdog, return_exceptions=True)
        assert watchdog.cancelled()
        assert controller.snapshot(first["id"])["status"] == "COMPLETED"
        assert controller.snapshot(first["id"])["failure_reason"] is None
    finally:
        await controller.stop()


@pytest.mark.asyncio
async def test_consumer_failure_releases_trip_and_keeps_consuming(monkeypatch) -> None:
    controller = make_controller()
    first = await controller.start(ROSTER)
    original = controller._process_location

    async def broken_processor(telemetry):
        raise RuntimeError("Injected processing failure")

    monkeypatch.setattr(controller, "_process_location", broken_processor)
    consumer = asyncio.create_task(controller.consume_locations())
    try:
        await controller.location_queue.put({"bus_id": "bus-1", "trip_id": first["id"], "sequence": 0, **controller.route[0]})
        await asyncio.wait_for(controller.location_queue.join(), timeout=1)
        assert controller.snapshot(first["id"])["failure_reason"] == "TELEMETRY_PROCESSING_FAILED"
        assert not consumer.done()

        monkeypatch.setattr(controller, "_process_location", original)
        second = await controller.start(ROSTER)
        await controller.location_queue.put({"bus_id": "bus-1", "trip_id": second["id"], "sequence": 0, **controller.route[0]})
        await asyncio.wait_for(controller.location_queue.join(), timeout=1)
        assert controller.snapshot(second["id"])["current_location"] == controller.route[0]
    finally:
        consumer.cancel()
        await asyncio.gather(consumer, return_exceptions=True)
        await controller.stop()
