import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import create_router
from app.application.trips import TripController
from app.domain.status import StudentStatus, TripStatus
from app.domain.trips import build_trip
from app.infrastructure.websockets import WebSocketManager
from app.simulation.roster import STUDENT_DEFINITIONS


class StubPublisher:
    is_connected = True

    def publish(self, topic, payload):
        pass


def make_trip():
    manager = WebSocketManager()
    controller = TripController(StubPublisher(), manager)
    controller.trips["trip-a"] = build_trip("trip-a", STUDENT_DEFINITIONS)
    controller.trip_definitions["trip-a"] = STUDENT_DEFINITIONS
    controller.active_trip_id = "trip-a"
    return controller, manager


@pytest.mark.parametrize("student_status", list(StudentStatus))
def test_connection_receives_current_status_first(student_status):
    controller, manager = make_trip()
    controller.trips["trip-a"]["students"]["student-1"]["status"] = student_status
    app = FastAPI()
    app.include_router(create_router(controller, manager, "admin"))
    with TestClient(app) as client:
        path = "/trips/trip-a/students/student-1/location?parent_token=ana-parent-token"
        with client.websocket_connect(path) as websocket:
            assert websocket.receive_json() == {
                "type": "student_status",
                "student_id": "student-1",
                "status": student_status.value,
            }
        response = client.get(
            "/trips/trip-a/students/student-1",
            headers={"X-Parent-Token": "ana-parent-token"},
        )
        assert response.json()["status"] == student_status.value
    assert manager.connections == {}


@pytest.mark.asyncio
async def test_subscription_snapshot_cannot_race_with_boarding():
    controller, _ = make_trip()
    async with controller.student_subscription("trip-a", "student-1") as student:
        assert student["status"] is StudentStatus.WAITING
        telemetry = asyncio.create_task(controller._process_location({"trip_id": controller.active_trip_id, "sequence": 0, **controller.route[0]}))
        await asyncio.sleep(0)
        assert not telemetry.done()
    await telemetry
    assert controller.student_snapshot("trip-a", "student-1")["status"] is StudentStatus.ON_BUS


def test_late_connection_to_failed_trip_receives_failure_without_gps():
    controller, manager = make_trip()
    controller.trips["trip-a"]["status"] = TripStatus.FAILED
    controller.trips["trip-a"]["failure_reason"] = "TELEMETRY_TIMEOUT"
    controller.active_trip_id = None
    app = FastAPI()
    app.include_router(create_router(controller, manager, "admin"))
    with TestClient(app) as client:
        path = "/trips/trip-a/students/student-1/location?parent_token=ana-parent-token"
        with client.websocket_connect(path) as websocket:
            assert websocket.receive_json()["status"] == "WAITING"
            assert websocket.receive_json() == {
                "type": "trip_status", "trip_id": "trip-a", "status": "FAILED",
                "failure_reason": "TELEMETRY_TIMEOUT",
            }
    assert manager.connections == {}
