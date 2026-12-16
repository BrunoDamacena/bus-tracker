import pytest

from app.domain.geo import (
    GEOFENCE_RADIUS_M,
    distance_m,
    fences_overlap,
    first_fence_reached,
    first_fix_within,
    within_fence,
)

ORIGIN = {"lat": 0.0, "lon": 0.0}


def east(metres: float) -> dict[str, float]:
    return {"lat": 0.0, "lon": metres / 111_195}  # ~111.195 km per degree on the equator


def test_distance_matches_known_values() -> None:
    assert distance_m(ORIGIN, ORIGIN) == 0
    assert distance_m(ORIGIN, east(1_000)) == pytest.approx(1_000, rel=0.001)
    assert distance_m({"lat": 0, "lon": 0}, {"lat": 1, "lon": 0}) == pytest.approx(111_195, rel=0.001)


def test_fence_boundary_uses_the_radius() -> None:
    assert within_fence(east(GEOFENCE_RADIUS_M - 1), ORIGIN)
    assert not within_fence(east(GEOFENCE_RADIUS_M + 1), ORIGIN)


def test_first_fix_within_finds_the_first_fix_inside() -> None:
    fixes = [east(500), ORIGIN, east(900), ORIGIN]
    assert first_fix_within(fixes, ORIGIN) == 1
    assert first_fix_within(fixes[:1], ORIGIN) is None


def test_first_fence_reached_starts_at_the_cursor() -> None:
    stops = [ORIGIN, east(1_000), ORIGIN]
    assert first_fence_reached(ORIGIN, stops) == 0
    assert first_fence_reached(ORIGIN, stops, start=1) == 2
    assert first_fence_reached(east(500), stops) is None


def test_overlap_is_checked_between_every_pair_of_stops() -> None:
    far = [ORIGIN, east(1_000), east(2_000)]
    assert not fences_overlap(far)
    # Consecutive stops are fine but the first and third come back to the first.
    loop = [ORIGIN, east(1_000), east(40)]
    assert fences_overlap(loop)
    assert fences_overlap([ORIGIN, east(2 * GEOFENCE_RADIUS_M)])
    assert not fences_overlap([ORIGIN, east(2 * GEOFENCE_RADIUS_M + 5)])
