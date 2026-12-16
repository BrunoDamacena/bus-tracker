import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import app.main as application
from app.config import Settings
from app.main import create_app
from tests.support import login
from tests.test_application import StubMQTT

client = TestClient(create_app(Settings()))


def test_trip_state_requires_admin_token() -> None:
    path = "/trips/missing"
    assert client.get(path).status_code == 422
    assert client.get(path, headers={"X-Admin-Token": "wrong"}).status_code == 403
    assert (
        client.get(path, headers={"X-Admin-Token": "demo-admin-token"}).status_code
        == 404
    )


def test_unknown_trip_is_not_found_for_a_linked_guardian(monkeypatch) -> None:
    monkeypatch.setattr(application, "MQTTService", StubMQTT)
    with TestClient(create_app(Settings())) as app_client:
        headers = login(app_client, "maria@example.com")  # guardian of student-1
        assert app_client.get("/trips/missing/students/student-1", headers=headers).status_code == 404
        # A guardian of someone else learns nothing about the trip: 403, not 404.
        assert app_client.get("/trips/missing/students/student-3", headers=headers).status_code == 403


def test_websocket_rejects_an_invalid_trip(monkeypatch) -> None:
    monkeypatch.setattr(application, "MQTTService", StubMQTT)
    with TestClient(create_app(Settings())) as app_client:
        token = login(app_client)["Authorization"].removeprefix("Bearer ")
        with pytest.raises(WebSocketDisconnect) as error, app_client.websocket_connect(
            f"/trips/missing/students/student-1/location?access_token={token}"
        ):
            pass
    assert error.value.code == 1008
