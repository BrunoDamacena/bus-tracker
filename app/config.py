import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import AnyHttpUrl, BaseModel, Field


class Settings(BaseModel):
    mqtt_host: str = Field(default="localhost", min_length=1)
    mqtt_port: int = Field(default=1883, ge=1, le=65535)
    admin_token: str = Field(default="demo-admin-token", min_length=1)
    # Signs parent access tokens. When unset the API generates a random one per process
    # (tokens then stop working on restart), which is only right for a single-process demo.
    jwt_secret: str | None = Field(default=None, min_length=32)
    access_token_ttl_seconds: int = Field(default=3600, ge=1)
    simulation_interval_seconds: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    telemetry_timeout_seconds: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    websocket_queue_size: int = Field(default=128, ge=1)
    websocket_send_timeout_seconds: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    # When unset, trips are kept in memory only (no persistence).
    database_url: str | None = None
    e2e_base_url: AnyHttpUrl = AnyHttpUrl("http://127.0.0.1:8000")

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "Settings":
        path = env_file if env_file is not None else Path(__file__).resolve().parents[1] / ".env"
        values = {**dotenv_values(path), **os.environ}
        return cls.model_validate({
            name: values[name.upper()]
            for name in cls.model_fields
            if name.upper() in values
        })
