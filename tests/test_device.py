import asyncio

import pytest

from app.simulation.device import BusFleet, parse_trip_assignment


@pytest.mark.parametrize("payload, expected", [
    (b'{"trip_id": "t-1"}', "t-1"),
    (b'{"trip_id": ""}', None),
    (b'{"trip_id": 5}', None),
    (b'{}', None),
    (b'not json', None),
    (b'\xff\xfe', None),
    (b'[]', None),
])
def test_parse_trip_assignment(payload, expected) -> None:
    assert parse_trip_assignment(payload) == expected


@pytest.mark.asyncio
async def test_reassignment_replaces_the_buses_running_trip_without_touching_others(monkeypatch) -> None:
    started: list[tuple[str, str]] = []
    cancelled: list[str] = []

    async def fake_simulate(publish, route, interval, *, trip_id, bus_id) -> None:
        started.append((bus_id, trip_id))
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(trip_id)
            raise

    monkeypatch.setattr("app.simulation.device.simulate_trip", fake_simulate)
    fleet = BusFleet(["bus-1", "bus-2"], "localhost", 1883, 1.0)
    monkeypatch.setattr(fleet.client, "connect_async", lambda *a, **k: None)
    monkeypatch.setattr(fleet.client, "loop_start", lambda: None)
    monkeypatch.setattr(fleet.client, "loop_stop", lambda: None)
    monkeypatch.setattr(fleet.client, "disconnect", lambda: None)

    runner = asyncio.create_task(fleet.run())
    try:
        for assignment in (("bus-1", "t-1"), ("bus-2", "t-2"), ("bus-1", "t-3")):
            fleet._assignments.put_nowait(assignment)
            for _ in range(5):  # let the fleet start each trip before the next arrives
                await asyncio.sleep(0)
        assert started == [("bus-1", "t-1"), ("bus-2", "t-2"), ("bus-1", "t-3")]
        assert cancelled == ["t-1"]
    finally:
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
    assert sorted(cancelled) == ["t-1", "t-2", "t-3"]
