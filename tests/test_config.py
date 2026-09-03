from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_default_and_custom_intervals() -> None:
    assert Settings().simulation_interval_seconds == 1.0
    assert Settings(simulation_interval_seconds=0.01).simulation_interval_seconds == 0.01


def test_dotenv_and_shell_precedence(monkeypatch) -> None:
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    monkeypatch.setattr(
        "app.core.config.dotenv_values",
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
    monkeypatch.setattr("app.core.config.dotenv_values", read_env)
    Settings.from_env()
    assert paths == [Path(__file__).resolve().parents[1] / ".env"]
