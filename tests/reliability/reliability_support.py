"""Helpers for failure injection: run the real ``stockwright worker`` command against the test database, wait
for database states, and kill or stop processes the way an orchestrator (or the kernel) would."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from stockwright.app.config import Settings
from stockwright.app.worker.executors import settings_payload

TESTS_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TESTS_DIR.parent
STOCKWRIGHT = Path(sys.executable).parent / "stockwright"
INTEGRITY_SQL = REPO_ROOT / "scripts" / "db_integrity.sql"


def settings_env(settings: Settings, **overrides: Any) -> dict[str, str]:
    """``STOCKWRIGHT_*`` variables reproducing ``settings`` (secrets included) plus ``overrides``."""
    values: dict[str, Any] = json.loads(settings_payload(settings)) | overrides
    env: dict[str, str] = {}
    for name, value in values.items():
        if value is None:
            continue
        env[f"STOCKWRIGHT_{name.upper()}"] = value if isinstance(value, str) else json.dumps(value)
    return env


@dataclass
class WorkerProcess:
    """A ``stockwright worker`` in its own session: its pid is also the process group of its job children."""

    process: subprocess.Popen[bytes]
    log: Path

    @property
    def pid(self) -> int:
        return self.process.pid

    def output(self) -> str:
        return self.log.read_text(errors="replace")

    def group_processes(self) -> dict[int, str]:
        """Live processes in the worker's process group: pid -> command line (the worker, its job children
        and multiprocessing's resource tracker)."""
        # -ww: unlimited width. Without it, procps (Linux) cuts the command column to 80 characters when the
        # output is piped, which hides "spawn_main" behind a long interpreter path; BSD ps (macOS) does not.
        listing = subprocess.run(
            ["ps", "-A", "-ww", "-o", "pid=,pgid=,stat=,command="],  # noqa: S607 - ps from PATH (macOS and Linux)
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        found: dict[int, str] = {}
        for line in listing.splitlines():
            parts = line.split(None, 3)
            # Zombies (stat Z) have exited and only wait to be reaped by their parent.
            if len(parts) == 4 and int(parts[1]) == self.pid and not parts[2].startswith("Z"):
                found[int(parts[0])] = parts[3]
        return found

    def group_members(self) -> list[int]:
        return sorted(self.group_processes())

    def job_children(self) -> list[int]:
        """Live job child processes (``multiprocessing`` spawn children running a handler)."""
        return sorted(
            pid
            for pid, command in self.group_processes().items()
            if "spawn_main" in command and "resource_tracker" not in command
        )

    def kill_group(self) -> None:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(self.pid, signal.SIGKILL)

    def wait(self, timeout: float) -> int:
        return self.process.wait(timeout=timeout)


def start_worker(settings: Settings, log: Path, **overrides: Any) -> WorkerProcess:
    environment = {
        k: v for k, v in os.environ.items() if not k.startswith(("STOCKWRIGHT_", "PG", "POSTGRES_"))
    }
    environment |= settings_env(settings, **overrides)
    # Test-only job kinds (tests/platform/worker_jobs.py) must be importable by the worker and its children.
    search_path = [str(TESTS_DIR / "platform"), environment.get("PYTHONPATH", "")]
    environment["PYTHONPATH"] = os.pathsep.join(search_path)
    handle = log.open("wb")
    try:
        process = subprocess.Popen(  # noqa: S603 - the project's own CLI, test-controlled arguments
            [str(STOCKWRIGHT), "worker"],
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    finally:
        handle.close()
    return WorkerProcess(process=process, log=log)


def wait_for(
    predicate: Callable[[], bool], *, timeout: float, interval: float = 0.05, what: str = ""
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError(f"timed out after {timeout:g} s waiting for {what or predicate}")


# --- a database populated through the real product pipeline -------------------------------------------------


def seed_through_the_api(settings: Settings, database_url: str) -> dict[str, Any]:
    """Populate a migrated database the way a merchant would: sign-up data, uploads (orders, products,
    inventory), demand rebuild, a backtest, a gated promotion, a forecast, an order proposal and a weekly
    cycle. Every tenant table and most platform tables end up with rows. Returns ids for assertions."""
    from fastapi.testclient import TestClient  # noqa: PLC0415 - test-only dependencies, loaded on use
    from platform_support import CLIENT_IP, ORIGIN, PASSWORD, Browser, run_jobs, unique_email  # noqa: PLC0415
    from product_support import (  # noqa: PLC0415
        inventory_csv,
        order_lines,
        to_csv,
        trend_panel,
        upload,
    )
    from pydantic import SecretStr  # noqa: PLC0415

    from stockwright.app.context import Platform  # noqa: PLC0415
    from stockwright.app.db import utcnow  # noqa: PLC0415
    from stockwright.app.main import create_app  # noqa: PLC0415
    from stockwright.app.models import User  # noqa: PLC0415

    seeded = settings.model_copy(update={"database_url": SecretStr(database_url)})
    platform = Platform.build(seeded)
    try:
        address = unique_email("seed")
        with platform.database.transaction() as db:
            db.add(
                User(
                    email=address,
                    password_hash=platform.passwords.hash(PASSWORD),
                    display_name="Seed",
                    email_verified_at=utcnow(),
                )
            )
        app = create_app(platform=platform)
        with TestClient(app, base_url=ORIGIN, client=(CLIENT_IP, 50000)) as client:
            browser = Browser(client)
            assert browser.login(address).status_code == 200
            org_id = browser.post("/api/v1/orgs", {"name": "Seeded shop"}).json()["id"]
            panel = trend_panel(n_skus=6)
            skus = sorted(panel["sku"].unique())
            last_week = panel["week"].max()
            products = "sku,description,unit_cost,unit_price,moq,case_pack\n" + "".join(
                f"{sku},Item {sku},1.00,2.50,1,1\n" for sku in skus
            )
            orders = to_csv(order_lines(panel, customer=True))
            orders += f"bad-1,{skus[0]},2025-01-08T10:00:00,-3,2.50,C001\n".encode()  # one quarantined row
            for kind, data in (
                ("orders", orders),
                ("products", products.encode()),
                ("inventory", inventory_csv(skus, last_week, 3)),
            ):
                assert upload(browser, org_id, kind, data, f"{kind}.csv").status_code == 201
                run_jobs(platform)
            supply = {
                "review_period_weeks": 1,
                "service_level": 0.9,
                "holding_cost_rate": 0.25,
                "default_lead_time_mean_weeks": 2.0,
                "default_lead_time_cv": 0.3,
                "budget_cap": None,
                "currency": "EUR",
                "rule_cover_weeks": 4,
                "rule_lookback_weeks": 8,
            }
            assert (
                client.put(
                    f"/api/v1/orgs/{org_id}/settings/supply", json=supply, headers=browser._headers(None)
                ).status_code
                == 200
            )
            api_key = browser.post(
                f"/api/v1/orgs/{org_id}/api-keys", {"name": "reader", "scopes": ["read"]}
            ).json()
            backtest = browser.post(f"/api/v1/orgs/{org_id}/backtests", {"families": ["naive"]}).json()
            run_jobs(platform)
            detail = browser.get(f"/api/v1/orgs/{org_id}/backtests/{backtest['id']}").json()
            candidate = detail["summary"]["candidate_model_version_id"]
            promoted = browser.post(f"/api/v1/orgs/{org_id}/models/{candidate}/promote").json()
            assert promoted["decision"]["outcome"] == "promote", promoted
            assert browser.post(f"/api/v1/orgs/{org_id}/forecasts").status_code == 202
            run_jobs(platform)
            proposal = browser.post(f"/api/v1/orgs/{org_id}/order-proposals").json()
            assert browser.post(f"/api/v1/orgs/{org_id}/cycles").status_code == 202
            run_jobs(platform)
        return {
            "org_id": org_id,
            "email": address,
            "candidate": candidate,
            "proposal_id": proposal["id"],
            "api_key_prefix": api_key["prefix"],
        }
    finally:
        platform.database.dispose()


# --- schema and content fingerprints ------------------------------------------------------------------------

SCHEMA_QUERIES: dict[str, str] = {
    "columns": (
        "SELECT table_name, column_name, data_type, udt_name, is_nullable, column_default"
        " FROM information_schema.columns WHERE table_schema = 'public' ORDER BY 1, 2"
    ),
    "constraints": (
        "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE connamespace = 'public'::regnamespace ORDER BY 1, 2"
    ),
    "indexes": (
        "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1, 2"
    ),
    "row_security": (
        "SELECT relname, relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner) FROM pg_class"
        " WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p') ORDER BY 1"
    ),
    "policies": (
        "SELECT tablename, policyname, permissive, roles::text, cmd, qual, with_check FROM pg_policies"
        " WHERE schemaname = 'public' ORDER BY 1, 2"
    ),
    "functions": (
        "SELECT proname, pg_get_function_identity_arguments(oid), prosecdef, pg_get_userbyid(proowner),"
        " coalesce(proacl::text, '') FROM pg_proc WHERE pronamespace = 'public'::regnamespace ORDER BY 1, 2"
    ),
    "grants": (
        "SELECT table_name, grantee, privilege_type FROM information_schema.role_table_grants"
        " WHERE table_schema = 'public' AND grantee LIKE 'stockwright%' ORDER BY 1, 2, 3"
    ),
    "extensions": "SELECT extname FROM pg_extension ORDER BY 1",
}


def schema_snapshot(conn: Any) -> dict[str, list[tuple[Any, ...]]]:
    """Everything the migrations define, as comparable rows (``conn`` is a psycopg connection)."""
    return {name: conn.execute(query).fetchall() for name, query in SCHEMA_QUERIES.items()}


def table_fingerprints(conn: Any, *, exclude_columns: dict[str, set[str]] | None = None) -> dict[str, Any]:
    """Row count and an order-independent digest of every public table's content (superuser connection:
    tenant tables force row-level security even for their owner)."""
    from psycopg import sql  # noqa: PLC0415

    exclude = exclude_columns or {}
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'"
            " AND relname <> 'alembic_version' ORDER BY 1"
        ).fetchall()
    ]
    fingerprints: dict[str, Any] = {}
    for table in tables:
        columns = [
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public'"
                " AND table_name = %s ORDER BY ordinal_position",
                (table,),
            ).fetchall()
            if r[0] not in exclude.get(table, set())
        ]
        query = sql.SQL(
            "SELECT count(*), coalesce(md5(string_agg(r::text, '|' ORDER BY r::text)), '')"
            " FROM (SELECT {} FROM {}) r"
        ).format(sql.SQL(", ").join(sql.Identifier(c) for c in columns), sql.Identifier(table))
        fingerprints[table] = tuple(conn.execute(query).fetchone())
    return fingerprints


def run_integrity_check(admin_database_url: str) -> tuple[list[str], str | None]:
    """Run scripts/db_integrity.sql as the superuser; returns its report lines and the final error, if any."""
    lines: list[str] = []
    import psycopg  # noqa: PLC0415

    with psycopg.connect(admin_database_url, autocommit=True) as conn:
        conn.add_notice_handler(lambda diag: lines.append(diag.message_primary or ""))
        try:
            conn.execute(INTEGRITY_SQL.read_text())
        except psycopg.errors.RaiseException as exc:
            return lines, str(exc.diag.message_primary)
    return lines, None
