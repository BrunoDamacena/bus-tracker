import pytest


@pytest.fixture(autouse=True)
def no_database_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests never reach a database, even if a developer's .env sets DATABASE_URL.

    A shell value outranks .env in Settings.from_env, and an empty value means in-memory.
    Integration tests build their own engine from TEST_DATABASE_URL.
    """
    monkeypatch.setenv("DATABASE_URL", "")
