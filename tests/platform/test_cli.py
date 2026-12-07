"""The ``stockwright`` command line."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import psycopg
import pytest
from platform_support import PASSWORD, unique_email

from stockwright import cli

if TYPE_CHECKING:
    from db_support import TestDatabase


@pytest.fixture
def cli_env(monkeypatch: pytest.MonkeyPatch, database: TestDatabase) -> None:
    for name in list(os.environ):
        if name.startswith("STOCKWRIGHT_") and name != "STOCKWRIGHT_TEST_DATABASE_URL":
            monkeypatch.delenv(name)
    monkeypatch.setenv("STOCKWRIGHT_DATABASE_URL", database.app_sqlalchemy_url)
    monkeypatch.setenv("STOCKWRIGHT_PASSWORD_HASH_TIME_COST", "1")
    monkeypatch.setenv("STOCKWRIGHT_PASSWORD_HASH_MEMORY_KIB", "1024")
    monkeypatch.setenv("STOCKWRIGHT_PASSWORD_HASH_PARALLELISM", "1")
    monkeypatch.setenv("STOCKWRIGHT_LOG_JSON", "false")


def test_create_user(
    cli_env: None, monkeypatch: pytest.MonkeyPatch, database: TestDatabase, capsys: pytest.CaptureFixture[str]
) -> None:
    address = unique_email("ops")
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert (
        cli.main(
            [
                "create-user",
                "--email",
                address,
                "--display-name",
                "Ops",
                "--password-stdin",
                "--verified",
                "--platform-admin",
            ]
        )
        == 0
    )
    assert "created user" in capsys.readouterr().out
    with psycopg.connect(database.owner_url) as conn:
        row = conn.execute(
            "SELECT email_verified_at IS NOT NULL, is_platform_admin, password_hash LIKE '$argon2id$%%' "
            "FROM users WHERE email = %s",
            (address,),
        ).fetchone()
    assert row == (True, True, True)

    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert cli.main(["create-user", "--email", address, "--display-name", "Ops", "--password-stdin"]) == 1
    monkeypatch.setattr("sys.stdin", io.StringIO("password1234\n"))
    assert (
        cli.main(["create-user", "--email", unique_email(), "--display-name", "X", "--password-stdin"]) == 2
    )


def test_migrate_requires_the_owner_url_and_is_idempotent(
    cli_env: None, monkeypatch: pytest.MonkeyPatch, database: TestDatabase
) -> None:
    assert cli.main(["migrate"]) == 2
    monkeypatch.setenv("STOCKWRIGHT_MIGRATION_DATABASE_URL", database.owner_url)
    assert cli.main(["migrate"]) == 0


def test_parser_requires_a_command() -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args([])


def test_configured_handler_modules_add_to_the_platform_handlers() -> None:
    # A fresh interpreter, because this test process has already imported the platform handlers.
    script = (
        "from stockwright.app.worker.registry import load_handler_modules, registered_kinds\n"
        "load_handler_modules(('worker_jobs',))\n"
        "print(','.join(registered_kinds()))\n"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(Path(__file__).parent), *sys.path])}
    result = subprocess.run(  # noqa: S603 - this interpreter running a literal script
        [sys.executable, "-c", script], env=env, capture_output=True, text=True, check=True, timeout=60
    )
    kinds = set(result.stdout.strip().split(","))
    assert {"send_email", "export_org", "delete_org", "test_echo"} <= kinds
