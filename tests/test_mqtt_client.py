import asyncio
import json
from types import SimpleNamespace

import pytest

from app.infrastructure.mqtt import MQTTService


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"lat": -19.9, "lon": -43.9},
    {"trip_id": "", "sequence": 0, "lat": -19.9, "lon": -43.9},
    {"trip_id": 1, "sequence": 0, "lat": -19.9, "lon": -43.9},
    {"trip_id": "trip-1", "sequence": 0, "lat": float("nan"), "lon": -43.9},
    {"trip_id": "trip-1", "sequence": 0, "lat": 91, "lon": -43.9},
    [],
])
async def test_invalid_or_unidentified_telemetry_is_not_queued(payload):
    service = MQTTService()
    service._loop = asyncio.get_running_loop()
    service._location_queue = asyncio.Queue()
    message = SimpleNamespace(topic="bus/bus-7/location", payload=json.dumps(payload).encode())
    service._on_message(service.client, None, message)
    await asyncio.sleep(0)
    assert service._location_queue.empty()


@pytest.mark.asyncio
async def test_callback_thread_delivers_trip_identity_to_asyncio():
    service = MQTTService()
    service._loop = asyncio.get_running_loop()
    service._location_queue = asyncio.Queue()
    payload = {"trip_id": "trip-1", "sequence": 0, "lat": -19.9, "lon": -43.9}
    message = SimpleNamespace(topic="bus/bus-7/location", payload=json.dumps(payload).encode())
    await asyncio.to_thread(service._on_message, service.client, None, message)
    assert await asyncio.wait_for(service._location_queue.get(), timeout=1) == {**payload, "bus_id": "bus-7"}


@pytest.mark.asyncio
@pytest.mark.parametrize("sequence", [None, -1, True, False, 1.5, "1"])
async def test_invalid_sequences_are_not_queued(sequence):
    service = MQTTService()
    service._loop = asyncio.get_running_loop()
    service._location_queue = asyncio.Queue()
    payload = {"trip_id": "trip-1", "lat": -19.9, "lon": -43.9}
    if sequence is not None:
        payload["sequence"] = sequence
    service._on_message(service.client, None, SimpleNamespace(topic="bus/bus-7/location", payload=json.dumps(payload).encode()))
    await asyncio.sleep(0)
    assert service._location_queue.empty()


@pytest.mark.asyncio
@pytest.mark.parametrize("topic", ["bus/location", "bus//location", "bus/a/b/location", "x/bus-1/location", "bus/bus-1/trip"])
async def test_unexpected_topics_are_not_queued(topic):
    service = MQTTService()
    service._loop = asyncio.get_running_loop()
    service._location_queue = asyncio.Queue()
    payload = {"trip_id": "trip-1", "sequence": 0, "lat": -19.9, "lon": -43.9}
    service._on_message(service.client, None, SimpleNamespace(topic=topic, payload=json.dumps(payload).encode()))
    await asyncio.sleep(0)
    assert service._location_queue.empty()


def test_dispatch_trip_publishes_the_assignment_with_qos_1():
    service = MQTTService()
    published = []

    class Client:
        def publish(self, topic, payload, qos=0):
            published.append((topic, json.loads(payload), qos))
            return SimpleNamespace(rc=0)

    service.client = Client()  # type: ignore[assignment]
    service.dispatch_trip("bus-7", "trip-1", ({"lat": -19.9, "lon": -43.9}, {"lat": -19.8, "lon": -43.8}))
    assert published == [("bus/bus-7/trip", {
        "trip_id": "trip-1", "steps_per_segment": 300,
        "stops": [{"lat": -19.9, "lon": -43.9}, {"lat": -19.8, "lon": -43.8}],
    }, 1)]


def test_broker_credentials_are_applied_when_given(monkeypatch) -> None:
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        "paho.mqtt.client.Client.username_pw_set",
        lambda self, username, password=None: calls.append((username, password)),
    )

    MQTTService(username="api", password="s3cret")
    MQTTService()  # anonymous local-dev broker

    assert calls == [("api", "s3cret")]

