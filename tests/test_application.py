import pytest
from fastapi.testclient import TestClient

import app.main as application
from app.config import Settings
from tests.support import login


class StubMQTT:
    def __init__(self, host="localhost", port=1883, username=None, password=None) -> None:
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

    def dispatch_trip(self, bus_id: str, trip_id: str, stops) -> None:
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


def test_students_created_through_the_api_ride_and_authenticate(monkeypatch) -> None:
    monkeypatch.setattr(application, "MQTTService", StubMQTT)
    with TestClient(application.create_app(Settings())) as client:
        route = {"id": "mini", "name": "Mini", "stops": [
            {"name": "A", "lat": -19.9, "lon": -43.9},
            {"name": "B", "lat": -19.91, "lon": -43.91},
            {"name": "School", "lat": -19.92, "lon": -43.92},
        ]}
        assert client.post("/routes", headers=ADMIN_HEADERS, json=route).status_code == 201
        assert client.post("/buses", headers=ADMIN_HEADERS,
                           json={"id": "bus-9", "name": "Nine", "route_id": "mini"}).status_code == 201
        student = {"id": "custom", "name": "Marina", "route_id": "mini",
                   "pickup_stop": 1}
        assert client.post("/students", headers=ADMIN_HEADERS, json=student).status_code == 201
        guardian = {"id": "marina-mom", "name": "Mom", "email": "mom@example.com",
                    "password": "marina-password", "student_ids": ["custom"]}
        assert client.post("/guardians", headers=ADMIN_HEADERS, json=guardian).status_code == 201

        created = client.post("/trips", headers=ADMIN_HEADERS, json={"bus_id": "bus-9"})
        assert created.status_code == 201
        trip = created.json()
        assert trip["route_id"] == "mini"
        assert list(trip["students"]) == ["custom"]
        assert trip["students"]["custom"]["pickup_stop"] == 1
        assert trip["students"]["custom"]["dropoff_stop"] == 2
        path = f"/trips/{trip['id']}/students/custom"
        mom = login(client, "mom@example.com", "marina-password")
        assert client.get(path, headers=mom).status_code == 200
        assert client.get(path, headers=login(client)).status_code == 403  # not Maria's child


def test_disconnected_broker_maps_to_service_unavailable(monkeypatch) -> None:
    class Offline(StubMQTT):
        def start(self, loop, location_queue) -> None:
            pass  # never connects

    monkeypatch.setattr(application, "MQTTService", Offline)
    with TestClient(application.create_app(Settings())) as client:
        response = client.post("/trips", headers=ADMIN_HEADERS)
    assert response.status_code == 503
    assert response.json() == {"detail": "MQTT broker is not connected"}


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


def test_health_reports_the_broker_and_the_home_page_serves_the_map(monkeypatch) -> None:
    monkeypatch.setattr(application, "MQTTService", StubMQTT)
    with TestClient(application.create_app(Settings())) as client:
        assert client.get("/health").json() == {"status": "ok", "mqtt": True}

        home = client.get("/", follow_redirects=False)
        assert home.status_code == 307 and home.headers["location"] == "/map/"
        page = client.get("/map/")
        assert page.status_code == 200 and "School bus live tracking" in page.text
        assert client.get("/map/app.js").status_code == 200
        assert client.get("/map/vendor/leaflet.js").status_code == 200
        # The static mount must not shadow the API.
        assert client.get("/buses", headers=ADMIN_HEADERS).status_code == 200


def test_health_is_503_while_the_broker_is_down(monkeypatch) -> None:
    class DownMQTT(StubMQTT):
        def start(self, loop, location_queue) -> None:
            pass  # never connects

    monkeypatch.setattr(application, "MQTTService", DownMQTT)
    with TestClient(application.create_app(Settings())) as client:
        response = client.get("/health")
        assert response.status_code == 503
        assert response.json() == {"status": "unavailable", "mqtt": False}
