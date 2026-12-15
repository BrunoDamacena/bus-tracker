"""The boarding/drop-off rules are pure functions: no event loop, no fakes."""
from app.domain.events import location_event, status_event
from app.domain.models import StudentDefinition
from app.domain.status import StudentStatus
from app.domain.tokens import hash_token, token_matches
from app.domain.trips import apply_location, build_trip

LOCATION = {"lat": 1.0, "lon": 2.0}


def definition(student_id: str, pickup: int, dropoff: int) -> StudentDefinition:
    return StudentDefinition(
        id=student_id, name=student_id, parent_token_hash=hash_token(student_id),
        pickup_route_index=pickup, dropoff_route_index=dropoff,
    )


def test_waiting_student_sees_nothing_before_pickup() -> None:
    trip = build_trip("t", (definition("a", 5, 10),))

    assert apply_location(trip, 4, LOCATION) == []
    assert trip["students"]["a"]["status"] is StudentStatus.WAITING
    assert trip["current_location"] == LOCATION


def test_boarding_is_emitted_before_the_first_location() -> None:
    trip = build_trip("t", (definition("a", 5, 10),))

    assert apply_location(trip, 5, LOCATION) == [
        ("a", status_event("a", StudentStatus.ON_BUS)),
        ("a", location_event("a", LOCATION)),
    ]


def test_dropoff_sends_the_final_location_then_the_status() -> None:
    trip = build_trip("t", (definition("a", 0, 10),))
    apply_location(trip, 0, LOCATION)

    assert apply_location(trip, 10, LOCATION) == [
        ("a", location_event("a", LOCATION)),
        ("a", status_event("a", StudentStatus.DROPPED_OFF)),
    ]
    assert apply_location(trip, 11, LOCATION) == []


def test_skipped_sequences_still_apply_every_transition_once() -> None:
    trip = build_trip("t", (definition("a", 2, 4),))

    events = [event["type"] for _, event in apply_location(trip, 9, LOCATION)]

    assert events == ["student_status", "student_status"]  # boarded, then dropped off; no GPS
    assert trip["students"]["a"]["status"] is StudentStatus.DROPPED_OFF


def test_token_hashes_are_not_plaintext_and_verify() -> None:
    assert hash_token("secret") != "secret"
    assert token_matches("secret", hash_token("secret"))
    assert not token_matches("other", hash_token("secret"))
