from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Application
    app_name: str = "exfo-otdr-service"
    app_env: str = "development"
    debug: bool = True
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"

    # MQTT result publishing
    mqtt_broker: str = "localhost"
    mqtt_port: int = Field(default=1883, ge=1, le=65535)

    # EXFO OTDR device connection & auth
    otdr_base_url: str = "https://192.168.60.104/api"
    otdr_username: str = ""
    otdr_password: SecretStr = SecretStr("")
    otdr_ca_cert_path: Path | None = None
    otdr_ssl_check_hostname: bool = False
    otdr_serial_number: str = ""
    otdr_default_port: int = Field(default=1, ge=1)
    otdr_max_ports: int = Field(default=64, ge=1)

    # HTTP, polling & state timeouts
    otdr_http_timeout_s: float = Field(default=10.0, gt=0)
    otdr_token_refresh_buffer_s: float = Field(default=60.0, ge=0)
    otdr_poll_interval_s: float = Field(default=1.0, gt=0)
    otdr_pending_timeout_s: float = Field(default=30.0, gt=0)
    otdr_deadline_grace_s: float = Field(default=10.0, ge=0)
    otdr_result_fetch_max_attempts: int = Field(default=5, ge=1)

    # Storage (SQLite)
    sqlite_db_path: Path = Path("data/otdr.db")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("otdr_base_url")
    @classmethod
    def strip_trailing_slash(cls, v: str) -> str:
        return v.rstrip("/")

    @field_validator("otdr_ca_cert_path", mode="before")
    @classmethod
    def empty_path_to_none(cls, v: Any) -> Any:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @model_validator(mode="after")
    def validate_constraints(self) -> "Settings":
        if self.otdr_default_port > self.otdr_max_ports:
            raise ValueError("otdr_default_port must be <= otdr_max_ports")
        if self.otdr_pending_timeout_s <= self.otdr_http_timeout_s:
            raise ValueError("otdr_pending_timeout_s must be > otdr_http_timeout_s")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
