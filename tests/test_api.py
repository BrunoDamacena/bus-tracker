import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import create_app
from app.core.config import Settings


client = TestClient(create_app(Settings()))


def test_trip_state_requires_admin_token() -> None:
    path = "/trips/missing"
    assert client.get(path).status_code == 422
    assert client.get(path, headers={"X-Admin-Token": "wrong"}).status_code == 403
    assert (
        client.get(path, headers={"X-Admin-Token": "demo-admin-token"}).status_code
        == 404
    )


def test_unknown_trip_cannot_authorize_a_parent() -> None:
    response = client.get(
        "/trips/missing/students/student-1",
        headers={"X-Parent-Token": "ana-parent-token"},
    )
    assert response.status_code == 403


def test_websocket_rejects_an_invalid_trip() -> None:
    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(
            "/trips/missing/students/student-1/location"
            "?parent_token=ana-parent-token"
        ):
            pass
    assert error.value.code == 1008
