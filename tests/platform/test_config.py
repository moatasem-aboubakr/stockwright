"""Configuration: environment parsing and production safety refusals (ARCHITECTURE §8)."""

from __future__ import annotations

import base64
import json
import os
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from stockwright.app.config import Settings
from stockwright.app.worker.executors import settings_payload

STRONG_KEY = base64.b64encode(os.urandom(32)).decode()


def production(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "production",
        "database_url": "postgresql://stockwright_api:pw@db:5432/stockwright",
        "app_origin": "https://app.stockwright.example",
        "cookie_secure": True,
        "email_backend": "smtp",
        "secret_encryption_key": STRONG_KEY,
    }
    values.update(overrides)
    return Settings(**values)


def test_safe_production_configuration_is_accepted() -> None:
    settings = production()
    assert settings.is_production
    assert settings.session_cookie_name == "__Host-sw_session"
    assert settings.sqlalchemy_url.drivername == "postgresql+psycopg"


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"secret_encryption_key": None}, "SECRET_ENCRYPTION_KEY is required"),
        ({"secret_encryption_key": base64.b64encode(b"a" * 32).decode()}, "SECRET_ENCRYPTION_KEY is weak"),
        ({"email_backend": "file"}, "outbox"),
        ({"cookie_secure": False}, "COOKIE_SECURE"),
        ({"app_origin": "http://app.stockwright.example"}, "https"),
        ({"database_url": "postgresql://stockwright_owner:pw@db/stockwright"}, "least-privileged"),
        ({"database_url": "postgresql://postgres:pw@db/stockwright"}, "least-privileged"),
        ({"debug": True}, "DEBUG"),
        ({"password_hash_memory_kib": 1024}, "RFC 9106"),
    ],
)
def test_unsafe_production_configuration_is_refused(overrides: dict[str, Any], problem: str) -> None:
    with pytest.raises(ValidationError, match=problem):
        production(**overrides)


def test_development_allows_http_and_outbox_with_plain_cookie_name() -> None:
    settings = Settings(environment="development", app_origin="http://localhost:5173")
    assert settings.session_cookie_name == "sw_session"
    assert settings.encryption_key_is_ephemeral
    assert len(settings.encryption_key) == 32


@pytest.mark.parametrize("key", ["not base64!!", base64.b64encode(b"short").decode()])
def test_malformed_encryption_key_is_refused_in_any_environment(key: str) -> None:
    with pytest.raises(ValidationError, match="SECRET_ENCRYPTION_KEY"):
        Settings(environment="development", secret_encryption_key=key)


def test_url_safe_base64_key_is_accepted() -> None:
    raw = bytes(range(200, 232))
    settings = Settings(secret_encryption_key=base64.urlsafe_b64encode(raw).decode().rstrip("="))
    assert settings.encryption_key == raw


@pytest.mark.parametrize(
    "origin", ["ftp://example.test", "https://example.test/app", "https://example.test?x=1", "example.test"]
)
def test_app_origin_must_be_a_bare_http_origin(origin: str) -> None:
    with pytest.raises(ValidationError, match="APP_ORIGIN"):
        Settings(app_origin=origin)


def test_app_origin_is_normalised() -> None:
    assert Settings(app_origin="HTTPS://App.Example.TEST/").app_origin == "https://app.example.test"


def test_environment_variables_are_read_with_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STOCKWRIGHT_SESSION_IDLE_HOURS", "3")
    monkeypatch.setenv("STOCKWRIGHT_RATE_LIMIT_LOGIN_IP", '{"capacity": 5, "refill_per_second": 0.5}')
    settings = Settings()
    assert settings.session_idle_hours == 3
    assert settings.rate_limit_login_ip.capacity == 5


def test_unsupported_database_driver_is_refused() -> None:
    with pytest.raises(ValidationError, match="unsupported database driver"):
        Settings(database_url="mysql://u:p@h/db")


def test_secrets_are_masked_in_json_unless_revealed_for_worker_children() -> None:
    settings = production(stripe_secret_key=SecretStr("sk_live_x"))
    masked = json.loads(settings.model_dump_json())
    assert masked["stripe_secret_key"] == "**********"
    assert "pw" not in masked["database_url"]
    revealed = Settings.model_validate_json(settings_payload(settings))
    assert revealed.stripe_secret_key is not None
    assert revealed.stripe_secret_key.get_secret_value() == "sk_live_x"
    assert revealed.encryption_key == settings.encryption_key
    assert revealed.database_url.get_secret_value() == settings.database_url.get_secret_value()
