import json

import pytest

from app.seed import ROUTE_1
from app.simulation.route import interpolate_route
from app.simulation.simulator import simulate_trip

MOCK_ROUTE = [{"lat": stop.lat, "lon": stop.lon} for stop in ROUTE_1.stops]


def test_interpolate_route_has_expected_size_and_endpoints() -> None:
    route = interpolate_route(MOCK_ROUTE, steps_per_segment=10)

    assert len(route) == 41
    assert route[0] == MOCK_ROUTE[0]
    assert route[-1] == MOCK_ROUTE[-1]


def test_interpolate_route_generates_linear_points() -> None:
    route = interpolate_route(MOCK_ROUTE[:2], steps_per_segment=10)

    assert route[1]["lat"] == pytest.approx(-19.95499)
    assert route[1]["lon"] == pytest.approx(-43.91737)


def test_interpolate_route_rejects_non_positive_steps() -> None:
    with pytest.raises(ValueError):
        interpolate_route(MOCK_ROUTE, steps_per_segment=0)


@pytest.mark.asyncio
async def test_simulator_publishes_trip_scoped_monotonic_sequences(monkeypatch):
    async def no_delay(seconds):
        pass

    monkeypatch.setattr("app.simulation.simulator.asyncio.sleep", no_delay)
    published = []
    await simulate_trip(lambda topic, payload: published.append((topic, json.loads(payload))),
                        MOCK_ROUTE, trip_id="trip-test", bus_id="bus-9")
    assert published == [
        ("bus/bus-9/location", {"trip_id": "trip-test", "sequence": index, **location})
        for index, location in enumerate(MOCK_ROUTE)
    ]
