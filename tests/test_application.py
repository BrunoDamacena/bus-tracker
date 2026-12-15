import pytest
from fastapi.testclient import TestClient

import app.main as application
from app.config import Settings


class StubMQTT:
    def __init__(self, host="localhost", port=1883) -> None:
        self.host = host
        self.port = port
        self.is_connected = False
        self.stopped = False
        self.dispatched: list[tuple[str, str]] = []

    def start(self, loop, location_queue) -> None:
        self.is_connected = True

    def stop(self) -> None:
        self.stopped = True
        self.is_connected = False

    def dispatch_trip(self, bus_id: str, trip_id: str) -> None:
        self.dispatched.append((bus_id, trip_id))


ADMIN_HEADERS = {"X-Admin-Token": "demo-admin-token"}


def test_factory_isolates_trips_and_cleans_up_lifespan(monkeypatch) -> None:
    services = []

    def new_mqtt(**kwargs):
        service = StubMQTT(**kwargs)
        services.append(service)
        return service

    monkeypatch.setattr(application, "MQTTService", new_mqtt)
    monkeypatch.setenv("SIMULATION_INTERVAL_SECONDS", "60")
    with TestClient(application.create_app(Settings(simulation_interval_seconds=60))) as first:
        created = first.post("/trips", headers=ADMIN_HEADERS)
        assert created.status_code == 201
        trip_id = created.json()["id"]
        assert len(created.json()["students"]) == 10
        assert first.post("/trips", headers=ADMIN_HEADERS).status_code == 409

        with TestClient(application.create_app(Settings())) as second:
            assert second.get(f"/trips/{trip_id}", headers=ADMIN_HEADERS).status_code == 404

        assert first.get(f"/trips/{trip_id}", headers=ADMIN_HEADERS).status_code == 200

    assert all(service.stopped for service in services)


def test_custom_roster_uses_shared_waypoint_conversion(monkeypatch) -> None:
    monkeypatch.setattr(application, "MQTTService", StubMQTT)
    monkeypatch.setenv("SIMULATION_INTERVAL_SECONDS", "60")
    student = {
        "id": "custom", "name": "Marina",
        "parent_token": "marina-token", "pickup_waypoint_index": 2,
    }
    with TestClient(application.create_app(Settings(simulation_interval_seconds=60))) as client:
        duplicate = client.post(
            "/trips", headers=ADMIN_HEADERS, json={"students": [student, student]}
        )
        assert duplicate.status_code == 422
        created = client.post(
            "/trips", headers=ADMIN_HEADERS, json={"students": [student]}
        )
        assert created.status_code == 201
        trip = created.json()
        assert trip["students"]["custom"]["pickup_route_index"] == 600
        assert trip["students"]["custom"]["dropoff_route_index"] == 1200
        assert "parent_token" not in trip["students"]["custom"]
        path = f"/trips/{trip['id']}/students/custom"
        assert client.get(path, headers={"X-Parent-Token": "marina-token"}).status_code == 200
        assert client.get(path, headers={"X-Parent-Token": "wrong"}).status_code == 403


def test_disconnected_broker_maps_to_service_unavailable() -> None:
    client = TestClient(application.create_app(Settings()))
    response = client.post("/trips", headers=ADMIN_HEADERS)
    assert response.status_code == 503
    assert response.json() == {"detail": "MQTT broker is not connected"}


def test_configured_mqtt_and_admin_token_are_used(monkeypatch) -> None:
    services = []

    def new_mqtt(**kwargs):
        service = StubMQTT(**kwargs)
        services.append(service)
        return service

    monkeypatch.setattr(application, "MQTTService", new_mqtt)
    settings = Settings(mqtt_host="broker", mqtt_port=1884, admin_token="custom-token")
    with TestClient(application.create_app(settings)) as client:
        path = "/trips/missing"
        assert client.get(path, headers=ADMIN_HEADERS).status_code == 403
        assert client.get(path, headers={"X-Admin-Token": "custom-token"}).status_code == 404
    assert services[0].host == "broker"
    assert services[0].port == 1884


def test_each_bus_gets_its_own_trip_and_assignment(monkeypatch) -> None:
    services: list[StubMQTT] = []

    def new_mqtt(**kwargs):
        services.append(StubMQTT(**kwargs))
        return services[-1]

    monkeypatch.setattr(application, "MQTTService", new_mqtt)
    with TestClient(application.create_app(Settings())) as client:
        default = client.post("/trips", headers=ADMIN_HEADERS)
        other = client.post("/trips", headers=ADMIN_HEADERS, json={"bus_id": "bus-2"})
        assert (default.status_code, other.status_code) == (201, 201)
        assert default.json()["bus_id"] == "bus-1" and other.json()["bus_id"] == "bus-2"
        assert default.json()["id"] != other.json()["id"]
        assert client.post("/trips", headers=ADMIN_HEADERS, json={"bus_id": "bus-2"}).status_code == 409
        assert services[0].dispatched == [("bus-1", default.json()["id"]), ("bus-2", other.json()["id"])]


@pytest.mark.parametrize("bus_id", ["", "bus/1", "bus/#", "+", "a b", "x" * 65])
def test_bus_ids_that_could_alter_the_topic_are_rejected(monkeypatch, bus_id) -> None:
    monkeypatch.setattr(application, "MQTTService", StubMQTT)
    with TestClient(application.create_app(Settings())) as client:
        response = client.post("/trips", headers=ADMIN_HEADERS, json={"bus_id": bus_id})
        assert response.status_code == 422
