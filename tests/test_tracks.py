"""Every shipped GPX track, replayed through the real trip rules."""
import pytest

from app.domain.geo import distance_m, fences_overlap, within_fence
from app.domain.status import StudentStatus
from app.domain.trips import apply_location, build_trip, plan_trip
from app.seed import ROUTES, STUDENTS
from app.simulation.tracks import load_tracks, route_fixes, serves


@pytest.mark.parametrize("route", ROUTES, ids=lambda route: route.id)
def test_a_track_takes_every_student_from_their_stop_to_school(route) -> None:
    assert not fences_overlap([stop.location for stop in route.stops])  # the API's own rule
    plan = plan_trip("bus", route, [s for s in STUDENTS if s.route_id == route.id])
    fixes = route_fixes(plan.stops, steps_per_segment=2)
    assert tuple(fixes) in load_tracks()  # a recorded track, not straight lines

    trip = build_trip("trip", plan.definitions, "bus", route.id)
    next_stop, boarded_at = 0, {}
    for fix in fixes:
        _, next_stop = apply_location(trip, plan.stops, next_stop, fix)
        for student_id, student in trip["students"].items():
            if student["status"] != StudentStatus.WAITING:
                boarded_at.setdefault(student_id, fix)
        if next_stop == len(plan.stops):
            break

    assert next_stop == len(plan.stops)
    for student in plan.definitions:
        assert within_fence(boarded_at[student["id"]], plan.stops[student["pickup_stop"]])
        assert trip["students"][student["id"]]["status"] == StudentStatus.DROPPED_OFF


def test_tracks_move_like_a_bus() -> None:
    assert len(load_tracks()) == len(ROUTES)
    for track in load_tracks():
        steps = [distance_m(a, b) for a, b in zip(track, track[1:], strict=False)]
        assert max(steps) < 30  # one fix a second: far inside the 50 m fences


def test_edited_stops_fall_back_to_straight_lines() -> None:
    stops = [{"lat": 0.0, "lon": 0.0}, {"lat": 0.0, "lon": 0.01}]

    assert not any(serves(track, stops) for track in load_tracks())
    assert len(route_fixes(stops, steps_per_segment=10)) == 11
