import asyncio

import pytest

from app.domain.buses import TripAssignment
from app.simulation.device import BusFleet


@pytest.mark.asyncio
async def test_reassignment_replaces_the_buses_running_trip_without_touching_others(monkeypatch) -> None:
    started: list[tuple[str, str]] = []
    routes: list[int] = []
    cancelled: list[str] = []

    async def fake_simulate(publish, route, interval, *, trip_id, bus_id) -> None:
        started.append((bus_id, trip_id))
        routes.append(len(route))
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
        stops = ({"lat": -19.9, "lon": -43.9}, {"lat": -19.8, "lon": -43.8})
        for bus_id, trip_id in (("bus-1", "t-1"), ("bus-2", "t-2"), ("bus-1", "t-3")):
            fleet._assignments.put_nowait((bus_id, TripAssignment(trip_id, stops, 10)))
            for _ in range(5):  # let the fleet start each trip before the next arrives
                await asyncio.sleep(0)
        assert started == [("bus-1", "t-1"), ("bus-2", "t-2"), ("bus-1", "t-3")]
        assert cancelled == ["t-1"]
        assert routes == [11, 11, 11]  # two stops, 10 steps: the route came from the assignment
    finally:
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
    assert sorted(cancelled) == ["t-1", "t-2", "t-3"]


def test_the_fleet_signs_in_to_the_broker_when_given_credentials(monkeypatch) -> None:
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        "paho.mqtt.client.Client.username_pw_set",
        lambda self, username, password=None: calls.append((username, password)),
    )

    BusFleet(["bus-1"], "localhost", 1883, 1.0, "simulator", "pw")
    BusFleet(["bus-1"], "localhost", 1883, 1.0)

    assert calls == [("simulator", "pw")]

