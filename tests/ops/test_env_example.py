"""deploy/.env.example, .env.postgres.example and .env.migrate.example document every setting, hold no secrets
and give each container only the credentials it needs."""

from __future__ import annotations

import base64
import json
import math
import os
import re
from collections import Counter

import pytest
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import ArgumentError

from stockwright.app.config import Settings

from .support import DEPLOY_DIR, EnvFile, parse_env

ENV_EXAMPLE = DEPLOY_DIR / ".env.example"
POSTGRES_EXAMPLE = DEPLOY_DIR / ".env.postgres.example"
MIGRATE_EXAMPLE = DEPLOY_DIR / ".env.migrate.example"
COMPOSE_FILE = DEPLOY_DIR / "docker-compose.yml"

# Compose interpolation variables that are not application settings.
COMPOSE_VARIABLES = {"STOCKWRIGHT_IMAGE", "STOCKWRIGHT_WEB_IMAGE"}
MIGRATION_URL = "STOCKWRIGHT_MIGRATION_DATABASE_URL"
# deploy/.env.postgres: postgres (entrypoint + init.sh) and the backup/restore jobs.
POSTGRES_CREDENTIALS = {"POSTGRES_PASSWORD", "STOCKWRIGHT_OWNER_PASSWORD", "STOCKWRIGHT_API_PASSWORD"}
# deploy/.env.migrate: the migrate container, which receives nothing else.
MIGRATE_CREDENTIALS = {MIGRATION_URL}
# Credentials that must never reach the api/worker/seed-demo containers (which load deploy/.env).
PRIVILEGED = POSTGRES_CREDENTIALS | MIGRATE_CREDENTIALS
SECRET_SETTINGS = {
    "STOCKWRIGHT_DATABASE_URL",
    "STOCKWRIGHT_SECRET_ENCRYPTION_KEY",
    "STOCKWRIGHT_METRICS_TOKEN",
    "STOCKWRIGHT_SMTP_PASSWORD",
    "STOCKWRIGHT_STRIPE_SECRET_KEY",
    "STOCKWRIGHT_STRIPE_WEBHOOK_SECRET",
}


def setting_names() -> set[str]:
    """Environment variable names of every Settings field (env_prefix + upper-cased field name)."""
    prefix = Settings.model_config.get("env_prefix", "")
    return {f"{prefix}{name}".upper() for name in Settings.model_fields}


def undocumented(env_example: EnvFile, migrate_example: EnvFile) -> list[str]:
    """Settings fields without a line in deploy/.env.example (the migration URL: in .env.migrate.example)."""
    documented = env_example.documented | (set(migrate_example.active) & MIGRATE_CREDENTIALS)
    return sorted(setting_names() - documented)


@pytest.fixture(scope="module")
def env_example() -> EnvFile:
    return parse_env(ENV_EXAMPLE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def postgres_example() -> EnvFile:
    return parse_env(POSTGRES_EXAMPLE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def migrate_example() -> EnvFile:
    return parse_env(MIGRATE_EXAMPLE.read_text(encoding="utf-8"))


def test_settings_are_enumerated_from_the_model() -> None:
    """The names are derived from Settings.model_fields, so they are only right while no field has an alias
    and the prefix is the documented one; and a broken import or parser must not make the check vacuous."""
    assert Settings.model_config.get("env_prefix") == "STOCKWRIGHT_"
    aliased = [
        name
        for name, field in Settings.model_fields.items()
        if field.alias is not None or field.validation_alias is not None
    ]
    assert not aliased, f"aliased settings need explicit handling here: {aliased}"
    assert len(setting_names()) == len(Settings.model_fields) >= 80


def test_every_setting_is_documented(env_example: EnvFile, migrate_example: EnvFile) -> None:
    missing = undocumented(env_example, migrate_example)
    assert not missing, (
        f"settings missing from deploy/.env.example: {missing}. Add each one, commented with its default "
        "(`# STOCKWRIGHT_X=<default>`) and a line saying what it does."
    )


def test_the_completeness_check_notices_any_removed_setting(
    env_example: EnvFile, migrate_example: EnvFile
) -> None:
    """Self-test: deleting the line of any one setting from the example makes the check fail for it."""
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    for name in sorted(setting_names() - MIGRATE_CREDENTIALS):
        pattern = re.compile(rf"^\s*(#\s*)?{name}=")
        without = parse_env("\n".join(line for line in lines if not pattern.match(line)))
        assert undocumented(without, migrate_example) == [name], name
    assert undocumented(env_example, parse_env("")) == [MIGRATION_URL]


def test_every_variable_is_documented_exactly_once() -> None:
    """Two lines for one key (say an active one far below a commented default) leave the effective value to
    whichever compose reads last; generate_env.py also refuses to fill such a template."""
    assignment = re.compile(r"^\s*(?:#\s*)?([A-Z][A-Z0-9_]*)=", re.M)
    keys: Counter[str] = Counter()
    for path in (ENV_EXAMPLE, POSTGRES_EXAMPLE, MIGRATE_EXAMPLE):
        keys.update(assignment.findall(path.read_text(encoding="utf-8")))
    duplicated = sorted(key for key, count in keys.items() if count > 1)
    assert not duplicated, f"documented more than once across the examples: {duplicated}"


def test_every_documented_setting_has_an_explanation() -> None:
    """Each setting line is preceded, within its block, by at least one comment line that is not an assignment
    (the block's own explanation or the section heading)."""
    names = setting_names() | COMPOSE_VARIABLES
    assignment = re.compile(r"^(#\s*)?([A-Z][A-Z0-9_]*)=")
    unexplained: list[str] = []
    explained = False
    for raw in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            explained = False
            continue
        match = assignment.match(line)
        if match is None:
            explained = explained or line.startswith("#")
            continue
        if match[2] in names and not explained:
            unexplained.append(match[2])
    assert not unexplained, f"settings without an explaining comment: {unexplained}"


def test_no_unknown_stockwright_variables(env_example: EnvFile) -> None:
    """A typo such as STOCKWRIGHT_COOKIE_SECUR would be silently ignored by Settings (extra='ignore')."""
    unknown = sorted(
        key
        for key in env_example.documented
        if key.startswith("STOCKWRIGHT_") and key not in setting_names() | COMPOSE_VARIABLES
    )
    assert not unknown, f"not Settings fields: {unknown}"


def test_each_example_holds_only_its_containers_credentials(
    env_example: EnvFile, postgres_example: EnvFile, migrate_example: EnvFile
) -> None:
    assert not PRIVILEGED & set(env_example.active)
    assert set(postgres_example.documented) == POSTGRES_CREDENTIALS
    # The migrate container receives only this file: the owner-role URL and nothing else.
    assert set(migrate_example.documented) == MIGRATE_CREDENTIALS


def test_examples_contain_no_secret_values(
    env_example: EnvFile, postgres_example: EnvFile, migrate_example: EnvFile
) -> None:
    for key in SECRET_SETTINGS:
        assert env_example.active.get(key, "") == "", f"{key} must be empty in the example"
        assert env_example.commented.get(key, "") == "", f"{key} must be empty in the example"
    assert all(value == "" for value in postgres_example.active.values())
    assert all(value == "" for value in migrate_example.active.values())
    # No value anywhere looks like a generated secret (32+ characters mixing upper case, lower case, digits).
    token = re.compile(r"(?=.*[A-Z])(?=.*[a-z])(?=.*\d)[A-Za-z0-9+/_=-]{32,}")
    for parsed in (env_example, postgres_example, migrate_example):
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


def _same(documented: object, default: object) -> bool:
    if isinstance(default, bool):
        return documented == str(default).lower()
    if isinstance(default, int | float | str):
        return type(default)(str(documented)) == default
    if isinstance(default, BaseModel):
        return set(json.loads(str(documented))) == set(default.model_dump()) and all(
            math.isclose(json.loads(str(documented))[key], value, rel_tol=1e-9, abs_tol=5e-7)
            for key, value in default.model_dump().items()
        )
    if isinstance(default, tuple):
        return tuple(json.loads(str(documented))) == default
    raise AssertionError(f"no comparison for {type(default).__name__}")


def test_commented_defaults_match_the_code(env_example: EnvFile) -> None:
    """A commented line claims to be the built-in default; check that it is, for scalars, JSON lists and
    rate-limit objects alike (rates are written rounded to 6 decimals)."""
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
        assert _same(documented, default), f"{key}: documented {documented!r}, code default {default!r}"
        checked += 1
    assert checked >= 60


def test_compose_interpolation_variables_are_documented(env_example: EnvFile) -> None:
    variables = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", COMPOSE_FILE.read_text(encoding="utf-8")))
    undocumented = sorted(variables - env_example.documented)
    assert not undocumented, f"compose variables missing from deploy/.env.example: {undocumented}"


def test_architecture_configuration_section_names_every_setting() -> None:
    """ARCHITECTURE §8 lists the setting groups; a new field must be placed in one of them."""
    text = (DEPLOY_DIR.parent / "docs" / "architecture" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    section = text[text.index("## 8. Configuration") : text.index("## 9. ")]
    named = set(re.findall(r"`([A-Z][A-Z0-9_]+)`", section))
    missing = sorted(
        name.removeprefix("STOCKWRIGHT_")
        for name in setting_names()
        if name.removeprefix("STOCKWRIGHT_") not in named
    )
    assert not missing, f"ARCHITECTURE §8 does not name: {missing}"
