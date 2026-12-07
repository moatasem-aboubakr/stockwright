"""Scale benchmark: order ingest, the demand rebuild and proposal creation at growing tenant sizes.

For each configured size (order lines, SKUs) a throwaway database gets a synthetic tenant
(``common.synthetic_lines``, 104 weeks), then, in this process and through the same service functions the
worker and the API call:

1. ``ingest_bulk``: the whole history but its last week, as one gzipped order upload (validation + write);
2. ``ingest_reference``: the per-SKU statistics and known order ids an order upload is validated against,
   for the incremental upload of step 3 (built on the full history);
3. ``ingest_incremental``: the last week as a second order upload (a weekly upload of a grown tenant);
4. ``rebuild_demand``: the weekly demand panel from all order lines;
5. ``build_proposal`` (sizes whose SKU count is in ``proposal_skus``): after a backtest with
   ``families``, promotion, a forecast and an inventory snapshot (setup, also timed), one draft proposal in
   one transaction, as ``POST /order-proposals`` does.

A size whose slowest step exceeds ``step_limit_seconds`` stops the series (larger sizes are skipped).

Usage: ``python -m benchmarks.scale [--label before|after] [--sizes 10000:200,100000:1000]``
"""

from __future__ import annotations

import argparse
import uuid
from typing import Any

import pandas as pd

from benchmarks.common import (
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
    log,
    settings_from_env,
    synthetic_lines,
    throwaway_database,
    workdir,
)
from stockwright.app.context import Platform
from stockwright.app.db import utcnow
from stockwright.app.models import Role, UploadKind, User
from stockwright.app.services import backtests, forecasting, orders, registry, uploads
from stockwright.app.services.access import OrgAccess, Principal
from stockwright.app.services.audit import Actor


def _access(platform: Platform, tenant: Tenant) -> OrgAccess:
    with platform.database.transaction() as db:
        user = db.get_one(User, tenant.user_id)
        db.expunge(user)
    return OrgAccess(
        org_id=tenant.org_id,
        role=Role.OWNER,
        principal=Principal(user=user, session=None, api_key=None, ip=None),
    )


def prepare_forecast(
    recorder: Recorder, platform: Platform, tenant: Tenant, families: list[str], params: dict[str, Any]
) -> uuid.UUID:
    """Backtest, promote and forecast (each timed as setup); returns the forecast run id."""
    settings, database = platform.settings, platform.database
    access = _access(platform, tenant)
    with database.transaction() as db:
        protocol = backtests.protocol_for(settings, families)
        backtest_id = backtests.create_backtest_record(db, access, protocol, now=utcnow(), job_id=None).id
    with recorder.measure("setup_backtest", **params, families=families) as record:
        result = backtests.run_backtest_job(database, settings, tenant.org_id, backtest_id)
    record["result"] = {"candidate": result.get("candidate_model_version_id")}
    with database.transaction() as db:
        decision, _ = registry.promote(
            db, settings, access, uuid.UUID(result["candidate_model_version_id"]), now=utcnow()
        )
        outcome = decision.outcome
    if outcome != "promote":
        raise RuntimeError(f"the gate did not promote the synthetic candidate ({outcome})")
    with recorder.measure("setup_forecast", **params) as record:
        run = forecasting.run_forecast(database, settings, tenant.org_id, job_id=None)
    record["result"] = {"skus": run["skus"]}
    return uuid.UUID(run["forecast_run_id"])


def run_size(
    recorder: Recorder, config: dict[str, Any], n_lines: int, n_skus: int, families: list[str]
) -> float:
    """All steps for one size; returns the slowest step's wall time."""
    weeks = config["scale"]["history_weeks"]
    end_week = last_complete_week()
    lines = synthetic_lines(n_lines, n_skus, weeks, end_week=end_week)
    stamps = pd.to_datetime(lines["ordered_at"])
    last_week = stamps >= end_week
    history, increment = lines.loc[~last_week], lines.loc[last_week]
    params = {"lines": n_lines, "skus": n_skus}
    slowest = 0.0
    with throwaway_database(config) as database, workdir() as directory:
        settings = settings_from_env(app_env(database, directory, "http://127.0.0.1:8139"))
        platform = build_platform(settings)
        try:
            tenant = create_tenant(platform, database, org_name=f"Scale {n_lines}")
            bulk = csv_gz(history)
            with recorder.measure(
                "ingest_bulk", **params, upload_lines=len(history), gz_bytes=len(bulk)
            ) as record:
                record["result"] = ingest(platform, tenant, UploadKind.ORDERS, bulk, "history.csv.gz")
            with recorder.measure("ingest_reference", **params, stored_lines=len(history)) as record:
                with platform.database.tenant_tx(tenant.org_id) as db:
                    reference = _reference(db, tenant.org_id, increment)
                record["result"] = {
                    "known_order_ids_loaded": len(reference.known_order_ids),
                    "sku_stats_rows": len(reference.sku_stats),
                }
            weekly = csv_gz(increment)
            with recorder.measure(
                "ingest_incremental", **params, upload_lines=len(increment), stored_lines=len(history)
            ) as record:
                record["result"] = ingest(platform, tenant, UploadKind.ORDERS, weekly, "week.csv.gz")
            with recorder.measure("rebuild_demand", **params, stored_lines=n_lines) as record:
                record["result"] = uploads.rebuild_demand(platform.database, tenant.org_id, now=utcnow())
            slowest = max(m["wall_s"] for m in recorder.measurements if m["params"].get("lines") == n_lines)
            if n_skus in config["scale"]["proposal_skus"] and slowest <= config["step_limit_seconds"]:
                run_id = prepare_forecast(recorder, platform, tenant, families, params)
                skus = sorted(lines["sku"].unique())
                ingest(platform, tenant, UploadKind.INVENTORY, inventory_bytes(skus, end_week), "stock.csv")
                with recorder.measure(
                    "build_proposal", **params, sample_paths=settings.decision_sample_paths
                ) as record:
                    with platform.database.transaction() as db:
                        proposal = orders.build_proposal(
                            db,
                            settings,
                            tenant.org_id,
                            run_id=run_id,
                            created_by=tenant.user_id,
                            actor=Actor(user_id=tenant.user_id),
                            now=utcnow(),
                        )
                        totals = dict(proposal.totals or {})
                    record["result"] = {"lines": totals.get("lines"), "skipped": totals.get("skipped_count")}
                slowest = max(slowest, record["wall_s"])
        finally:
            platform.database.dispose()
    return slowest


def _reference(db: Any, org_id: uuid.UUID, upload: pd.DataFrame) -> Any:
    """The reference as the ingest builds it: restricted to the upload's order ids and SKUs where the code
    supports that (after the fix), else everything the tenant has (before)."""
    try:
        return uploads.ingest_reference(
            db, org_id, order_ids=set(upload["order_id"].astype(str)), skus=set(upload["sku"].astype(str))
        )
    except TypeError:
        return uploads.ingest_reference(db, org_id)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--label", default=None, help="suffix of the result file (e.g. before, after)")
    parser.add_argument("--sizes", default=None, help="comma-separated lines:skus pairs (overrides config)")
    args = parser.parse_args()
    config = load_config()
    sizes = (
        [{"lines": int(a), "skus": int(b)} for a, b in (pair.split(":") for pair in args.sizes.split(","))]
        if args.sizes
        else config["scale"]["sizes"]
    )
    recorder = Recorder("scale", config)
    for size in sizes:
        slowest = run_size(recorder, config, size["lines"], size["skus"], config["scale"]["families"])
        if slowest > config["step_limit_seconds"]:
            note = f"stopped after {size}: a step took {slowest:.1f} s (> {config['step_limit_seconds']} s)"
            recorder.notes.append(note)
            log(note)
            break
    recorder.write({"sizes": sizes}, label=args.label)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
