from pathlib import Path
import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_settings_defaults() -> None:
    s = Settings(_env_file=None)
    assert s.otdr_base_url == "https://192.168.60.104/api"
    assert s.mqtt_broker == "localhost"
    assert s.mqtt_port == 1883
    assert s.otdr_default_port == 1
    assert s.otdr_max_ports == 64
    assert s.otdr_ca_cert_path is None
    assert s.otdr_result_fetch_max_attempts == 5
    assert s.sqlite_db_path == Path("data/otdr.db")


def test_settings_strips_trailing_slash_and_empty_ca_path() -> None:
    s = Settings(
        _env_file=None,
        otdr_base_url="https://192.168.60.104/api/",
        otdr_ca_cert_path="   ",
    )
    assert s.otdr_base_url == "https://192.168.60.104/api"
    assert s.otdr_ca_cert_path is None


def test_settings_rejects_default_port_above_max() -> None:
    with pytest.raises(ValidationError, match="otdr_default_port"):
        Settings(_env_file=None, otdr_default_port=65, otdr_max_ports=64)


def test_settings_rejects_pending_timeout_lte_http_timeout() -> None:
    with pytest.raises(ValidationError, match="otdr_pending_timeout_s"):
        Settings(_env_file=None, otdr_http_timeout_s=15.0, otdr_pending_timeout_s=15.0)


def test_settings_reads_mqtt_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MQTT_BROKER", "192.168.1.20")
    monkeypatch.setenv("MQTT_PORT", "1884")

    s = Settings(_env_file=None)

    assert s.mqtt_broker == "192.168.1.20"
    assert s.mqtt_port == 1884
