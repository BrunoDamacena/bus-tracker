import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.rate_limit import LoginLimiter
from app.api.routes import create_router
from app.application.catalog import CatalogService
from app.application.trips import ActiveTrip, TripController
from app.domain.status import StudentStatus, TripStatus
from app.domain.trips import build_trip
from app.infrastructure.persistence.memory_catalog import MemoryCatalog
from app.infrastructure.websockets import WebSocketManager
from app.seed import seed_demo_data
from tests.support import PLAN_1, ROUTE, STUDENT_DEFINITIONS, TOKENS, bearer


def token(guardian_id: str) -> str:
    return TOKENS.issue(guardian_id)


def seeded_catalog() -> CatalogService:
    repository = MemoryCatalog()
    asyncio.run(seed_demo_data(repository))
    return CatalogService(repository)


class StubPublisher:
    is_connected = True

    def dispatch_trip(self, bus_id, trip_id, stops):
        pass


def make_trip():
    manager = WebSocketManager()
    controller = TripController(StubPublisher(), manager)
    controller.trips["trip-a"] = build_trip("trip-a", STUDENT_DEFINITIONS, "bus-1", "route-1")
    controller.trip_definitions["trip-a"] = STUDENT_DEFINITIONS
    controller.active["bus-1"] = ActiveTrip("trip-a", "bus-1", "route-1", PLAN_1.stops, 0.0)
    return controller, manager


@pytest.mark.parametrize("student_status", list(StudentStatus))
def test_connection_receives_current_status_first(student_status):
    controller, manager = make_trip()
    controller.trips["trip-a"]["students"]["student-1"]["status"] = student_status
    app = FastAPI()
    app.include_router(create_router(controller, manager, seeded_catalog(), "admin", TOKENS, LoginLimiter(5, 20, 300)))
    with TestClient(app) as client:
        path = f"/trips/trip-a/students/student-1/location?access_token={token('guardian-1')}"
        with client.websocket_connect(path) as websocket:
            assert websocket.receive_json() == {
                "type": "student_status",
                "student_id": "student-1",
                "status": student_status.value,
            }
        response = client.get(
            "/trips/trip-a/students/student-1",
            headers=bearer("guardian-1"),
        )
        assert response.json()["status"] == student_status.value
    assert manager.connections == {}


@pytest.mark.asyncio
async def test_subscription_snapshot_cannot_race_with_boarding():
    controller, _ = make_trip()
    async with controller.student_subscription("trip-a", "student-1") as student:
        assert student["status"] is StudentStatus.WAITING
        telemetry = asyncio.create_task(controller._process_location({"bus_id": "bus-1", "trip_id": "trip-a", "sequence": 0, **ROUTE[0]}))
        await asyncio.sleep(0)
        assert not telemetry.done()
    await telemetry
    assert controller.student_snapshot("trip-a", "student-1")["status"] is StudentStatus.ON_BUS


def test_late_connection_to_failed_trip_receives_failure_without_gps():
    controller, manager = make_trip()
    controller.trips["trip-a"]["status"] = TripStatus.FAILED
    controller.trips["trip-a"]["failure_reason"] = "TELEMETRY_TIMEOUT"
    controller.active.clear()
    app = FastAPI()
    app.include_router(create_router(controller, manager, seeded_catalog(), "admin", TOKENS, LoginLimiter(5, 20, 300)))
    with TestClient(app) as client:
        path = f"/trips/trip-a/students/student-1/location?access_token={token('guardian-1')}"
        with client.websocket_connect(path) as websocket:
            assert websocket.receive_json()["status"] == "WAITING"
            assert websocket.receive_json() == {
                "type": "trip_status", "trip_id": "trip-a", "status": "FAILED",
                "failure_reason": "TELEMETRY_TIMEOUT",
            }
    assert manager.connections == {}
