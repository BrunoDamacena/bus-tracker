import pytest
from fastapi.testclient import TestClient

import app.main as application
from app.config import Settings
from tests.support import login
from tests.test_application import ADMIN_HEADERS, StubMQTT

ROUTE = {"id": "mini", "name": "Mini", "stops": [
    {"name": "A", "lat": -19.9, "lon": -43.9},
    {"name": "B", "lat": -19.91, "lon": -43.91},
    {"name": "School", "lat": -19.92, "lon": -43.92},
]}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(application, "MQTTService", StubMQTT)
    with TestClient(application.create_app(Settings())) as test_client:
        yield test_client


def test_demo_catalog_is_available_without_a_database(client) -> None:
    buses = client.get("/buses", headers=ADMIN_HEADERS).json()
    assert [b["id"] for b in buses] == ["bus-1", "bus-2", "bus-3", "bus-4"]
    assert len(client.get("/students", headers=ADMIN_HEADERS).json()) == 22
    assert len(client.get("/routes/route-1", headers=ADMIN_HEADERS).json()["stops"]) == 9


@pytest.mark.parametrize("method, path", [
    ("get", "/buses"), ("get", "/routes"), ("get", "/students"),
    ("post", "/buses"), ("delete", "/routes/route-1"), ("delete", "/students/student-1"),
])
def test_catalog_endpoints_require_the_admin_token(client, method, path) -> None:
    assert getattr(client, method)(path).status_code == 422  # header missing
    wrong = getattr(client, method)(path, headers={"X-Admin-Token": "wrong"})
    assert wrong.status_code == 403


def test_routes_with_overlapping_geofences_are_unprocessable(client) -> None:
    crowded = {"id": "crowded", "name": "Crowded", "stops": [
        {"name": "A", "lat": 0.0, "lon": 0.0}, {"name": "School", "lat": 0.0, "lon": 0.0005},
    ]}
    assert client.post("/routes", headers=ADMIN_HEADERS, json=crowded).status_code == 422
    assert client.get("/routes/crowded", headers=ADMIN_HEADERS).status_code == 404


def test_create_get_and_delete_round_trip(client) -> None:
    assert client.post("/routes", headers=ADMIN_HEADERS, json=ROUTE).status_code == 201
    assert client.get("/routes/mini", headers=ADMIN_HEADERS).json() == ROUTE
    assert client.post("/routes", headers=ADMIN_HEADERS, json=ROUTE).status_code == 409
    assert client.delete("/routes/mini", headers=ADMIN_HEADERS).status_code == 204
    assert client.get("/routes/mini", headers=ADMIN_HEADERS).status_code == 404
    assert client.delete("/routes/mini", headers=ADMIN_HEADERS).status_code == 404


def test_validation_errors_are_422(client) -> None:
    short = {**ROUTE, "stops": ROUTE["stops"][:1]}
    assert client.post("/routes", headers=ADMIN_HEADERS, json=short).status_code == 422
    bad_coordinate = {**ROUTE, "stops": [*ROUTE["stops"][:2], {"name": "X", "lat": 99, "lon": 0}]}
    assert client.post("/routes", headers=ADMIN_HEADERS, json=bad_coordinate).status_code == 422
    orphan = {"id": "s", "name": "S", "route_id": "nope", "pickup_stop": 0}
    assert client.post("/students", headers=ADMIN_HEADERS, json=orphan).status_code == 422
    unsafe = {**orphan, "id": "a/b"}
    assert client.post("/students", headers=ADMIN_HEADERS, json=unsafe).status_code == 422


def test_guardian_passwords_and_hashes_are_never_returned(client) -> None:
    created = client.post("/guardians", headers=ADMIN_HEADERS, json={
        "id": "g", "name": "G", "email": "G@Example.com", "password": "secret-123",
        "student_ids": ["student-1", "student-1"],
    })
    assert created.status_code == 201
    assert created.json() == {
        "id": "g", "name": "G", "email": "g@example.com", "student_ids": ["student-1"],
    }
    for response in (created, client.get("/guardians/g", headers=ADMIN_HEADERS),
                     client.get("/guardians", headers=ADMIN_HEADERS)):
        assert "secret-123" not in response.text and "scrypt" not in response.text
        assert "password" not in response.text.replace('"password_hash"', "")


def test_deleting_a_bus_or_route_with_a_trip_in_progress_is_a_conflict(client) -> None:
    assert client.post("/trips", headers=ADMIN_HEADERS, json={"bus_id": "bus-1"}).status_code == 201
    assert client.delete("/buses/bus-1", headers=ADMIN_HEADERS).status_code == 409
    assert client.delete("/routes/route-1", headers=ADMIN_HEADERS).status_code == 409


def test_one_trip_per_route_even_on_a_different_bus(client) -> None:
    assert client.post("/trips", headers=ADMIN_HEADERS, json={"bus_id": "bus-1"}).status_code == 201
    clash = client.post("/trips", headers=ADMIN_HEADERS,
                        json={"bus_id": "bus-2", "route_id": "route-1"})
    assert clash.status_code == 409  # the same children cannot be on two trips
    assert client.post("/trips", headers=ADMIN_HEADERS, json={"bus_id": "bus-2"}).status_code == 201


def test_a_running_trip_is_a_snapshot_unaffected_by_catalog_edits(client) -> None:
    trip = client.post("/trips", headers=ADMIN_HEADERS, json={"bus_id": "bus-1"}).json()
    trip_id = trip["id"]
    maria = login(client)

    client.post("/students", headers=ADMIN_HEADERS, json={
        "id": "late", "name": "Late", "route_id": "route-1", "pickup_stop": 0,
    })
    assert client.delete("/students/student-1", headers=ADMIN_HEADERS).status_code == 204

    after = client.get(f"/trips/{trip_id}", headers=ADMIN_HEADERS).json()
    assert sorted(after["students"]) == sorted(trip["students"])  # no "late", still has student-1
    # The trip still lists them, but deleting the student removed the guardian's link.
    assert client.get(f"/trips/{trip_id}/students/student-1", headers=maria).status_code == 403
