"""Backup and restore drill (docs/operations/RELIABILITY.md §3): a real deploy/backup round trip on the
bundled demo dataset, with timings.

    STOCKWRIGHT_TEST_PG_EXEC="docker --context colima-p1 exec -i stockwright-pg" \\
        .venv/bin/python tests/reliability/backup_drill.py [--repeats 3] [--families naive,seasonal_naive]

1. Bootstraps a throwaway source database like production and loads the demo with ``stockwright seed-demo``
   (sample upload, demand rebuild, backtest, gated promotion, forecast, draft proposal).
2. Runs ``deploy/backup/backup.sh`` against it, then ``deploy/backup/restore.sh`` into an empty database that
   has only the roles (``deploy/postgres/init.sql``), ``--repeats`` times, timing each run.
3. Verifies each restore: row counts and an order-independent digest of every table's content, the schema
   (row-level security flags, policies, grants, functions), the artifact tree, the integrity check
   (scripts/db_integrity.sql), and row-level security in action for the runtime role.
4. Prints a JSON report and drops every database and directory it created.

PostgreSQL client tools run next to the server through ``STOCKWRIGHT_TEST_PG_EXEC`` (as in
tests/ops/test_backup_restore.py), so their version matches the server's.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TESTS_DIR = Path(__file__).resolve().parents[1]
for _directory in (TESTS_DIR, TESTS_DIR / "platform", TESTS_DIR / "product", TESTS_DIR / "reliability"):
    if str(_directory) not in sys.path:
        sys.path.insert(0, str(_directory))

import psycopg  # noqa: E402
from psycopg import sql  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from db_support import (  # noqa: E402
    API_PASSWORD,
    BOOTSTRAP_LOCK_ID,
    DEFAULT_ADMIN_URL,
    INIT_SQL,
    OWNER_PASSWORD,
    TestDatabase,
    bootstrap_database,
    drop_database,
)

REPO_ROOT = TESTS_DIR.parent
BACKUP_SH = REPO_ROOT / "deploy" / "backup" / "backup.sh"
RESTORE_SH = REPO_ROOT / "deploy" / "backup" / "restore.sh"
PG_TOOLS = ("pg_dump", "pg_restore", "psql")
TENANT_TABLES_SQL = (
    "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'"
    " AND relforcerowsecurity ORDER BY 1"
)


@dataclass(frozen=True)
class PgTools:
    bin_dir: Path
    base_url: str  # superuser URL without a database, as the tools (inside the container) see the server

    def url_for(self, database: str) -> str:
        return make_url(self.base_url).set(database=database).render_as_string(hide_password=False)


def pg_tools(admin_url: str, work: Path) -> PgTools:
    prefix = os.environ.get("STOCKWRIGHT_TEST_PG_EXEC")
    if not prefix:
        raise SystemExit(
            "set STOCKWRIGHT_TEST_PG_EXEC to a command prefix that runs the PostgreSQL client tools"
        )
    bin_dir = work / "pg-shims"
    bin_dir.mkdir()
    for tool in PG_TOOLS:
        shim = bin_dir / tool
        shim.write_text(f'#!/bin/sh\nexec {shlex.join(shlex.split(prefix))} {tool} "$@"\n')
        shim.chmod(0o755)
    hostport = os.environ.get("STOCKWRIGHT_TEST_PG_EXEC_HOSTPORT", "127.0.0.1:5432")
    host, _, port = hostport.rpartition(":")
    base = make_url(admin_url).set(host=host, port=int(port), database=None)
    return PgTools(bin_dir=bin_dir, base_url=base.render_as_string(hide_password=False))


def run_script(script: Path, *args: str, tools: PgTools, env: dict[str, str]) -> tuple[float, str]:
    environment = {
        k: v for k, v in os.environ.items() if not k.startswith(("PG", "STOCKWRIGHT_", "POSTGRES_"))
    }
    environment["PATH"] = f"{tools.bin_dir}{os.pathsep}{environment['PATH']}"
    environment |= env
    started = time.perf_counter()
    done = subprocess.run(  # noqa: S603 - fixed script path, drill-controlled arguments
        ["bash", str(script), *args],  # noqa: S607 - bash from PATH, as the scripts' shebang does
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=environment,
        timeout=900,
        check=False,
    )
    elapsed = time.perf_counter() - started
    if done.returncode != 0:
        raise RuntimeError(f"{script.name} failed ({done.returncode}): {done.stderr}")
    return elapsed, done.stdout


def create_roles_only_database(admin_url: str, name: str) -> str:
    """An empty database prepared as the restore procedure requires: init.sql run, no migrations."""
    database_url = make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        admin.execute("SELECT pg_advisory_lock(%s)", (BOOTSTRAP_LOCK_ID,))
        try:
            with psycopg.connect(database_url, autocommit=True) as conn:
                conn.execute("SELECT set_config('stockwright.owner_password', %s, false)", (OWNER_PASSWORD,))
                conn.execute("SELECT set_config('stockwright.api_password', %s, false)", (API_PASSWORD,))
                conn.execute(INIT_SQL.read_text())
        finally:
            admin.execute("SELECT pg_advisory_unlock(%s)", (BOOTSTRAP_LOCK_ID,))
    return database_url


def artifact_tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def rls_in_action(app_url: str, org_ids: list[str]) -> dict[str, Any]:
    """What the runtime role sees in each tenant table: nothing unbound, the org's rows once bound."""
    seen: dict[str, Any] = {}
    with psycopg.connect(app_url, autocommit=True) as conn:
        tables = [r[0] for r in conn.execute(TENANT_TABLES_SQL).fetchall()]
        for table in tables:
            unbound = conn.execute(
                sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
            ).fetchone()
            bound = 0
            for org_id in org_ids:
                with conn.transaction():
                    conn.execute("SELECT set_config('app.org_id', %s, true)", (org_id,))
                    row = conn.execute(
                        sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
                    ).fetchone()
                    bound += int(row[0]) if row else 0
            seen[table] = {"unbound": int(unbound[0]) if unbound else -1, "bound": bound}
    return seen


def seed_demo(database: TestDatabase, artifacts: Path, families: list[str]) -> tuple[float, dict[str, Any]]:
    from reliability_support import STOCKWRIGHT  # noqa: PLC0415

    env = {k: v for k, v in os.environ.items() if not k.startswith("STOCKWRIGHT_")}
    env |= {
        "STOCKWRIGHT_ENVIRONMENT": "test",
        "STOCKWRIGHT_DATABASE_URL": database.app_sqlalchemy_url,
        "STOCKWRIGHT_ARTIFACT_DIR": str(artifacts),
        "STOCKWRIGHT_EMAIL_OUTBOX_DIR": str(artifacts.parent / "outbox"),
        "STOCKWRIGHT_LOG_LEVEL": "WARNING",
        "STOCKWRIGHT_BACKTEST_FAMILIES": json.dumps(families),
        "STOCKWRIGHT_DEMO_PASSWORD": uuid.uuid4().hex,
    }
    started = time.perf_counter()
    done = subprocess.run(  # noqa: S603 - the project's own CLI
        [str(STOCKWRIGHT), "seed-demo", "--email", "demo@example.com"],
        capture_output=True,
        text=True,
        env=env,
        timeout=1800,
        check=False,
    )
    elapsed = time.perf_counter() - started
    if done.returncode != 0:
        raise RuntimeError(f"seed-demo failed: {done.stderr[-2000:]}")
    return elapsed, json.loads(done.stdout)


_EXTRA_LINES_SQL = (
    "INSERT INTO uploads (id, org_id, kind, filename, sha256, size_bytes, status, rows_total, rows_accepted)"
    " SELECT %(upload)s, id, 'orders', 'synthetic.csv', repeat('0', 64), 0, 'accepted', %(n)s, %(n)s"
    " FROM organizations LIMIT 1",
    "INSERT INTO order_lines"
    " (org_id, upload_id, order_id, sku, ordered_at, quantity, unit_price, customer_ref)"
    " SELECT u.org_id, u.id, 'synthetic-' || g, 'SYN' || (g %% 500),"
    " timestamptz '2009-12-07' + g * interval '1 min', 1 + g %% 7, 1.25, md5(g::text)"
    " FROM uploads u, generate_series(1, %(n)s) g WHERE u.id = %(upload)s",
)


def add_synthetic_order_lines(admin_database_url: str, rows: int) -> None:
    """Scale the database for timing: ``rows`` extra order lines under one synthetic accepted upload."""
    with psycopg.connect(admin_database_url, autocommit=True) as conn:
        parameters = {"upload": uuid.uuid4(), "n": rows}
        for statement in _EXTRA_LINES_SQL:
            conn.execute(statement, parameters)
        conn.execute("VACUUM ANALYZE order_lines")


def drill(repeats: int, families: list[str], extra_order_lines: int = 0) -> dict[str, Any]:
    from reliability_support import (  # noqa: PLC0415
        run_integrity_check,
        schema_snapshot,
        table_fingerprints,
    )

    admin_url = os.environ.get("STOCKWRIGHT_TEST_DATABASE_URL", DEFAULT_ADMIN_URL)
    suffix = uuid.uuid4().hex[:10]
    source_name = f"sw_drill_src_{suffix}"
    targets: list[str] = []
    work = Path(tempfile.mkdtemp(prefix="stockwright-drill-"))
    report: dict[str, Any] = {"load_average_start": os.getloadavg(), "families": families}
    try:
        tools = pg_tools(admin_url, work)
        source = bootstrap_database(admin_url, source_name)
        artifacts = work / "artifacts"
        artifacts.mkdir()
        report["seed_seconds"], report["seed_summary"] = seed_demo(source, artifacts, families)
        report["extra_order_lines"] = extra_order_lines
        if extra_order_lines:
            add_synthetic_order_lines(source.admin_url, extra_order_lines)
        with psycopg.connect(source.admin_url, autocommit=True) as conn:
            fingerprints = table_fingerprints(conn)
            schema = schema_snapshot(conn)
            org_ids = [str(r[0]) for r in conn.execute("SELECT id FROM organizations").fetchall()]
            report["database_size_bytes"] = conn.execute(
                "SELECT pg_database_size(current_database())"
            ).fetchone()[0]
        report["rows"] = {table: count for table, (count, _) in fingerprints.items()}
        report["rows_total"] = sum(report["rows"].values())
        report["artifact_files"] = len(artifact_tree(artifacts))
        source_rls = rls_in_action(source.app_url, org_ids)

        backups, restores, checks = [], [], []
        for attempt in range(repeats):
            output = work / f"backups-{attempt}"
            seconds, stdout = run_script(
                BACKUP_SH,
                "--output-dir",
                str(output),
                "--artifact-dir",
                str(artifacts),
                "--keep-days",
                "0",
                tools=tools,
                env={"STOCKWRIGHT_BACKUP_DATABASE_URL": tools.url_for(source_name)},
            )
            backup_dir = Path(stdout.strip())
            backups.append(seconds)
            report["dump_bytes"] = (backup_dir / "database.dump").stat().st_size
            report["artifact_archive_bytes"] = (backup_dir / "artifacts.tar.gz").stat().st_size

            target_name = f"sw_drill_dst_{suffix}_{attempt}"
            targets.append(target_name)
            target_admin = create_roles_only_database(admin_url, target_name)
            restored_artifacts = work / f"restored-{attempt}"
            seconds, _ = run_script(
                RESTORE_SH,
                str(backup_dir),
                "--artifact-dir",
                str(restored_artifacts),
                tools=tools,
                env={"STOCKWRIGHT_RESTORE_DATABASE_URL": tools.url_for(target_name)},
            )
            restores.append(seconds)
            with psycopg.connect(target_admin, autocommit=True) as conn:
                same_rows = table_fingerprints(conn) == fingerprints
                same_schema = schema_snapshot(conn) == schema
            lines, error = run_integrity_check(target_admin)
            target_app = (
                make_url(source.app_url).set(database=target_name).render_as_string(hide_password=False)
            )
            checks.append(
                {
                    "rows_and_content_identical": same_rows,
                    "schema_rls_policies_grants_identical": same_schema,
                    "artifacts_identical": artifact_tree(restored_artifacts) == artifact_tree(artifacts),
                    "integrity_check": "passed" if error is None else error,
                    "integrity_warnings": [line for line in lines if line.startswith("WARN")],
                    "rls_in_action_identical": rls_in_action(target_app, org_ids) == source_rls,
                }
            )
        report["backup_seconds"] = [round(s, 2) for s in backups]
        report["restore_seconds"] = [round(s, 2) for s in restores]
        report["backup_seconds_median"] = round(statistics.median(backups), 2)
        report["restore_seconds_median"] = round(statistics.median(restores), 2)
        report["checks"] = checks
        report["rls_runtime_role"] = source_rls
        report["load_average_end"] = os.getloadavg()
        return report
    finally:
        for name in [source_name, *targets]:
            drop_database(admin_url, name)
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--families", default="naive,seasonal_naive,moving_average")
    parser.add_argument(
        "--extra-order-lines", type=int, default=0, help="synthetic order lines added after seeding (timing)"
    )
    args = parser.parse_args()
    report = drill(args.repeats, args.families.split(","), args.extra_order_lines)
    print(json.dumps(report, indent=2, default=str))
    ok = all(
        all(v is True or v == "passed" or isinstance(v, list) for v in c.values()) for c in report["checks"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
