"""deploy/backup: a real dump/restore round trip against throwaway PostgreSQL databases.

PostgreSQL client tools are found in one of two ways:

* ``pg_dump``, ``pg_restore`` and ``psql`` on PATH (major version at least the server's), or
* ``STOCKWRIGHT_TEST_PG_EXEC``: a command prefix that runs them next to the server, e.g.
  ``docker exec -i <postgres container>``. The scripts then connect to ``STOCKWRIGHT_TEST_PG_EXEC_HOSTPORT``
  (default ``127.0.0.1:5432``) as seen from inside that container. CI uses this with the service container.

Without either, the round-trip tests are skipped; the argument-handling tests always run.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import make_url

from db_support import API_PASSWORD, BOOTSTRAP_LOCK_ID, OWNER_PASSWORD, bootstrap_database, drop_database

from .support import DEPLOY_DIR

BACKUP_SH = DEPLOY_DIR / "backup" / "backup.sh"
RESTORE_SH = DEPLOY_DIR / "backup" / "restore.sh"
INIT_SQL = DEPLOY_DIR / "postgres" / "init.sql"
PG_TOOLS = ("pg_dump", "pg_restore", "psql")
STAMP = re.compile(r"^\d{8}T\d{6}Z$")


@dataclass(frozen=True)
class PgClient:
    """How the scripts reach the server: PATH additions and the base URL they must use."""

    bin_dir: Path | None
    script_base_url: str  # superuser URL without a database, as seen by the tools

    def url_for(self, database: str) -> str:
        return make_url(self.script_base_url).set(database=database).render_as_string(hide_password=False)


def run_script(
    script: Path, *args: str, client: PgClient | None = None, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    environment = {
        k: v for k, v in os.environ.items() if not k.startswith(("PG", "STOCKWRIGHT_", "POSTGRES_"))
    }
    if client is not None and client.bin_dir is not None:
        environment["PATH"] = f"{client.bin_dir}{os.pathsep}{environment['PATH']}"
    environment |= env or {}
    return subprocess.run(  # noqa: S603 - fixed script path, test-controlled arguments
        ["bash", str(script), *args],  # noqa: S607 - bash from PATH, as the scripts' shebang does
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=environment,
        timeout=120,
        check=False,
    )


# ----------------------------------------------------------------------------------------------------------
# Script hygiene and argument handling (no database needed)
# ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("script", [BACKUP_SH, RESTORE_SH])
def test_scripts_parse_and_are_executable(script: Path) -> None:
    result = subprocess.run(  # noqa: S603 - fixed arguments
        ["bash", "-n", str(script)],  # noqa: S607 - bash from PATH
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert os.access(script, os.X_OK)
    assert script.read_text().startswith("#!/usr/bin/env bash\n")
    assert "set -Eeuo pipefail" in script.read_text()


@pytest.mark.parametrize("script", [BACKUP_SH, RESTORE_SH])
def test_help_and_unknown_arguments(script: Path) -> None:
    shown = run_script(script, "--help")
    assert shown.returncode == 0
    assert "Usage:" in shown.stdout
    rejected = run_script(script, "--bogus")
    assert rejected.returncode == 1
    assert "unknown" in rejected.stderr


def test_backup_rejects_a_bad_retention_value() -> None:
    result = run_script(BACKUP_SH, "--keep-days", "two weeks")
    assert result.returncode == 1
    assert "non-negative integer" in result.stderr


def test_restore_requires_a_complete_backup(tmp_path: Path) -> None:
    missing = run_script(RESTORE_SH)
    assert missing.returncode == 1
    assert "BACKUP_DIR is required" in missing.stderr
    absent = run_script(RESTORE_SH, str(tmp_path / "nope"))
    assert absent.returncode == 1
    assert "does not exist" in absent.stderr
    (tmp_path / "database.dump").write_bytes(b"x")
    incomplete = run_script(RESTORE_SH, str(tmp_path))
    assert incomplete.returncode == 1
    assert "missing MANIFEST" in incomplete.stderr


# ----------------------------------------------------------------------------------------------------------
# Round trip against PostgreSQL
# ----------------------------------------------------------------------------------------------------------
def _server_major(admin_url: str) -> int:
    with psycopg.connect(admin_url, connect_timeout=3) as conn:
        return int(conn.info.server_version // 10000)


@pytest.fixture(scope="module")
def pg_client(admin_url: str, tmp_path_factory: pytest.TempPathFactory) -> PgClient:
    prefix = os.environ.get("STOCKWRIGHT_TEST_PG_EXEC")
    if prefix:
        bin_dir = tmp_path_factory.mktemp("pg-shims")
        words = shlex.split(prefix)
        for tool in PG_TOOLS:
            shim = bin_dir / tool
            shim.write_text(f'#!/bin/sh\nexec {shlex.join(words)} {tool} "$@"\n')
            shim.chmod(0o755)
        hostport = os.environ.get("STOCKWRIGHT_TEST_PG_EXEC_HOSTPORT", "127.0.0.1:5432")
        host, _, port = hostport.rpartition(":")
        base = make_url(admin_url).set(host=host, port=int(port), database=None)
        return PgClient(bin_dir=bin_dir, script_base_url=base.render_as_string(hide_password=False))
    if all(shutil.which(tool) for tool in PG_TOOLS):
        version = subprocess.run(
            ["pg_dump", "--version"],  # noqa: S607 - the tool on PATH is exactly what is being probed
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        major = int(re.search(r"(\d+)(?:\.\d+)?", version.split(")")[-1])[1])  # type: ignore[index]
        if major < _server_major(admin_url):
            pytest.skip(f"pg_dump {major} is older than the server; set STOCKWRIGHT_TEST_PG_EXEC")
        base = make_url(admin_url).set(database=None).render_as_string(hide_password=False)
        return PgClient(bin_dir=None, script_base_url=base)
    pytest.skip("PostgreSQL client tools unavailable: install them or set STOCKWRIGHT_TEST_PG_EXEC")


def _admin_for(admin_url: str, database: str) -> str:
    return make_url(admin_url).set(database=database).render_as_string(hide_password=False)


def _create_roles_only_database(admin_url: str, name: str) -> None:
    """An empty database prepared exactly as the restore procedure requires: init.sql run, no migrations."""

    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        admin.execute("SELECT pg_advisory_lock(%s)", (BOOTSTRAP_LOCK_ID,))
        try:
            with psycopg.connect(_admin_for(admin_url, name), autocommit=True) as conn:
                conn.execute("SELECT set_config('stockwright.owner_password', %s, false)", (OWNER_PASSWORD,))
                conn.execute("SELECT set_config('stockwright.api_password', %s, false)", (API_PASSWORD,))
                conn.execute(INIT_SQL.read_text())
        finally:
            admin.execute("SELECT pg_advisory_unlock(%s)", (BOOTSTRAP_LOCK_ID,))


@dataclass(frozen=True)
class Databases:
    source: str
    target: str


@pytest.fixture
def databases(admin_url: str) -> Iterator[Databases]:
    """A migrated source database with a little data, and an empty bootstrapped target. Both are dropped."""

    suffix = uuid.uuid4().hex[:10]
    source, target = f"sw_bkp_src_{suffix}", f"sw_bkp_dst_{suffix}"
    try:
        bootstrap_database(admin_url, source)
        _create_roles_only_database(admin_url, target)
        _seed(_admin_for(admin_url, source))
        yield Databases(source=source, target=target)
    finally:
        drop_database(admin_url, source)
        drop_database(admin_url, target)


def _seed(url: str) -> None:
    """A few platform and tenant rows (as superuser, so row-level security does not apply)."""
    with psycopg.connect(url, autocommit=True) as conn:
        for index in range(3):
            org_id = conn.execute(
                "INSERT INTO organizations (name, slug) VALUES (%s, %s) RETURNING id",
                (f"Shop {index}", f"shop-{index}-{uuid.uuid4().hex[:6]}"),
            ).fetchone()
            user_id = conn.execute(
                "INSERT INTO users (email, password_hash, display_name) VALUES (%s, 'x', %s) RETURNING id",
                (f"owner{index}-{uuid.uuid4().hex[:6]}@example.com", f"Owner {index}"),
            ).fetchone()
            assert org_id is not None
            assert user_id is not None
            conn.execute(
                "INSERT INTO memberships (org_id, user_id, role) VALUES (%s, %s, 'owner')",
                (org_id[0], user_id[0]),
            )
            for sku in range(index + 2):
                conn.execute("INSERT INTO products (org_id, sku) VALUES (%s, %s)", (org_id[0], f"SKU-{sku}"))


def _snapshot(url: str) -> dict[str, object]:
    """Row counts, ownership and RLS flags of every public table, plus policies and the Alembic revision."""
    with psycopg.connect(url) as conn:
        tables = conn.execute(
            """
            SELECT c.relname, pg_get_userbyid(c.relowner), c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') ORDER BY c.relname
            """
        ).fetchall()
        counts = {
            name: conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(name))).fetchone()
            for name, *_ in tables
        }
        policies = conn.execute(
            "SELECT tablename, policyname, qual, with_check FROM pg_policies"
            " WHERE schemaname = 'public' ORDER BY 1, 2"
        ).fetchall()
        grants = conn.execute(
            """
            SELECT table_name, privilege_type FROM information_schema.role_table_grants
            WHERE grantee = 'stockwright_app' ORDER BY 1, 2
            """
        ).fetchall()
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    return {"tables": tables, "counts": counts, "policies": policies, "grants": grants, "revision": revision}


def _artifact_tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.db
def test_backup_and_restore_round_trip(
    admin_url: str, pg_client: PgClient, databases: Databases, tmp_path: Path
) -> None:
    artifacts = tmp_path / "artifacts"
    (artifacts / "orgs" / "a" / "models" / "sha256").mkdir(parents=True)
    (artifacts / "orgs" / "a" / "models" / "sha256" / "ab12.json").write_text('{"model": "ets"}')
    (artifacts / "orgs" / "a" / "exports").mkdir()
    (artifacts / "orgs" / "a" / "exports" / "job.zip").write_bytes(os.urandom(2048))
    backups = tmp_path / "backups"

    made = run_script(
        BACKUP_SH,
        "--output-dir",
        str(backups),
        "--artifact-dir",
        str(artifacts),
        client=pg_client,
        env={"STOCKWRIGHT_BACKUP_DATABASE_URL": pg_client.url_for(databases.source)},
    )
    assert made.returncode == 0, made.stderr
    backup_dir = Path(made.stdout.strip())
    assert backup_dir.parent == backups
    assert STAMP.match(backup_dir.name)
    assert sorted(p.name for p in backup_dir.iterdir()) == [
        "MANIFEST",
        "SHA256SUMS",
        "artifacts.tar.gz",
        "database.dump",
    ]
    assert not list(backups.glob(".partial-*"))
    manifest = dict(line.split("=", 1) for line in (backup_dir / "MANIFEST").read_text().splitlines())
    source = _snapshot(_admin_for(admin_url, databases.source))
    assert manifest["format"] == "stockwright-backup/1"
    assert manifest["database"] == databases.source
    assert manifest["alembic_revision"] == source["revision"][0]  # type: ignore[index]
    assert int(manifest["toc_entries"]) > 50
    # No secret ever lands in the manifest.
    assert make_url(admin_url).password not in (backup_dir / "MANIFEST").read_text()

    restored_artifacts = tmp_path / "restored-artifacts"
    done = run_script(
        RESTORE_SH,
        str(backup_dir),
        "--artifact-dir",
        str(restored_artifacts),
        client=pg_client,
        env={"STOCKWRIGHT_RESTORE_DATABASE_URL": pg_client.url_for(databases.target)},
    )
    assert done.returncode == 0, done.stderr
    assert "artifacts: restored" in done.stdout

    target = _snapshot(_admin_for(admin_url, databases.target))
    assert target == source
    counts = target["counts"]
    assert isinstance(counts, dict)
    assert counts["organizations"] == (3,)
    assert counts["products"] == (9,)
    assert all(force for _, _, enabled, force in target["tables"] if enabled)  # type: ignore[attr-defined]
    assert _artifact_tree(restored_artifacts) == _artifact_tree(artifacts)

    # A second restore into the now populated database is refused before anything is written.
    again = run_script(
        RESTORE_SH,
        str(backup_dir),
        "--no-artifacts",
        client=pg_client,
        env={"STOCKWRIGHT_RESTORE_DATABASE_URL": pg_client.url_for(databases.target)},
    )
    assert again.returncode == 1
    assert "not empty" in again.stderr
    assert _snapshot(_admin_for(admin_url, databases.target)) == source


@pytest.mark.db
def test_restore_refuses_tampered_backups_and_non_empty_artifact_dirs(
    admin_url: str, pg_client: PgClient, databases: Databases, tmp_path: Path
) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "model.json").write_text("{}")
    made = run_script(
        BACKUP_SH,
        "--output-dir",
        str(tmp_path / "backups"),
        "--artifact-dir",
        str(artifacts),
        client=pg_client,
        env={"STOCKWRIGHT_BACKUP_DATABASE_URL": pg_client.url_for(databases.source)},
    )
    assert made.returncode == 0, made.stderr
    backup_dir = Path(made.stdout.strip())
    target_env = {"STOCKWRIGHT_RESTORE_DATABASE_URL": pg_client.url_for(databases.target)}

    for name in ("database.dump", "artifacts.tar.gz", "MANIFEST"):
        tampered = tmp_path / f"tampered-{name}"
        shutil.copytree(backup_dir, tampered)
        data = bytearray((tampered / name).read_bytes())
        data[len(data) // 2] ^= 0xFF
        (tampered / name).write_bytes(bytes(data))
        refused = run_script(RESTORE_SH, str(tampered), "--no-artifacts", client=pg_client, env=target_env)
        assert refused.returncode == 1, name
        assert (
            "checksum verification failed" in refused.stderr or "unsupported backup format" in refused.stderr
        )

    # An artifact restore never mixes into existing files (checked before the database is touched).
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "keep.txt").write_text("existing")
    blocked = run_script(
        RESTORE_SH, str(backup_dir), "--artifact-dir", str(occupied), client=pg_client, env=target_env
    )
    assert blocked.returncode == 1
    assert "is not empty" in blocked.stderr
    assert sorted(p.name for p in occupied.iterdir()) == ["keep.txt"]

    # The target is still empty: none of the refusals wrote anything.
    with psycopg.connect(_admin_for(admin_url, databases.target)) as conn:
        row = conn.execute("SELECT to_regclass('public.alembic_version')").fetchone()
    assert row == (None,)

    # A backup without artifacts restores the database and leaves the artifact directory alone.
    plain = run_script(
        BACKUP_SH,
        "--output-dir",
        str(tmp_path / "backups-plain"),  # a separate directory: backups are named by the second
        "--no-artifacts",
        client=pg_client,
        env={"STOCKWRIGHT_BACKUP_DATABASE_URL": pg_client.url_for(databases.source)},
    )
    assert plain.returncode == 0, plain.stderr
    plain_dir = Path(plain.stdout.strip())
    assert "artifacts=absent" in (plain_dir / "MANIFEST").read_text()
    restored = run_script(
        RESTORE_SH, str(plain_dir), "--artifact-dir", str(occupied), client=pg_client, env=target_env
    )
    assert restored.returncode == 0, restored.stderr
    assert "artifacts: skipped" in restored.stdout
    assert sorted(p.name for p in occupied.iterdir()) == ["keep.txt"]


@pytest.mark.db
def test_retention_removes_only_old_finished_backups(
    pg_client: PgClient, databases: Databases, tmp_path: Path
) -> None:
    backups = tmp_path / "backups"
    old = backups / "20200101T000000Z"
    partial = backups / ".partial-20200101T000000Z"
    unrelated = backups / "keep-me"
    for directory in (old, partial, unrelated):
        directory.mkdir(parents=True)
        old_mtime = 1_577_836_800  # 2020-01-01T00:00:00Z
        os.utime(directory, (old_mtime, old_mtime))

    made = run_script(
        BACKUP_SH,
        "--output-dir",
        str(backups),
        "--no-artifacts",
        "--keep-days",
        "14",
        client=pg_client,
        env={"STOCKWRIGHT_BACKUP_DATABASE_URL": pg_client.url_for(databases.source)},
    )
    assert made.returncode == 0, made.stderr
    assert not old.exists()
    assert partial.exists()
    assert unrelated.exists()
    assert Path(made.stdout.strip()).exists()


@pytest.mark.db
def test_backup_fails_cleanly_when_the_database_is_unreachable(pg_client: PgClient, tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    unreachable = make_url(pg_client.url_for("postgres")).set(port=1).render_as_string(hide_password=False)
    result = run_script(
        BACKUP_SH,
        "--output-dir",
        str(backups),
        "--no-artifacts",
        client=pg_client,
        env={"STOCKWRIGHT_BACKUP_DATABASE_URL": unreachable},
    )
    assert result.returncode == 1
    assert "cannot connect" in result.stderr
    assert list(backups.iterdir()) == []  # the partial directory was removed


# ----------------------------------------------------------------------------------------------------------
# Database bootstrap script and never-migrated databases
# ----------------------------------------------------------------------------------------------------------
INIT_SH = DEPLOY_DIR / "postgres" / "init.sh"


def _run_init_script(
    admin_url: str, client: PgClient, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run init.sh where its psql runs. With STOCKWRIGHT_TEST_PG_EXEC the whole script runs inside the
    server's container, as in production, because docker exec does not pass this machine's environment to the
    container's psql; otherwise it runs here and libpq settings point psql at the test server."""
    prefix = os.environ.get("STOCKWRIGHT_TEST_PG_EXEC")
    if client.bin_dir is not None and prefix:
        assignments = [f"{key}={value}" for key, value in env.items()]
        return subprocess.run(  # noqa: S603 - test-controlled prefix and arguments
            [*shlex.split(prefix), "env", *assignments, "bash", "-s"],
            input=INIT_SH.read_text(),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    url = make_url(admin_url)
    libpq = {"PGHOST": str(url.host), "PGPORT": str(url.port or 5432), "PGPASSWORD": str(url.password)}
    return run_script(INIT_SH, client=client, env=env | libpq)


@pytest.mark.db
def test_init_script_never_prints_the_role_passwords(admin_url: str, pg_client: PgClient) -> None:
    """The result rows of its set_config calls are the passwords; on first start they reached the container
    log. ``STOCKWRIGHT_INIT_SQL=/dev/null`` keeps the test to those calls (init.sql prints no secrets)."""
    name = f"sw_init_{uuid.uuid4().hex[:10]}"
    owner, api = f"owner-{uuid.uuid4().hex}", f"api-{uuid.uuid4().hex}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        result = _run_init_script(
            admin_url,
            pg_client,
            {
                "POSTGRES_USER": str(make_url(admin_url).username),
                "POSTGRES_DB": name,
                "STOCKWRIGHT_OWNER_PASSWORD": owner,
                "STOCKWRIGHT_API_PASSWORD": api,
                "STOCKWRIGHT_INIT_SQL": "/dev/null",
            },
        )
    finally:
        drop_database(admin_url, name)
    assert result.returncode == 0, result.stderr
    output = result.stdout + result.stderr
    assert owner not in output
    assert api not in output


@pytest.mark.db
def test_backup_and_restore_of_a_database_that_was_never_migrated(
    admin_url: str, pg_client: PgClient, tmp_path: Path
) -> None:
    """Roles created, migrations not run: the backup records ``alembic_revision=none`` instead of failing."""
    suffix = uuid.uuid4().hex[:10]
    source, target = f"sw_bkp_new_{suffix}", f"sw_bkp_new_dst_{suffix}"
    try:
        _create_roles_only_database(admin_url, source)
        _create_roles_only_database(admin_url, target)
        made = run_script(
            BACKUP_SH,
            "--output-dir",
            str(tmp_path / "backups"),
            "--no-artifacts",
            client=pg_client,
            env={"STOCKWRIGHT_BACKUP_DATABASE_URL": pg_client.url_for(source)},
        )
        assert made.returncode == 0, made.stderr
        backup_dir = Path(made.stdout.strip())
        manifest = dict(line.split("=", 1) for line in (backup_dir / "MANIFEST").read_text().splitlines())
        assert manifest["alembic_revision"] == "none"
        done = run_script(
            RESTORE_SH,
            str(backup_dir),
            "--no-artifacts",
            client=pg_client,
            env={"STOCKWRIGHT_RESTORE_DATABASE_URL": pg_client.url_for(target)},
        )
        assert done.returncode == 0, done.stderr
        assert "alembic revision none" in done.stdout
    finally:
        drop_database(admin_url, source)
        drop_database(admin_url, target)
