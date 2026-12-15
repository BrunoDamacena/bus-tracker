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
    message = SimpleNamespace(payload=json.dumps(payload).encode())
    service._on_message(service.client, None, message)
    await asyncio.sleep(0)
    assert service._location_queue.empty()


@pytest.mark.asyncio
async def test_callback_thread_delivers_trip_identity_to_asyncio():
    service = MQTTService()
    service._loop = asyncio.get_running_loop()
    service._location_queue = asyncio.Queue()
    payload = {"trip_id": "trip-1", "sequence": 0, "lat": -19.9, "lon": -43.9}
    message = SimpleNamespace(payload=json.dumps(payload).encode())
    await asyncio.to_thread(service._on_message, service.client, None, message)
    assert await asyncio.wait_for(service._location_queue.get(), timeout=1) == payload


@pytest.mark.asyncio
@pytest.mark.parametrize("sequence", [None, -1, True, False, 1.5, "1"])
async def test_invalid_sequences_are_not_queued(sequence):
    service = MQTTService()
    service._loop = asyncio.get_running_loop()
    service._location_queue = asyncio.Queue()
    payload = {"trip_id": "trip-1", "lat": -19.9, "lon": -43.9}
    if sequence is not None:
        payload["sequence"] = sequence
    service._on_message(service.client, None, SimpleNamespace(payload=json.dumps(payload).encode()))
    await asyncio.sleep(0)
    assert service._location_queue.empty()
