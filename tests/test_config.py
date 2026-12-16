from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings


def test_default_and_custom_intervals() -> None:
    assert Settings().simulation_interval_seconds == 1.0
    assert Settings(simulation_interval_seconds=0.01).simulation_interval_seconds == 0.01
    assert Settings().telemetry_timeout_seconds == 10


def test_dotenv_and_shell_precedence(monkeypatch) -> None:
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    monkeypatch.setattr(
        "app.config.dotenv_values",
        lambda path: {"MQTT_HOST": "file-broker",
                      "SIMULATION_INTERVAL_SECONDS": "3"},
    )
    monkeypatch.setenv("MQTT_HOST", "shell-broker")
    # File loading is mocked, so no temporary directory is needed.
    settings = Settings.from_env(Path("mock.env"))
    assert settings.mqtt_host == "shell-broker"
    assert settings.simulation_interval_seconds == 3


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "invalid"])
def test_invalid_interval_rejected(value) -> None:
    with pytest.raises(ValidationError):
        Settings(simulation_interval_seconds=value)


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "invalid"])
def test_invalid_telemetry_timeout_rejected(value) -> None:
    with pytest.raises(ValidationError):
        Settings(telemetry_timeout_seconds=value)


def test_timeout_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("TELEMETRY_TIMEOUT_SECONDS", "2.5")
    assert Settings.from_env().telemetry_timeout_seconds == 2.5


@pytest.mark.parametrize("value", [0, -1, "nan", "inf"])
def test_invalid_websocket_timeout_rejected(value):
    with pytest.raises(ValidationError):
        Settings(websocket_send_timeout_seconds=value)


@pytest.mark.parametrize("value", [0, -1, 1.5])
def test_invalid_websocket_queue_size_rejected(value):
    with pytest.raises(ValidationError):
        Settings(websocket_queue_size=value)


def test_websocket_settings_from_environment(monkeypatch):
    monkeypatch.setenv("WEBSOCKET_QUEUE_SIZE", "32")
    monkeypatch.setenv("WEBSOCKET_SEND_TIMEOUT_SECONDS", "0.5")
    settings = Settings.from_env()
    assert settings.websocket_queue_size == 32
    assert settings.websocket_send_timeout_seconds == 0.5


@pytest.mark.parametrize("value", [0, 65536, "invalid"])
def test_invalid_port_rejected(value) -> None:
    with pytest.raises(ValidationError):
        Settings(mqtt_port=value)


def test_e2e_env_file_interval(monkeypatch) -> None:
    monkeypatch.delenv("SIMULATION_INTERVAL_SECONDS", raising=False)
    settings = Settings.from_env(
        Path(__file__).resolve().parents[1] / ".env.e2e.example"
    )
    assert settings.simulation_interval_seconds == 0.01


def test_default_env_path_remains_at_project_root(monkeypatch) -> None:
    paths = []

    def read_env(path):
        paths.append(path)
        return {}

    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    monkeypatch.setattr("app.config.dotenv_values", read_env)
    Settings.from_env()
    assert paths == [Path(__file__).resolve().parents[1] / ".env"]


def test_database_url_is_optional_and_read_from_environment(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert Settings.model_validate({}).database_url is None
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db/x")
    assert Settings.from_env(Path("missing.env")).database_url == "postgresql://u:p@db/x"


def test_mqtt_credentials_must_be_set_together() -> None:
    assert Settings().mqtt_username is None
    assert Settings(mqtt_username="api", mqtt_password="pw").mqtt_username == "api"
    with pytest.raises(ValidationError, match="together"):
        Settings(mqtt_username="api")
    with pytest.raises(ValidationError, match="together"):
        Settings(mqtt_password="pw")

