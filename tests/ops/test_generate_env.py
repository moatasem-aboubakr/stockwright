"""deploy/generate_env.py: fresh secrets, consistent URLs, least-privilege private files, never a silent
overwrite."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from stockwright.app.config import Settings

from .support import DEPLOY_DIR, load_deploy_module, parse_env

generate_env = load_deploy_module("generate_env")


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    shutil.copy(DEPLOY_DIR / ".env.example", tmp_path / ".env.example")
    shutil.copy(DEPLOY_DIR / ".env.postgres.example", tmp_path / ".env.postgres.example")
    shutil.copy(DEPLOY_DIR / ".env.migrate.example", tmp_path / ".env.migrate.example")
    return tmp_path


OUTPUTS = (".env", ".env.postgres", ".env.migrate")


def run(workdir: Path, *extra: str) -> int:
    code: int = generate_env.main(
        [
            "--env-file",
            str(workdir / ".env"),
            "--postgres-env-file",
            str(workdir / ".env.postgres"),
            "--env-example",
            str(workdir / ".env.example"),
            "--postgres-env-example",
            str(workdir / ".env.postgres.example"),
            "--migrate-env-file",
            str(workdir / ".env.migrate"),
            "--migrate-env-example",
            str(workdir / ".env.migrate.example"),
            *extra,
        ]
    )
    return code


def load_settings(env_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    for key in list(os.environ):
        if key.startswith("STOCKWRIGHT_"):
            monkeypatch.delenv(key)
    for key, value in parse_env(env_path.read_text()).active.items():
        if key.startswith("STOCKWRIGHT_"):
            monkeypatch.setenv(key, value)
    return Settings()


def test_generates_consistent_private_files(workdir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert run(workdir) == 0
    env = parse_env((workdir / ".env").read_text()).active
    privileged = parse_env((workdir / ".env.postgres").read_text()).active
    migrate = parse_env((workdir / ".env.migrate").read_text()).active

    for name in OUTPUTS:
        assert stat.S_IMODE((workdir / name).stat().st_mode) == 0o600

    runtime_url = make_url(env["STOCKWRIGHT_DATABASE_URL"])
    owner_url = make_url(migrate["STOCKWRIGHT_MIGRATION_DATABASE_URL"])
    assert runtime_url.username == "stockwright_api"
    assert runtime_url.password == privileged["STOCKWRIGHT_API_PASSWORD"]
    assert owner_url.username == "stockwright_owner"
    assert owner_url.password == privileged["STOCKWRIGHT_OWNER_PASSWORD"]
    assert (runtime_url.host, runtime_url.port, runtime_url.database) == ("postgres", 5432, "stockwright")
    assert (owner_url.host, owner_url.port, owner_url.database) == ("postgres", 5432, "stockwright")

    secrets = [
        privileged["POSTGRES_PASSWORD"],
        privileged["STOCKWRIGHT_OWNER_PASSWORD"],
        privileged["STOCKWRIGHT_API_PASSWORD"],
        env["STOCKWRIGHT_SECRET_ENCRYPTION_KEY"],
        env["STOCKWRIGHT_METRICS_TOKEN"],
    ]
    assert len(set(secrets)) == len(secrets)
    assert all(len(secret) >= 43 for secret in secrets)
    # Least privilege: each file carries only its own containers' credentials.
    runtime_text = (workdir / ".env").read_text()
    assert privileged["POSTGRES_PASSWORD"] not in runtime_text
    assert privileged["STOCKWRIGHT_OWNER_PASSWORD"] not in runtime_text
    assert set(migrate) == {"STOCKWRIGHT_MIGRATION_DATABASE_URL"}
    migrate_text = (workdir / ".env.migrate").read_text()
    for secret in (
        privileged["POSTGRES_PASSWORD"],
        privileged["STOCKWRIGHT_API_PASSWORD"],
        env["STOCKWRIGHT_SECRET_ENCRYPTION_KEY"],
        env["STOCKWRIGHT_METRICS_TOKEN"],
    ):
        assert secret not in migrate_text
    assert "STOCKWRIGHT_MIGRATION_DATABASE_URL" not in privileged

    settings = load_settings(workdir / ".env", monkeypatch)
    assert settings.environment.value == "development"
    assert settings.metrics_token is not None
    assert len(settings.encryption_key) == 32
    assert not settings.encryption_key_is_ephemeral


def test_the_migrate_env_file_alone_is_a_complete_migrate_configuration(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """compose gives the migrate container deploy/.env.migrate and nothing else (plus the image's ENV), so
    Settings must load from it alone and yield the owner-role URL `stockwright migrate` needs. A setting made
    mandatory later (say a required DATABASE_URL) would break every deployment's migrate step: fail here."""
    assert run(workdir) == 0
    migrate = parse_env((workdir / ".env.migrate").read_text()).active
    for key in list(os.environ):
        if key.startswith("STOCKWRIGHT_"):
            monkeypatch.delenv(key)
    # The file's variables plus the one setting deploy/Dockerfile's ENV adds for `stockwright migrate`.
    for key, value in {**migrate, "STOCKWRIGHT_MIGRATIONS_DIR": "/app/migrations"}.items():
        monkeypatch.setenv(key, value)
    settings = Settings()
    assert settings.migrations_dir == Path("/app/migrations")
    assert settings.migration_database_url is not None
    assert settings.migration_database_url.get_secret_value() == migrate["STOCKWRIGHT_MIGRATION_DATABASE_URL"]
    assert make_url(settings.migration_database_url.get_secret_value()).username == "stockwright_owner"


def test_documentation_lines_survive(workdir: Path) -> None:
    assert run(workdir) == 0
    example = (workdir / ".env.example").read_text().splitlines()
    generated = (workdir / ".env").read_text().splitlines()
    assert len(example) == len(generated)
    changed = [(a, b) for a, b in zip(example, generated, strict=True) if a != b]
    assert {b.split("=", 1)[0] for _, b in changed} == {
        "STOCKWRIGHT_DATABASE_URL",
        "STOCKWRIGHT_SECRET_ENCRYPTION_KEY",
        "STOCKWRIGHT_METRICS_TOKEN",
    }
    for name, filled in ((".env.postgres", 3), (".env.migrate", 1)):
        example = (workdir / f"{name}.example").read_text().splitlines()
        generated = (workdir / name).read_text().splitlines()
        assert len(example) == len(generated)
        assert sum(a != b for a, b in zip(example, generated, strict=True)) == filled, name


def test_https_origin_produces_a_configuration_production_accepts(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert run(workdir, "--origin", "https://Stock.Example.com") == 0
    settings = load_settings(workdir / ".env", monkeypatch)
    assert settings.is_production
    assert settings.app_origin == "https://stock.example.com"
    assert settings.cookie_secure
    assert settings.email_backend == "smtp"
    assert settings.trusted_proxy_count == 2


def test_refuses_to_overwrite_without_force(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(workdir) == 0
    before = tuple((workdir / name).read_text() for name in OUTPUTS)
    assert run(workdir) == 1
    assert "refusing to overwrite" in capsys.readouterr().err
    assert tuple((workdir / name).read_text() for name in OUTPUTS) == before

    assert run(workdir, "--force") == 0
    after = parse_env((workdir / ".env").read_text()).active
    assert (
        after["STOCKWRIGHT_SECRET_ENCRYPTION_KEY"]
        != parse_env(before[0]).active["STOCKWRIGHT_SECRET_ENCRYPTION_KEY"]
    )


@pytest.mark.parametrize("existing", [".env.postgres", ".env.migrate"])
def test_any_one_existing_file_blocks(workdir: Path, existing: str) -> None:
    (workdir / existing).write_text("KEPT=1\n")
    assert run(workdir) == 1
    assert (workdir / existing).read_text() == "KEPT=1\n"
    assert [name for name in OUTPUTS if (workdir / name).exists()] == [existing]


def test_template_without_a_required_line_is_an_error(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    template = workdir / ".env.example"
    template.write_text(
        "\n".join(
            line for line in template.read_text().splitlines() if "STOCKWRIGHT_METRICS_TOKEN=" not in line
        )
    )
    assert run(workdir) == 2
    assert "STOCKWRIGHT_METRICS_TOKEN" in capsys.readouterr().err
    assert not (workdir / ".env").exists()


def test_invalid_origin_is_rejected(workdir: Path) -> None:
    assert run(workdir, "--origin", "https://stock.example.com/app") == 2
    assert run(workdir, "--origin", "ftp://stock.example.com") == 2
    assert not (workdir / ".env").exists()


@pytest.mark.parametrize(
    "origin",
    [
        "https://admin@stock.example.com",
        "https://admin:pw@stock.example.com",
        "https://stock.example.com?next=/",
        "https://stock.example.com#top",
    ],
)
def test_origins_the_application_refuses_are_rejected(
    workdir: Path, origin: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Writing such an origin would yield a deploy/.env every service refuses at start-up (or a silently
    different origin), so the generator must stop before writing anything."""
    monkeypatch.setenv("STOCKWRIGHT_APP_ORIGIN", origin)
    if "@" in origin:
        with pytest.raises(ValueError, match="bare origin"):
            Settings()
    assert run(workdir, "--origin", origin) == 2
    assert not any((workdir / name).exists() for name in OUTPUTS)


def test_template_without_the_migration_url_is_an_error(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (workdir / ".env.migrate.example").write_text("# nothing to fill\n")
    assert run(workdir) == 2
    assert "STOCKWRIGHT_MIGRATION_DATABASE_URL" in capsys.readouterr().err
    assert not any((workdir / name).exists() for name in OUTPUTS)


def test_fill_template_rejects_duplicates() -> None:
    with pytest.raises(generate_env.TemplateError, match="more than once"):
        generate_env.fill_template("A=\n# A=\n", {"A": "1"})
