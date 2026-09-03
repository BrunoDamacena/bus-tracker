import pytest

from app.mocks.route import MOCK_ROUTE, interpolate_route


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
