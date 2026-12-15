"""Regression coverage for telemetry failures and slow-client isolation."""

import asyncio
import json

import pytest

from app.application.trips import TripController
from app.domain.events import StudentEvent, status_event
from app.domain.models import StudentDefinition
from app.domain.status import StudentStatus
from app.infrastructure.websockets import WebSocketManager


class FakePublisher:
    is_connected = True

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.attempts = 0
        self.payloads: list[dict] = []

    def publish(self, topic: str, payload: str) -> None:
        self.attempts += 1
        self.payloads.append(json.loads(payload))
        if self.fail:
            raise RuntimeError("Injected publishing failure")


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
        parent_token=f"{student_id}-token",
        pickup_route_index=0,
        dropoff_route_index=2,
    )
    for student_id in ("student-1", "student-2")
)


def make_controller(publisher: FakePublisher | None = None) -> TripController:
    controller = TripController(
        publisher if publisher is not None else FakePublisher(),
        WebSocketManager(),
        interval_seconds=0.01,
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
        await controller._process_location({"trip_id": controller.active_trip_id, "sequence": 0, **controller.route[0]})
        await controller._process_location({"trip_id": controller.active_trip_id, "sequence": 2, **controller.route[2]})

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
async def test_publishing_failure_marks_trip_failed_and_releases_bus() -> None:
    publisher = FakePublisher(fail=True)
    controller = make_controller(publisher)
    first = await controller.start(ROSTER)
    task = controller.simulation_task
    assert task is not None
    try:
        # Run the actual simulator, including its first publish. Collect its
        # exception so the regression is the stuck state, not a leaked task.
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=3)
        assert publisher.attempts == 1
        assert publisher.payloads[0] == {"trip_id": first["id"], "sequence": 0, **controller.route[0]}
        failed = controller.snapshot(first["id"])
        assert failed["status"] == "FAILED", (
            "A publishing failure must become an explicit terminal trip state"
        )
        assert failed["current_location"] is None
        assert failed["failure_reason"] == "PUBLISH_FAILED"
        assert all(
            student["status"] == StudentStatus.WAITING
            for student in failed["students"].values()
        )
        assert controller.active_trip_id is None

        publisher.fail = False
        second = await controller.start(ROSTER)
        assert second["id"] != first["id"]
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

        processing = asyncio.create_task(controller._process_location({"trip_id": controller.active_trip_id, "sequence": 0, **controller.route[0]}))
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
        await controller._process_location({"trip_id": trip["id"], "sequence": 2,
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
    publisher_task = controller.simulation_task
    watchdog = controller.timeout_task
    socket = RecordingSocket()
    key = (first["id"], "student-1")
    try:
        await controller.websockets.connect(
            key, socket, status_event("student-1", StudentStatus.WAITING)
        )
        if receive_first:
            await controller._process_location({"trip_id": first["id"], "sequence": 0, **controller.route[0]})
        await asyncio.wait_for(asyncio.shield(watchdog), timeout=1)
        failed = controller.snapshot(first["id"])
        assert failed["status"] == "FAILED"
        assert failed["failure_reason"] == "TELEMETRY_TIMEOUT"
        assert failed["current_location"] == (controller.route[0] if receive_first else None)
        expected = StudentStatus.ON_BUS if receive_first else StudentStatus.WAITING
        assert all(student["status"] == expected for student in failed["students"].values())
        assert publisher_task.cancelled()
        assert socket.messages[-1] == {
            "type": "trip_status", "trip_id": first["id"],
            "status": "FAILED", "failure_reason": "TELEMETRY_TIMEOUT",
        }

        second = await controller.start(ROSTER)
        await controller._process_location({"trip_id": first["id"], "sequence": 0, **controller.route[0]})
        await controller._fail_trip(first["id"], "PUBLISH_FAILED")
        assert controller.active_trip_id == second["id"]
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
        controller._last_progress -= 1
        before = controller._last_progress
        first = {"trip_id": trip["id"], "sequence": 0, **controller.route[0]}
        await controller._process_location(first)
        progress = controller._last_progress
        assert progress > before
        for telemetry in (
            first,
            {"trip_id": "old-trip", "sequence": 1, **controller.route[1]},
            {"trip_id": trip["id"], "sequence": len(controller.route), **controller.route[2]},
        ):
            await controller._process_location(telemetry)
            assert controller._last_progress == progress
    finally:
        await controller.stop()


@pytest.mark.asyncio
async def test_completion_cancels_watchdog() -> None:
    controller = make_controller()
    first = await controller.start(ROSTER)
    watchdog = controller.timeout_task
    try:
        for sequence, location in enumerate(controller.route):
            await controller._process_location({"trip_id": first["id"], "sequence": sequence, **location})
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
        await controller.location_queue.put({"trip_id": first["id"], "sequence": 0, **controller.route[0]})
        await asyncio.wait_for(controller.location_queue.join(), timeout=1)
        assert controller.snapshot(first["id"])["failure_reason"] == "TELEMETRY_PROCESSING_FAILED"
        assert not consumer.done()

        monkeypatch.setattr(controller, "_process_location", original)
        second = await controller.start(ROSTER)
        await controller.location_queue.put({"trip_id": second["id"], "sequence": 0, **controller.route[0]})
        await asyncio.wait_for(controller.location_queue.join(), timeout=1)
        assert controller.snapshot(second["id"])["current_location"] == controller.route[0]
    finally:
        consumer.cancel()
        await asyncio.gather(consumer, return_exceptions=True)
        await controller.stop()
