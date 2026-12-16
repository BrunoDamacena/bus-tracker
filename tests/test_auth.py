import base64
import json
import time

import jwt
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import app.main as application
from app.api.auth import InvalidToken, TokenService
from app.config import Settings
from app.domain.passwords import hash_password, verify_password
from tests.support import DEMO_PASSWORD, TEST_SECRET, login
from tests.test_application import ADMIN_HEADERS, StubMQTT

MARIA = "maria@example.com"  # guardian-1: student-1 (Ana) and student-2 (Bruno)


# --- passwords and tokens (pure) ---

def test_password_hashes_are_salted_self_describing_and_verify() -> None:
    first, second = hash_password("correct horse"), hash_password("correct horse")

    assert first != second and first.startswith("scrypt$")
    assert verify_password("correct horse", first)
    assert not verify_password("wrong", first)


@pytest.mark.parametrize("stored", ["", "plain", "scrypt$1$2", "bcrypt$1$1$1$a$b", "scrypt$x$1$1$!$!"])
def test_malformed_stored_hashes_never_verify(stored) -> None:
    assert not verify_password("anything", stored)


def make_tokens(age: float = 0.0, ttl: int = 60, secret: str = TEST_SECRET) -> TokenService:
    """A service whose clock runs ``age`` seconds behind (PyJWT checks ``exp`` against real time)."""
    return TokenService(secret, ttl, clock=lambda: time.time() - age)


def test_a_token_round_trips_and_reports_its_remaining_life() -> None:
    tokens = make_tokens()

    claims = tokens.verify(tokens.issue("guardian-1"))

    assert claims.guardian_id == "guardian-1"
    assert tokens.seconds_left(claims) == pytest.approx(60, abs=2)


def test_expired_tokens_are_rejected() -> None:
    issued = make_tokens(age=3600).issue("guardian-1")  # issued an hour ago, valid for a minute

    with pytest.raises(InvalidToken):
        make_tokens().verify(issued)


def test_tokens_signed_with_another_secret_are_rejected() -> None:
    forged = make_tokens(secret="another-secret-another-secret-123!").issue("guardian-1")

    with pytest.raises(InvalidToken):
        make_tokens().verify(forged)


def test_unsigned_alg_none_tokens_are_rejected() -> None:
    def part(value: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

    unsigned = f"{part({'alg': 'none', 'typ': 'JWT'})}.{part({'sub': 'guardian-1', 'iat': 1, 'exp': 2_000_000_000})}."

    with pytest.raises(InvalidToken):
        make_tokens().verify(unsigned)


@pytest.mark.parametrize("missing", ["exp", "iat", "sub"])
def test_tokens_must_carry_the_required_claims(missing) -> None:
    claims = {"sub": "guardian-1", "iat": 999_999, "exp": 2_000_000_000}
    del claims[missing]

    with pytest.raises(InvalidToken):
        make_tokens().verify(jwt.encode(claims, TEST_SECRET, algorithm="HS256"))


@pytest.mark.parametrize("garbage", ["", "not-a-jwt", "a.b.c"])
def test_garbage_is_rejected(garbage) -> None:
    with pytest.raises(InvalidToken):
        make_tokens().verify(garbage)


# --- the API ---

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(application, "MQTTService", StubMQTT)
    settings = Settings(jwt_secret=TEST_SECRET)
    with TestClient(application.create_app(settings)) as test_client:
        yield test_client


def start_trip(client) -> str:
    created = client.post("/trips", headers=ADMIN_HEADERS, json={"bus_id": "bus-1"})
    assert created.status_code == 201
    return created.json()["id"]


def test_login_returns_a_bearer_token(client) -> None:
    response = client.post("/auth/login", json={"email": MARIA, "password": DEMO_PASSWORD})

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer" and body["expires_in"] == 3600
    assert TokenService(TEST_SECRET, 3600).verify(body["access_token"]).guardian_id == "guardian-1"


def test_email_is_case_insensitive(client) -> None:
    assert login(client, "  Maria@EXAMPLE.com ")


def test_wrong_password_and_unknown_email_are_indistinguishable(client) -> None:
    wrong = client.post("/auth/login", json={"email": MARIA, "password": "nope-nope"})
    unknown = client.post("/auth/login", json={"email": "ghost@example.com", "password": "nope-nope"})

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.headers["www-authenticate"] == "Bearer"


def test_parent_endpoints_need_a_valid_bearer_token(client) -> None:
    trip_id = start_trip(client)
    path = f"/trips/{trip_id}/students/student-1"

    assert client.get(path).status_code == 401
    assert client.get(path, headers={"Authorization": "Bearer garbage"}).status_code == 401
    assert client.get(path, headers={"X-Parent-Token": "ana-parent-token"}).status_code == 401
    assert client.get("/me/students").status_code == 401
    assert client.get(path).headers["www-authenticate"] == "Bearer"


def test_an_expired_token_is_a_401(client) -> None:
    trip_id = start_trip(client)
    stale = TokenService(TEST_SECRET, 60, clock=lambda: time.time() - 3600).issue("guardian-1")

    response = client.get(f"/trips/{trip_id}/students/student-1",
                          headers={"Authorization": f"Bearer {stale}"})

    assert response.status_code == 401


def test_a_guardian_reads_only_their_own_children(client) -> None:
    trip_id = start_trip(client)
    maria = login(client)

    assert client.get(f"/trips/{trip_id}/students/student-1", headers=maria).json()["id"] == "student-1"
    assert client.get(f"/trips/{trip_id}/students/student-2", headers=maria).status_code == 200
    assert client.get(f"/trips/{trip_id}/students/student-3", headers=maria).status_code == 403


def test_guardians_sharing_a_child_both_see_them(client) -> None:
    trip_id = start_trip(client)
    for email in ("carlos@example.com", "paula@example.com"):  # both guardians of Diego
        headers = login(client, email)
        assert client.get(f"/trips/{trip_id}/students/student-4", headers=headers).status_code == 200


def test_an_unlinked_guardian_learns_nothing_about_a_trip(client) -> None:
    maria = login(client)

    # 403 whether or not the trip exists: probing trip ids reveals nothing.
    assert client.get("/trips/missing/students/student-3", headers=maria).status_code == 403
    assert client.get("/trips/missing/students/student-1", headers=maria).status_code == 404


def test_unlinking_takes_effect_on_the_next_request(client) -> None:
    trip_id = start_trip(client)
    maria = login(client)
    path = f"/trips/{trip_id}/students/student-1"
    assert client.get(path, headers=maria).status_code == 200

    assert client.delete("/guardians/guardian-1/students/student-1", headers=ADMIN_HEADERS).status_code == 204

    assert client.get(path, headers=maria).status_code == 403  # same still-valid token


def test_deleting_a_guardian_invalidates_their_tokens(client) -> None:
    maria = login(client)
    assert client.get("/me/students", headers=maria).status_code == 200

    assert client.delete("/guardians/guardian-1", headers=ADMIN_HEADERS).status_code == 204

    assert client.get("/me/students", headers=maria).status_code == 401
    assert client.post("/auth/login", json={"email": MARIA, "password": DEMO_PASSWORD}).status_code == 401


def test_me_lists_children_and_the_trip_to_follow(client) -> None:
    maria = login(client)
    before = client.get("/me/students", headers=maria).json()
    assert [c["id"] for c in before] == ["student-1", "student-2"]
    assert all(c["active_trip_id"] is None for c in before)

    trip_id = start_trip(client)

    after = client.get("/me/students", headers=maria).json()
    assert {c["active_trip_id"] for c in after} == {trip_id}
    assert set(after[0]) == {"id", "name", "route_id", "pickup_stop", "active_trip_id"}


def test_students_on_another_route_have_their_own_trip(client) -> None:
    start_trip(client)  # route-1 only
    fernanda = login(client, "fernanda@example.com")

    assert {c["active_trip_id"] for c in client.get("/me/students", headers=fernanda).json()} == {None}


# --- WebSockets ---

def socket_path(trip_id: str, student: str = "student-1") -> str:
    return f"/trips/{trip_id}/students/{student}/location"


def test_websocket_accepts_a_token_in_the_query_or_the_header(client) -> None:
    trip_id = start_trip(client)
    token = login(client)["Authorization"].removeprefix("Bearer ")

    with client.websocket_connect(f"{socket_path(trip_id)}?access_token={token}") as websocket:
        assert websocket.receive_json()["status"] == "WAITING"
    with client.websocket_connect(
        socket_path(trip_id), headers={"Authorization": f"Bearer {token}"}
    ) as websocket:
        assert websocket.receive_json()["status"] == "WAITING"


@pytest.mark.parametrize("suffix", ["", "?access_token=garbage", "?parent_token=ana-parent-token"])
def test_websocket_rejects_missing_or_bad_tokens(client, suffix) -> None:
    trip_id = start_trip(client)

    with pytest.raises(WebSocketDisconnect) as error, client.websocket_connect(
        socket_path(trip_id) + suffix
    ):
        pass
    assert error.value.code == 1008


def test_websocket_rejects_someone_elses_child(client) -> None:
    trip_id = start_trip(client)
    token = login(client)["Authorization"].removeprefix("Bearer ")

    with pytest.raises(WebSocketDisconnect) as error, client.websocket_connect(
        f"{socket_path(trip_id, 'student-3')}?access_token={token}"
    ):
        pass
    assert error.value.code == 1008


def test_websocket_closes_when_the_token_expires(monkeypatch) -> None:
    monkeypatch.setattr(application, "MQTTService", StubMQTT)
    settings = Settings(jwt_secret=TEST_SECRET, access_token_ttl_seconds=1)
    with TestClient(application.create_app(settings)) as client:
        trip_id = start_trip(client)
        token = login(client)["Authorization"].removeprefix("Bearer ")
        with client.websocket_connect(f"{socket_path(trip_id)}?access_token={token}") as websocket:
            assert websocket.receive_json()["status"] == "WAITING"
            with pytest.raises(WebSocketDisconnect) as error:
                websocket.receive_json()
        assert error.value.code == 1008


# --- admin: guardians ---

def guardian(**overrides) -> dict:
    return {"id": "g-new", "name": "New", "email": "new@example.com", "password": "long-enough",
            "student_ids": ["student-1"], **overrides}


def test_guardian_validation_and_conflicts(client) -> None:
    post = lambda body: client.post("/guardians", headers=ADMIN_HEADERS, json=body)  # noqa: E731

    assert post(guardian()).status_code == 201
    assert post(guardian()).status_code == 409                                  # same id
    assert post(guardian(id="g-other", email="NEW@example.com")).status_code == 409  # same email
    assert post(guardian(id="g-x", email="x@example.com", student_ids=["nope"])).status_code == 422
    assert post(guardian(id="g-y", email="y@example.com", password="short")).status_code == 422
    assert post(guardian(id="g-z", email="not-an-email")).status_code == 422
    assert post(guardian(id="g-w", email="w@example.com", password="p" * 129)).status_code == 422


def test_guardian_endpoints_require_the_admin_token(client) -> None:
    assert client.get("/guardians").status_code == 422
    assert client.get("/guardians", headers={"X-Admin-Token": "wrong"}).status_code == 403
    maria = login(client)
    assert client.get("/guardians", headers=maria).status_code == 422  # a parent is not an admin


def test_a_new_guardian_can_sign_in_and_links_can_change(client) -> None:
    assert client.post("/guardians", headers=ADMIN_HEADERS, json=guardian()).status_code == 201
    new = login(client, "new@example.com", "long-enough")
    assert [c["id"] for c in client.get("/me/students", headers=new).json()] == ["student-1"]

    linked = client.put("/guardians/g-new/students/student-3", headers=ADMIN_HEADERS)
    assert linked.json()["student_ids"] == ["student-1", "student-3"]
    assert client.put("/guardians/g-new/students/nope", headers=ADMIN_HEADERS).status_code == 422
    assert client.delete("/guardians/g-new/students/student-9", headers=ADMIN_HEADERS).status_code == 404


def test_deleting_a_student_removes_it_from_every_guardian(client) -> None:
    assert client.delete("/students/student-4", headers=ADMIN_HEADERS).status_code == 204

    for guardian_id in ("guardian-2", "guardian-3"):
        assert "student-4" not in client.get(f"/guardians/{guardian_id}", headers=ADMIN_HEADERS).json()["student_ids"]
