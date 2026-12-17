import pytest
from fastapi.testclient import TestClient

import app.api.routes as routes
import app.main as application
from app.api.rate_limit import LoginLimiter, TooManyAttempts
from app.config import Settings
from tests.support import DEMO_PASSWORD
from tests.test_application import StubMQTT


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


def limiter(clock: Clock, **kwargs) -> LoginLimiter:
    return LoginLimiter(max_per_account=2, max_per_address=3, window_seconds=60, clock=clock, **kwargs)


def test_failures_block_until_the_window_passes() -> None:
    clock = Clock()
    attempts = limiter(clock)
    attempts.start("ip", "a@x.com")
    clock.now += 10
    attempts.start("ip", "A@x.com ")  # the same account, however it is typed

    with pytest.raises(TooManyAttempts) as blocked:
        attempts.start("ip", "a@x.com")
    assert blocked.value.retry_after == 50

    attempts.start("other-ip", "a@x.com")  # nobody else is locked out of that account
    attempts.start("ip", "b@x.com")        # third failure from this address...
    with pytest.raises(TooManyAttempts):
        attempts.start("ip", "c@x.com")    # ...which now blocks every account from it
    clock.now += 50                        # the first failure ages out
    attempts.start("ip", "c@x.com")


def test_successful_logins_are_not_counted() -> None:
    attempts = limiter(Clock())
    for _ in range(20):
        attempts.succeeded(attempts.start("ip", "a@x.com"))
    assert len(attempts) == 0


def test_memory_is_bounded() -> None:
    attempts = limiter(Clock(), max_keys=10)
    for n in range(100):
        attempts.start(f"ip-{n}", "a@x.com")
    assert len(attempts) == 10


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(application, "MQTTService", StubMQTT)
    settings = Settings(login_attempts_per_account=2, login_attempts_per_address=4)
    with TestClient(application.create_app(settings)) as test_client:
        yield test_client


def sign_in(client: TestClient, email: str, password: str = "wrong-password"):
    return client.post("/auth/login", json={"email": email, "password": password})


@pytest.mark.parametrize("email", ["maria@example.com", "nobody@example.com"])
def test_login_answers_429_without_checking_the_password(client, monkeypatch, email) -> None:
    checked = []
    real = routes.verify_login
    monkeypatch.setattr(routes, "verify_login", lambda *args: checked.append(1) or real(*args))

    assert [sign_in(client, email).status_code for _ in range(2)] == [401, 401]
    blocked = sign_in(client, email, DEMO_PASSWORD)

    assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) > 0
    assert len(checked) == 2
    assert sign_in(client, "carlos@example.com", DEMO_PASSWORD).status_code == 200


def test_login_sheds_load_when_too_many_password_checks_are_running(client, monkeypatch) -> None:
    monkeypatch.setattr(routes, "MAX_CONCURRENT_PASSWORD_CHECKS", 0)

    busy = sign_in(client, "maria@example.com", DEMO_PASSWORD)

    assert busy.status_code == 503 and busy.headers["retry-after"] == "1"
