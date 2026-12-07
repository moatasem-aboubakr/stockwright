"""deploy/.env.example and deploy/.env.postgres.example document every setting and hold no secrets."""

from __future__ import annotations

import base64
import os
import re

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import ArgumentError

from stockwright.app.config import Settings

from .support import DEPLOY_DIR, EnvFile, parse_env

ENV_EXAMPLE = DEPLOY_DIR / ".env.example"
POSTGRES_EXAMPLE = DEPLOY_DIR / ".env.postgres.example"
COMPOSE_FILE = DEPLOY_DIR / "docker-compose.yml"

# Compose interpolation variables that are not application settings.
COMPOSE_VARIABLES = {"STOCKWRIGHT_IMAGE", "STOCKWRIGHT_WEB_IMAGE"}
# Credentials that must never reach the api/worker containers (which load deploy/.env).
PRIVILEGED = {
    "POSTGRES_PASSWORD",
    "STOCKWRIGHT_OWNER_PASSWORD",
    "STOCKWRIGHT_API_PASSWORD",
    "STOCKWRIGHT_MIGRATION_DATABASE_URL",
}
SECRET_SETTINGS = {
    "STOCKWRIGHT_DATABASE_URL",
    "STOCKWRIGHT_SECRET_ENCRYPTION_KEY",
    "STOCKWRIGHT_METRICS_TOKEN",
    "STOCKWRIGHT_SMTP_PASSWORD",
    "STOCKWRIGHT_STRIPE_SECRET_KEY",
    "STOCKWRIGHT_STRIPE_WEBHOOK_SECRET",
}


def setting_names() -> set[str]:
    return {f"STOCKWRIGHT_{name.upper()}" for name in Settings.model_fields}


@pytest.fixture(scope="module")
def env_example() -> EnvFile:
    return parse_env(ENV_EXAMPLE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def postgres_example() -> EnvFile:
    return parse_env(POSTGRES_EXAMPLE.read_text(encoding="utf-8"))


def test_every_setting_is_documented(env_example: EnvFile, postgres_example: EnvFile) -> None:
    documented = env_example.documented | set(postgres_example.active)
    missing = sorted(setting_names() - documented)
    assert not missing, f"settings missing from deploy/.env.example: {missing}"


def test_no_unknown_stockwright_variables(env_example: EnvFile) -> None:
    """A typo such as STOCKWRIGHT_COOKIE_SECUR would be silently ignored by Settings (extra='ignore')."""
    unknown = sorted(
        key
        for key in env_example.documented
        if key.startswith("STOCKWRIGHT_") and key not in setting_names() | COMPOSE_VARIABLES
    )
    assert not unknown, f"not Settings fields: {unknown}"


def test_privileged_credentials_are_only_in_the_postgres_file(
    env_example: EnvFile, postgres_example: EnvFile
) -> None:
    assert not PRIVILEGED & set(env_example.active)
    assert set(postgres_example.active) == PRIVILEGED


def test_examples_contain_no_secret_values(env_example: EnvFile, postgres_example: EnvFile) -> None:
    for key in SECRET_SETTINGS:
        assert env_example.active.get(key, "") == "", f"{key} must be empty in the example"
        assert env_example.commented.get(key, "") == "", f"{key} must be empty in the example"
    assert all(value == "" for value in postgres_example.active.values())
    # No value anywhere looks like a generated secret (32+ characters mixing upper case, lower case, digits).
    token = re.compile(r"(?=.*[A-Z])(?=.*[a-z])(?=.*\d)[A-Za-z0-9+/_=-]{32,}")
    for parsed in (env_example, postgres_example):
        for key, value in {**parsed.commented, **parsed.active}.items():
            assert not token.fullmatch(value), f"{key} looks like a real secret"


def test_required_secrets_fail_closed_when_left_empty(
    env_example: EnvFile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An operator who copies the example without generating secrets gets a refusal, not a weak default."""
    for key in ("STOCKWRIGHT_DATABASE_URL", "STOCKWRIGHT_SECRET_ENCRYPTION_KEY"):
        assert key in env_example.active
        monkeypatch.setenv(key, env_example.active[key])
        # An empty URL is rejected by SQLAlchemy's parser inside the validator (not wrapped by pydantic).
        with pytest.raises((ValidationError, ArgumentError)):
            Settings()
        monkeypatch.delenv(key)


def test_documented_examples_are_valid_settings(
    env_example: EnvFile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uncommenting every documented value (with generated secrets filled in) yields a valid configuration."""
    for key in list(os.environ):
        if key.startswith("STOCKWRIGHT_"):
            monkeypatch.delenv(key)
    values = {**env_example.commented, **env_example.active}
    values |= {
        "STOCKWRIGHT_DATABASE_URL": "postgresql+psycopg://stockwright_api:pw@postgres:5432/stockwright",
        "STOCKWRIGHT_SECRET_ENCRYPTION_KEY": base64.b64encode(os.urandom(32)).decode(),
        "STOCKWRIGHT_METRICS_TOKEN": "token-for-the-test",
    }
    for key, value in values.items():
        if key.startswith("STOCKWRIGHT_") and key not in COMPOSE_VARIABLES and value != "":
            monkeypatch.setenv(key, value)
    settings = Settings()
    assert settings.app_origin == "http://localhost:8080"
    assert settings.trusted_proxy_count == 1
    assert settings.rate_limit_login_ip.capacity == 30
    assert settings.backtest_families == Settings.model_fields["backtest_families"].default


def test_commented_defaults_match_the_code(env_example: EnvFile) -> None:
    """A commented line claims to be the built-in default; check the simple scalar ones really are."""
    defaults = Settings.model_fields
    container_paths = {
        "STOCKWRIGHT_ARTIFACT_DIR",
        "STOCKWRIGHT_EMAIL_OUTBOX_DIR",
        "STOCKWRIGHT_MIGRATIONS_DIR",
    }
    examples_not_defaults = {"STOCKWRIGHT_CHRONOS_MODEL_PATH", "STOCKWRIGHT_DEMO_ENABLED"}
    checked = 0
    for key, documented in env_example.commented.items():
        if key not in setting_names() or key in container_paths | examples_not_defaults or documented == "":
            continue
        default = defaults[key.removeprefix("STOCKWRIGHT_").lower()].default
        if isinstance(default, bool):
            assert documented == str(default).lower(), key
        elif isinstance(default, int | float | str):
            assert type(default)(documented) == default, key
        else:
            continue
        checked += 1
    assert checked >= 40


def test_compose_interpolation_variables_are_documented(env_example: EnvFile) -> None:
    variables = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", COMPOSE_FILE.read_text(encoding="utf-8")))
    undocumented = sorted(variables - env_example.documented)
    assert not undocumented, f"compose variables missing from deploy/.env.example: {undocumented}"
