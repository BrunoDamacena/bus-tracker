"""The boarding/drop-off rules are pure functions: no event loop, no fakes."""
import pytest

from app.domain.buses import parse_trip_assignment, trip_assignment_payload
from app.domain.catalog import Route, Stop, Student
from app.domain.events import location_event, status_event
from app.domain.models import StudentDefinition
from app.domain.status import StudentStatus
from app.domain.tokens import hash_token, token_matches
from app.domain.trips import apply_location, build_trip, plan_trip

# Three stops about 1.1 km apart on the equator.
STOPS = (
    {"lat": 0.0, "lon": 0.00},
    {"lat": 0.0, "lon": 0.01},
    {"lat": 0.0, "lon": 0.02},
)
AT_0, AT_1, AT_2 = STOPS
BETWEEN = {"lat": 0.0, "lon": 0.005}


def definition(student_id: str, pickup: int, dropoff: int) -> StudentDefinition:
    return StudentDefinition(
        id=student_id, name=student_id, parent_token_hash=hash_token(student_id),
        pickup_stop=pickup, dropoff_stop=dropoff,
    )


def test_waiting_student_sees_nothing_before_the_pickup_fence() -> None:
    trip = build_trip("t", (definition("a", 1, 2),), "bus-1", "route-1")

    result = apply_location(trip, STOPS, 0, AT_0)

    assert result.emitted == []
    assert result.next_stop == 1 and not result.completed
    assert trip["students"]["a"]["status"] is StudentStatus.WAITING
    assert trip["current_location"] == AT_0


def test_boarding_is_emitted_before_the_first_location() -> None:
    trip = build_trip("t", (definition("a", 1, 2),), "bus-1", "route-1")

    assert apply_location(trip, STOPS, 0, AT_1).emitted == [
        ("a", status_event("a", StudentStatus.ON_BUS)),
        ("a", location_event("a", AT_1)),
    ]


def test_fix_outside_every_fence_only_delivers_a_location_to_boarded_students() -> None:
    trip = build_trip("t", (definition("a", 0, 2), definition("b", 1, 2)), "bus-1", "route-1")
    result = apply_location(trip, STOPS, 0, AT_0)
    assert [sid for sid, _ in result.emitted if sid == "b"] == []

    result = apply_location(trip, STOPS, result.next_stop, BETWEEN)

    assert result.emitted == [("a", location_event("a", BETWEEN))]
    assert result.next_stop == 1
    assert trip["students"]["b"]["status"] is StudentStatus.WAITING


def test_arriving_at_the_school_sends_the_final_location_then_drops_off() -> None:
    trip = build_trip("t", (definition("a", 0, 2),), "bus-1", "route-1")
    apply_location(trip, STOPS, 0, AT_0)

    result = apply_location(trip, STOPS, 1, AT_2)

    assert result.emitted == [
        ("a", location_event("a", AT_2)),
        ("a", status_event("a", StudentStatus.DROPPED_OFF)),
    ]
    assert result.completed


def test_missing_a_fence_crosses_every_skipped_stop_once() -> None:
    trip = build_trip("t", (definition("a", 1, 2),), "bus-1", "route-1")

    result = apply_location(trip, STOPS, 0, AT_2)  # never saw stops 0 or 1

    assert [event["type"] for _, event in result.emitted] == [
        "student_status", "location", "student_status"
    ]  # boarded, saw the fix, dropped off
    assert trip["students"]["a"]["status"] is StudentStatus.DROPPED_OFF


def test_the_cursor_only_moves_forward_so_jitter_cannot_repeat_a_transition() -> None:
    trip = build_trip("t", (definition("a", 1, 2),), "bus-1", "route-1")
    first = apply_location(trip, STOPS, 0, AT_1)
    assert first.next_stop == 2

    again = apply_location(trip, STOPS, first.next_stop, AT_1)  # back inside the same fence
    behind = apply_location(trip, STOPS, first.next_stop, AT_0)  # an earlier fence

    assert [event["type"] for _, event in again.emitted] == ["location"]
    assert [event["type"] for _, event in behind.emitted] == ["location"]
    assert again.next_stop == behind.next_stop == 2


def test_token_hashes_are_not_plaintext_and_verify() -> None:
    assert hash_token("secret") != "secret"
    assert token_matches("secret", hash_token("secret"))
    assert not token_matches("other", hash_token("secret"))


# --- trip plans and the assignment contract ---

SCHOOL_ROUTE = Route("r", "R", (Stop("A", 1, 1), Stop("B", 2, 2), Stop("School", 3, 3)))


def test_plan_orders_students_by_pickup_and_drops_everyone_at_the_last_stop() -> None:
    students = [
        Student("s2", "Two", "r", 1, "h2"),
        Student("s1", "One", "r", 0, "h1"),
    ]

    plan = plan_trip("bus-1", SCHOOL_ROUTE, students)

    assert [d["id"] for d in plan.definitions] == ["s1", "s2"]
    assert [d["pickup_stop"] for d in plan.definitions] == [0, 1]
    assert {d["dropoff_stop"] for d in plan.definitions} == {2}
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
