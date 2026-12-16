"""The boarding/drop-off rules are pure functions: no event loop, no fakes."""
import pytest

from app.domain.buses import parse_trip_assignment, route_length, trip_assignment_payload
from app.domain.catalog import Route, Stop, Student
from app.domain.events import location_event, status_event
from app.domain.models import StudentDefinition
from app.domain.status import StudentStatus
from app.domain.tokens import hash_token, token_matches
from app.domain.trips import apply_location, build_trip, plan_trip

LOCATION = {"lat": 1.0, "lon": 2.0}


def definition(student_id: str, pickup: int, dropoff: int) -> StudentDefinition:
    return StudentDefinition(
        id=student_id, name=student_id, parent_token_hash=hash_token(student_id),
        pickup_route_index=pickup, dropoff_route_index=dropoff,
    )


def test_waiting_student_sees_nothing_before_pickup() -> None:
    trip = build_trip("t", (definition("a", 5, 10),), "bus-1", "route-1")

    assert apply_location(trip, 4, LOCATION) == []
    assert trip["students"]["a"]["status"] is StudentStatus.WAITING
    assert trip["current_location"] == LOCATION


def test_boarding_is_emitted_before_the_first_location() -> None:
    trip = build_trip("t", (definition("a", 5, 10),), "bus-1", "route-1")

    assert apply_location(trip, 5, LOCATION) == [
        ("a", status_event("a", StudentStatus.ON_BUS)),
        ("a", location_event("a", LOCATION)),
    ]


def test_dropoff_sends_the_final_location_then_the_status() -> None:
    trip = build_trip("t", (definition("a", 0, 10),), "bus-1", "route-1")
    apply_location(trip, 0, LOCATION)

    assert apply_location(trip, 10, LOCATION) == [
        ("a", location_event("a", LOCATION)),
        ("a", status_event("a", StudentStatus.DROPPED_OFF)),
    ]
    assert apply_location(trip, 11, LOCATION) == []


def test_skipped_sequences_still_apply_every_transition_once() -> None:
    trip = build_trip("t", (definition("a", 2, 4),), "bus-1", "route-1")

    events = [event["type"] for _, event in apply_location(trip, 9, LOCATION)]

    assert events == ["student_status", "student_status"]  # boarded, then dropped off; no GPS
    assert trip["students"]["a"]["status"] is StudentStatus.DROPPED_OFF


def test_token_hashes_are_not_plaintext_and_verify() -> None:
    assert hash_token("secret") != "secret"
    assert token_matches("secret", hash_token("secret"))
    assert not token_matches("other", hash_token("secret"))


# --- trip plans and the assignment contract ---

SCHOOL_ROUTE = Route("r", "R", (Stop("A", 1, 1), Stop("B", 2, 2), Stop("School", 3, 3)))


def test_plan_converts_stops_to_route_indexes_and_orders_by_pickup() -> None:
    students = [
        Student("s2", "Two", "r", 1, "h2"),
        Student("s1", "One", "r", 0, "h1"),
    ]

    plan = plan_trip("bus-1", SCHOOL_ROUTE, students)

    assert [d["id"] for d in plan.definitions] == ["s1", "s2"]
    assert [d["pickup_route_index"] for d in plan.definitions] == [0, 300]
    assert {d["dropoff_route_index"] for d in plan.definitions} == {600}
    assert plan.route_length == route_length(3) == 601
    assert plan.stops[-1] == {"lat": 3, "lon": 3}


def test_plan_is_a_snapshot_independent_of_later_catalog_edits() -> None:
    students = [Student("s1", "One", "r", 0, "h1")]
    plan = plan_trip("bus-1", SCHOOL_ROUTE, students)

    students.append(Student("s2", "Two", "r", 0, "h2"))  # an "edit" after planning

    assert [d["id"] for d in plan.definitions] == ["s1"]


def test_assignment_payload_round_trips() -> None:
    stops = ({"lat": -19.9, "lon": -43.9}, {"lat": -19.8, "lon": -43.8})

    parsed = parse_trip_assignment(trip_assignment_payload("t-1", stops).encode())

    assert parsed is not None
    assert (parsed.trip_id, parsed.stops, parsed.steps_per_segment) == ("t-1", stops, 300)


@pytest.mark.parametrize("payload", [
    b"not json", b"\xff\xfe", b"[]", b"{}",
    b'{"trip_id": "", "stops": [{"lat":1,"lon":1},{"lat":2,"lon":2}], "steps_per_segment": 3}',
    b'{"trip_id": "t", "stops": [{"lat":1,"lon":1}], "steps_per_segment": 3}',
    b'{"trip_id": "t", "stops": [{"lat":1,"lon":1},{"lat":99,"lon":2}], "steps_per_segment": 3}',
    b'{"trip_id": "t", "stops": [{"lat":1,"lon":1},{"lat":2,"lon":2}], "steps_per_segment": 0}',
    b'{"trip_id": "t", "stops": [{"lat":1,"lon":1},{"lat":2,"lon":2}], "steps_per_segment": 1.5}',
    b'{"trip_id": "t", "stops": [{"lat":1,"lon":1},{"lat":2,"lon":2}], "steps_per_segment": 99999}',
    b'{"trip_id": "t", "stops": "x", "steps_per_segment": 3}',
])
def test_malformed_assignments_are_rejected(payload) -> None:
    assert parse_trip_assignment(payload) is None
