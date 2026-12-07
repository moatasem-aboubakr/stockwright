"""Job durations and peak memory: the in-app backtest, the forecast job and the weekly cycle, each run in a
fresh child process (wall time and maximum resident set size of that process).

Tenants (in one throwaway database): the demo tenant (``stockwright seed-demo --skip-pipeline``: the bundled
42-SKU sample, data only) and a synthetic tenant with ``jobs.synthetic_skus`` SKUs and
``jobs.synthetic_lines`` order lines over 104 weeks. For each: a backtest with the default in-app families
(production settings), promotion of its candidate (in this process, not timed), a forecast, then one weekly
cycle (the demo tenant's cycle also replays the next sample week).

The child reports the job's own wall time (``job_s``, excluding interpreter start-up and imports) and its
peak RSS from ``getrusage`` (``max_rss_mb``, including them); the parent times the whole child process
(``process_wall_s``). No ``/usr/bin/time`` is needed: its ``-l`` flag is BSD-only (GNU and busybox time
reject it) and slim Linux images do not ship it. On macOS, protected binaries drop ``DYLD_*`` variables, so
the child is started through ``/bin/sh``, which sets ``DYLD_LIBRARY_PATH`` again (LightGBM needs libomp).

Usage: ``python -m benchmarks.jobs`` (the ``run`` sub-command is the child side).
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import subprocess
import sys
import time
import uuid
from typing import Any

import pandas as pd

from benchmarks.common import (
    REPO,
    Recorder,
    Tenant,
    app_env,
    build_platform,
    create_tenant,
    csv_gz,
    ingest,
    inventory_bytes,
    last_complete_week,
    load_config,
    loadavg,
    log,
    settings_from_env,
    synthetic_lines,
    throwaway_database,
    wait_for_quiet,
    workdir,
)
from stockwright.app.config import Settings
from stockwright.app.db import Database, utcnow
from stockwright.app.models import Role, UploadKind, User
from stockwright.app.services import backtests, registry, uploads
from stockwright.app.services.access import OrgAccess, Principal

DEMO_EMAIL = "bench.jobs.demo@example.com"


# --- child side ---------------------------------------------------------------------------------------------


def peak_rss_mb() -> float:
    """This process's maximum resident set size in MiB (``ru_maxrss`` is bytes on macOS, KiB on Linux)."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (2**20 if sys.platform == "darwin" else 2**10), 1)


def run_child(kind: str, org_id: uuid.UUID, backtest_id: uuid.UUID | None) -> int:
    from stockwright.app.services import cycles, forecasting  # noqa: PLC0415 - timed separately

    settings = Settings()
    database = Database.from_settings(settings)
    started = time.perf_counter()
    try:
        if kind == "backtest":
            assert backtest_id is not None
            result = backtests.run_backtest_job(database, settings, org_id, backtest_id)
            summary = {"candidate": result.get("candidate_model_version_id")}
        elif kind == "forecast":
            result = forecasting.run_forecast(database, settings, org_id, job_id=None)
            summary = {"skus": result["skus"], "forecast_run_id": result["forecast_run_id"]}
        elif kind == "weekly_cycle":
            result = cycles.run_cycle(database, settings, org_id, job_id=None, now=utcnow())
            summary = {
                "demo": (result.get("demo") or {}).get("week"),
                "demand_rows": (result.get("demand") or {}).get("rows"),
                "scored_points": result.get("scored_points"),
                "forecast_skus": (result.get("forecast") or {}).get("skus"),
                "proposal_id": result.get("proposal_id"),
            }
        else:
            raise SystemExit(f"unknown job kind {kind}")
    finally:
        database.dispose()
    job_s = round(time.perf_counter() - started, 3)
    print(json.dumps({"job_s": job_s, "max_rss_mb": peak_rss_mb(), "result": summary}, default=str))
    return 0


# --- parent side --------------------------------------------------------------------------------------------


def timed_child(
    env: dict[str, str], kind: str, org_id: uuid.UUID, backtest_id: uuid.UUID | None
) -> dict[str, Any]:
    args = [sys.executable, "-m", "benchmarks.jobs", "run", "--kind", kind, "--org", str(org_id)]
    if backtest_id is not None:
        args += ["--backtest", str(backtest_id)]
    dyld = os.environ.get("DYLD_LIBRARY_PATH", "")
    command = [
        "/bin/sh",
        "-c",
        'if [ -n "$1" ]; then export DYLD_LIBRARY_PATH="$1"; fi; shift; exec "$@"',
        "sh",
        dyld,
        *args,
    ]
    child_env = {k: v for k, v in os.environ.items() if not k.startswith("STOCKWRIGHT_")} | env
    child_env["HF_HUB_OFFLINE"] = "1"
    started = time.perf_counter()
    result = subprocess.run(command, env=child_env, cwd=REPO, capture_output=True, text=True, check=False)  # noqa: S603
    process_wall_s = round(time.perf_counter() - started, 2)
    if result.returncode != 0:
        raise RuntimeError(f"{kind} child failed ({result.returncode}): {result.stderr[-3000:]}")
    payload: dict[str, Any] = json.loads(result.stdout.strip().splitlines()[-1])
    payload["process_wall_s"] = process_wall_s
    return payload


def measure_job(
    recorder: Recorder,
    env: dict[str, str],
    kind: str,
    *,
    tenant_label: str,
    org_id: uuid.UUID,
    backtest_id: uuid.UUID | None = None,
    **params: Any,
) -> dict[str, Any]:
    record: dict[str, Any] = {"step": kind, "params": {"tenant": tenant_label, **params}}
    record |= wait_for_quiet(recorder.config["load_gate"])
    record |= timed_child(env, kind, org_id, backtest_id)
    record["load_after"] = loadavg()
    recorder.measurements.append(record)
    log(
        f"{kind} [{tenant_label}]: job {record['job_s']} s, process {record.get('process_wall_s')} s, "
        f"max RSS {record.get('max_rss_mb')} MB "
        f"(load {record['load_before'][0]} -> {record['load_after'][0]})"
    )
    return record


def _access(platform: Any, user_id: uuid.UUID, org_id: uuid.UUID) -> OrgAccess:
    with platform.database.transaction() as db:
        user = db.get_one(User, user_id)
        db.expunge(user)
    return OrgAccess(
        org_id=org_id, role=Role.OWNER, principal=Principal(user=user, session=None, api_key=None, ip=None)
    )


def pipeline(
    recorder: Recorder,
    platform: Any,
    env: dict[str, str],
    *,
    label: str,
    user_id: uuid.UUID,
    org_id: uuid.UUID,
) -> None:
    settings = platform.settings
    access = _access(platform, user_id, org_id)
    with platform.database.transaction() as db:
        protocol = backtests.protocol_for(settings, None)
        backtest_id = backtests.create_backtest_record(db, access, protocol, now=utcnow(), job_id=None).id
    record = measure_job(
        recorder,
        env,
        "backtest",
        tenant_label=label,
        org_id=org_id,
        backtest_id=backtest_id,
        families=list(protocol.families),
    )
    with platform.database.transaction() as db:
        decision, _ = registry.promote(
            db, settings, access, uuid.UUID(record["result"]["candidate"]), now=utcnow()
        )
        record["gate"] = {"outcome": decision.outcome, "p_value": decision.p_value}
    if decision.outcome != "promote":
        recorder.notes.append(f"{label}: the gate did not promote ({decision.outcome}); no forecast or cycle")
        return
    measure_job(recorder, env, "forecast", tenant_label=label, org_id=org_id)
    measure_job(recorder, env, "weekly_cycle", tenant_label=label, org_id=org_id)


def seed_demo_data(env: dict[str, str]) -> tuple[uuid.UUID, uuid.UUID]:
    from benchmarks.api_latency import _stockwright  # noqa: PLC0415

    result = subprocess.run(  # noqa: S603 - fixed argument list
        [_stockwright(), "seed-demo", "--email", DEMO_EMAIL, "--password-stdin", "--skip-pipeline"],
        input=f"Bench-{uuid.uuid4().hex}\n".encode(),
        env={k: v for k, v in os.environ.items() if not k.startswith("STOCKWRIGHT_")} | env,
        cwd=REPO,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode(errors="replace")[-2000:])
    summary = json.loads(result.stdout)
    return uuid.UUID(summary["user_id"]), uuid.UUID(summary["org_id"])


def synthetic_tenant(platform: Any, database: Any, config: dict[str, Any]) -> Tenant:
    jobs = config["jobs"]
    end_week = last_complete_week()
    lines = synthetic_lines(jobs["synthetic_lines"], jobs["synthetic_skus"], 104, end_week=end_week, seed=5)
    tenant = create_tenant(platform, database, org_name="Jobs synthetic")
    ingest(platform, tenant, UploadKind.ORDERS, csv_gz(lines), "orders.csv.gz")
    uploads.rebuild_demand(platform.database, tenant.org_id, now=utcnow())
    skus = sorted(lines["sku"].unique())
    ingest(platform, tenant, UploadKind.INVENTORY, inventory_bytes(skus, pd.Timestamp(end_week)), "stock.csv")
    return tenant


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command")
    child = commands.add_parser("run")
    child.add_argument("--kind", required=True)
    child.add_argument("--org", required=True, type=uuid.UUID)
    child.add_argument("--backtest", type=uuid.UUID, default=None)
    parser.add_argument("--only", default=None, help="demo or synthetic")
    args = parser.parse_args()
    if args.command == "run":
        return run_child(args.kind, args.org, args.backtest)

    config = load_config()
    recorder = Recorder("jobs", config)
    with throwaway_database(config) as database, workdir() as directory:
        env = app_env(database, directory, "http://127.0.0.1:8131")
        platform = build_platform(settings_from_env(env))
        try:
            if args.only in (None, "demo"):
                user_id, org_id = seed_demo_data(env)
                pipeline(recorder, platform, env, label="demo (42 SKUs)", user_id=user_id, org_id=org_id)
            if args.only in (None, "synthetic"):
                tenant = synthetic_tenant(platform, database, config)
                label = f"synthetic ({config['jobs']['synthetic_skus']} SKUs)"
                pipeline(recorder, platform, env, label=label, user_id=tenant.user_id, org_id=tenant.org_id)
        finally:
            platform.database.dispose()
    recorder.write({"jobs": config["jobs"]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
