"""Stage ``ops``: injected ingest faults and the cost of a weekly cycle (PREREGISTRATION H5).

Ingest faults: the cleaned order lines of the last ``upload_weeks`` weeks are rendered as a CSV-style upload
(every cell a string) and validated with :func:`stockwright.ml.data.contracts.validate_order_lines`, with the
earlier lines as the tenant's ingest reference. Each trial injects one fault type at a seeded position:

- ``unit_x1000_batch``: quantities of a block of consecutive rows multiplied by 1,000;
- ``duplicated_invoices``: every line of a few orders appended again;
- ``shifted_date_column``: the dates of a block of rows shifted by one of the configured offsets;
- ``schema_drift``: a renamed, dropped, unexpected or duplicated column (the file must be rejected);
- ``negative_quantity_burst``: a share of the rows turned negative.

A trial counts as caught when the file is rejected or every injected row is quarantined. Rows quarantined
without being injected, beyond those already quarantined in the clean upload, are reported as collateral
(cancellation matching legitimately removes the sale a
negative row cancels).

Weekly cycle: in a fresh child process (so its peak RSS is its own), for the largest tenant at the last
origin: refit the champion, forecast, calibrate on the stored residual window, sample paths, compute S and
propose orders. Wall time per step and the child's peak RSS are recorded with the host and its load.

H5's third part, automatic rollback within 60 s of a coverage breach, is not evaluated here or anywhere else
in the project. The product detects a breach only inside a weekly-cycle job and rolls back in the same
transaction, so the delay from a breach to its rollback is set by when the next cycle runs; the product tests
check that a breach rolls the champion back and queues the notices, not how long that takes
(PREREGISTRATION D18).
"""

from __future__ import annotations

import multiprocessing as mp
import time
from collections.abc import Callable
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from experiments.pipeline.config import ExperimentConfig, OpsConfig, parse_config
from experiments.pipeline.deviations import Deviation
from experiments.pipeline.runctx import (
    RunContext,
    RunError,
    host_info,
    json_safe,
    load_average,
    peak_rss_bytes,
    read_json,
    write_json,
    write_parquet,
)
from experiments.pipeline.scoring import load_scoring
from stockwright.ml.backtest import calibration_window
from stockwright.ml.calibration import CAL_SCALE_COLUMN, Calibrator
from stockwright.ml.constants import LEVELS, level_cols, week_floor
from stockwright.ml.data.contracts import IngestReference, validate_order_lines
from stockwright.ml.decision import CostParameters, LeadTime, order_up_to, propose_orders
from stockwright.ml.models import build
from stockwright.ml.paths import lag1_autocorrelation, sample_paths
from stockwright.ml.stats import clopper_pearson

FAULTS = (
    "unit_x1000_batch",
    "duplicated_invoices",
    "shifted_date_column",
    "schema_drift",
    "negative_quantity_burst",
)
SCHEMA_MUTATIONS = ("rename", "drop", "unexpected", "duplicate")


def as_upload(lines: pd.DataFrame) -> pd.DataFrame:
    """OrderLines rendered the way a CSV upload arrives: every cell a string."""
    return pd.DataFrame(
        {
            "order_id": lines["order_id"].astype(str).to_numpy(),
            "sku": lines["sku"].astype(str).to_numpy(),
            "ordered_at": pd.to_datetime(lines["ordered_at"]).dt.strftime("%Y-%m-%dT%H:%M:%S").to_numpy(),
            "quantity": lines["quantity"].map("{:g}".format).to_numpy(),
            "unit_price": lines["unit_price"].map("{:g}".format).to_numpy(),
            "customer_id": lines["customer_id"].astype(str).to_numpy(),
        }
    )


def _block(n: int, size: int, rng: np.random.Generator) -> np.ndarray:
    size = max(1, min(size, n // 4))
    start = int(rng.integers(0, max(1, n - size)))
    return np.arange(start, start + size)


def inject(
    fault: str, upload: pd.DataFrame, rng: np.random.Generator, ops: OpsConfig, trial: int
) -> tuple[pd.DataFrame, np.ndarray, str]:
    """Return the faulty upload, the 0-based positions of injected rows (empty for schema drift), a label."""
    frame = upload.copy()
    n = len(frame)
    if fault == "unit_x1000_batch":
        rows = _block(n, ops.block_rows, rng)
        frame.loc[rows, "quantity"] = (frame.loc[rows, "quantity"].astype(float) * 1000).map("{:g}".format)
        return frame, rows, f"{rows.size} rows x1000"
    if fault == "duplicated_invoices":
        orders = frame["order_id"].drop_duplicates().to_numpy()
        chosen = rng.choice(orders, size=min(ops.duplicate_orders, orders.size), replace=False)
        copies = frame.loc[frame["order_id"].isin(chosen)]
        faulty = pd.concat([frame, copies], ignore_index=True)
        return faulty, np.arange(n, n + len(copies)), f"{chosen.size} orders ({len(copies)} lines) repeated"
    if fault == "shifted_date_column":
        rows = _block(n, ops.block_rows, rng)
        offset = ops.date_offsets_days[trial % len(ops.date_offsets_days)]
        shifted = pd.to_datetime(frame.loc[rows, "ordered_at"]) + pd.Timedelta(days=offset)
        frame.loc[rows, "ordered_at"] = shifted.dt.strftime("%Y-%m-%dT%H:%M:%S")
        return frame, rows, f"{rows.size} rows shifted {offset:+d} days"
    if fault == "schema_drift":
        mutation = SCHEMA_MUTATIONS[trial % len(SCHEMA_MUTATIONS)]
        if mutation == "rename":
            frame = frame.rename(columns={"unit_price": "price"})
        elif mutation == "drop":
            frame = frame.drop(columns="quantity")
        elif mutation == "unexpected":
            frame["discount_code"] = "X"
        else:
            frame = pd.concat([frame, frame[["sku"]]], axis=1)
        return frame, np.array([], dtype=np.int64), mutation
    if fault == "negative_quantity_burst":
        rows = np.sort(rng.choice(n, size=max(10, int(ops.burst_share * n)), replace=False))
        frame.loc[rows, "quantity"] = "-" + frame.loc[rows, "quantity"].astype(str)
        return frame, rows, f"{rows.size} rows negated"
    raise ValueError(f"unknown fault {fault!r}")


def fault_trials(
    lines: pd.DataFrame, config: ExperimentConfig, rng_for: Callable[..., np.random.Generator]
) -> pd.DataFrame:
    """Run every fault type ``n_trials`` times on the upload window; one row per trial plus a clean "
    "baseline."""
    ops = config.ops
    weeks = week_floor(lines["ordered_at"])
    last_week = pd.Timestamp(weeks.max())
    window_start = last_week - pd.Timedelta(weeks=ops.upload_weeks - 1)
    in_window = np.asarray(weeks >= window_start)
    history, window = lines.loc[~in_window], lines.loc[in_window].reset_index(drop=True)
    if window.empty or history.empty:
        raise RunError("the upload window or its reference history is empty")
    reference = IngestReference.from_order_lines(history)
    as_of = last_week + pd.Timedelta(days=7)
    upload = as_upload(window)
    rows: list[dict[str, Any]] = []
    clean = validate_order_lines(upload, reference=reference, as_of=as_of)
    baseline = {int(i) - 1 for i in clean.quarantined["row_number"]}
    rows.append(
        {
            "fault": "none",
            "trial": 0,
            "detail": f"{len(upload)} clean rows",
            "injected_rows": 0,
            "caught_rows": 0,
            "rejected": clean.rejected,
            "caught": not clean.rejected,
            "collateral_rows": len(clean.quarantined),
            "warnings": ",".join(str(w.code) for w in clean.warnings),
            "seconds": float("nan"),
        }
    )
    for fault in FAULTS:
        for trial in range(ops.n_trials):
            faulty, injected, detail = inject(fault, upload, rng_for("ops", fault, trial), ops, trial)
            start = time.perf_counter()
            result = validate_order_lines(faulty, reference=reference, as_of=as_of)
            seconds = time.perf_counter() - start
            quarantined = (
                set(result.quarantined["row_number"].astype(int) - 1) if not result.rejected else set()
            )
            injected_set = {int(i) for i in injected}
            caught_rows = len(injected_set & quarantined)
            caught = result.rejected or (bool(injected_set) and caught_rows == len(injected_set))
            rows.append(
                {
                    "fault": fault,
                    "trial": trial,
                    "detail": detail,
                    "injected_rows": len(injected_set),
                    "caught_rows": caught_rows,
                    "rejected": result.rejected,
                    "caught": bool(caught),
                    "collateral_rows": len(quarantined - injected_set - baseline),
                    "warnings": ",".join(str(w.code) for w in result.warnings),
                    "seconds": seconds,
                }
            )
    return pd.DataFrame(rows)


def summarise_faults(trials: pd.DataFrame) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for fault in FAULTS:
        sub = trials.loc[trials["fault"] == fault]
        k, n = int(sub["caught"].sum()), len(sub)
        injected = int(sub["injected_rows"].sum())
        summary[fault] = {
            "trials": n,
            "caught_trials": k,
            "catch_rate": k / n if n else None,
            "ci95": clopper_pearson(k, n, 0.95) if n else None,
            "rows_injected": injected,
            "rows_caught": int(sub["caught_rows"].sum()),
            "files_rejected": int(sub["rejected"].sum()),
            "collateral_rows": int(sub["collateral_rows"].sum()),
        }
    baseline = trials.loc[trials["fault"] == "none"].iloc[0]
    return {
        "faults": summary,
        "clean_upload": {
            "rows": int(str(baseline["detail"]).split()[0]),
            "quarantined_rows": int(baseline["collateral_rows"]),
            "rejected": bool(baseline["rejected"]),
        },
        "pass": all(v["catch_rate"] == 1.0 for v in summary.values()),
        "criterion": "100% of injected faults quarantined (every injected row) or the file rejected",
    }


# ------------------------------------------------------------------------------------------- weekly cycle


def weekly_cycle(run_root: Path, tenant: str, model_label: str) -> dict[str, Any]:
    """One weekly cycle for ``tenant`` at the last origin; returns timings (runs inside the child process)."""
    config = parse_config(read_json(run_root / "run.json")["config"])
    timings: dict[str, float] = {}
    start_all = time.perf_counter()

    def tick(name: str, since: float) -> float:
        now = time.perf_counter()
        timings[name] = round(now - since, 4)
        return now

    t = time.perf_counter()
    demand = pd.read_parquet(run_root / "prepare" / "demand.parquet")
    skus_table = pd.read_parquet(run_root / "prepare" / "skus.parquet")
    table = skus_table.loc[skus_table["tenant"] == tenant].sort_values("sku")
    demand = demand.loc[demand["sku"].isin(table["sku"])].reset_index(drop=True)
    raw = pd.read_parquet(run_root / "forecasts" / "raw" / tenant / f"{model_label}.parquet")
    selection = read_json(run_root / "calibration" / "selection.json")
    t = tick("load", t)

    origin = config.calendar.origins[-1]
    model_config = config.model(model_label)
    history = demand.loc[demand["week"] <= origin]
    params = dict(model_config.params)
    model = build(model_config.name, **params)
    model.fit(history, origin)
    t = tick("fit", t)
    forecast = model.predict(history, origin, config.calendar.horizon, LEVELS)
    t = tick("predict", t)
    classes_frame = raw.loc[raw["origin"] == origin, ["sku", "cls", CAL_SCALE_COLUMN]].drop_duplicates("sku")
    classes = dict(zip(classes_frame["sku"], classes_frame["cls"], strict=True))
    scales = dict(zip(classes_frame["sku"], classes_frame[CAL_SCALE_COLUMN], strict=True))
    residuals = calibration_window(raw, origin, config.calendar.origins, config.backtest.calibration_window)
    calibrator = Calibrator(
        selection["selected_variant"], LEVELS, config.backtest.min_bin_size, config.backtest.tracking_step
    ).fit(residuals)
    calibrated = calibrator.apply(forecast, classes, scales)
    t = tick("calibrate", t)

    skus = table["sku"].tolist()
    block = calibrated.set_index(["sku", "h"]).sort_index()
    cube = (
        block.reindex(pd.MultiIndex.from_product([skus, range(1, config.calendar.horizon + 1)]))[
            level_cols(LEVELS)
        ]
        .to_numpy(dtype=np.float64)
        .reshape(len(skus), config.calendar.horizon, len(LEVELS))
    )
    wide = history.pivot_table(index="sku", columns="week", values="y", aggfunc="first").reindex(skus)
    rng = np.random.default_rng(config.seed)
    rho = lag1_autocorrelation(
        wide.to_numpy(dtype=np.float64), shrinkage=config.decisions.autocorrelation_shrinkage
    )
    paths = sample_paths(cube, LEVELS, rho, config.decisions.n_paths, rng)
    profile = config.tenancy.profile(tenant)
    lead_time = LeadTime(
        profile.lead_time_mean_weeks, profile.lead_time_cv, config.tenancy.lead_time_max_weeks
    )
    target = order_up_to(
        paths, lead_time, config.decisions.review_period, config.ops.weekly_cycle_service_level, rng
    )
    t = tick("order_up_to", t)
    costs = CostParameters(
        unit_cost=table["unit_cost"].to_numpy(dtype=np.float64),
        unit_price=table["unit_price"].to_numpy(dtype=np.float64),
        holding_rate=config.tenancy.holding_rate,
    )
    position = np.ceil(wide.iloc[:, -8:].mean(axis=1).fillna(0.0).to_numpy(dtype=np.float64))
    plan = propose_orders(target.level, position, target.demand, costs=costs)
    tick("propose_orders", t)
    timings["total"] = round(time.perf_counter() - start_all, 4)
    return {
        "tenant": tenant,
        "model": model_label,
        "origin": str(origin.date()),
        "n_skus": len(skus),
        "n_paths": config.decisions.n_paths,
        "timings_seconds": timings,
        "steps": list(timings),
        "orders_proposed": int((plan.quantity > 0).sum()),
    }


def _child(conn: Connection, run_root: str, tenant: str, model_label: str) -> None:
    try:
        result = weekly_cycle(Path(run_root), tenant, model_label)
        result["peak_rss_bytes"] = peak_rss_bytes()
        conn.send({"ok": True, "result": result})
    except Exception as exc:  # report any failure to the parent instead of dying silently
        conn.send({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
    finally:
        conn.close()


def measure_weekly_cycle(
    run_root: Path, tenant: str, model_label: str, timeout: float = 3600.0
) -> dict[str, Any]:
    context = mp.get_context("spawn")
    parent, child = context.Pipe(duplex=False)
    process = context.Process(target=_child, args=(child, str(run_root), tenant, model_label))
    load_start = load_average()
    start = time.perf_counter()
    process.start()
    child.close()
    message: dict[str, Any] | None = parent.recv() if parent.poll(timeout) else None
    process.join(timeout=60)
    if process.is_alive():
        process.kill()
    if message is None:
        raise RunError("the weekly-cycle child process produced no result")
    if not message["ok"]:
        raise RunError(f"weekly cycle failed: {message['error']}")
    result: dict[str, Any] = message["result"]
    result["wall_seconds_including_spawn"] = round(time.perf_counter() - start, 3)
    result["host"] = {**host_info(), "load_average_start": load_start, "load_average_end": load_average()}
    return result


def cycle_model(config: ExperimentConfig, champions: dict[str, Any], tenant: str) -> tuple[str, str | None]:
    """The tenant's champion, or its best non-foundation model when the champion needs foundation weights.

    The analysis process has no GPU and no foundation-model weights, so a foundation champion is replaced by
    the next model in the tenant's selection-SQL ranking and the substitution is recorded.
    """
    champion = str(champions["tenant_champions"][tenant])
    if not config.model(champion).tsfm:
        return champion, None
    ranking = champions["selection_sql_by_tenant"][tenant]
    for label in sorted(ranking, key=lambda m: ranking[m]):
        if not config.model(label).tsfm:
            return label, f"champion {champion} needs foundation weights; timed with {label} instead"
    raise RunError(f"tenant {tenant} has no non-foundation model to time the weekly cycle with")


def run_ops(ctx: RunContext, *, force: bool = False) -> None:
    config = ctx.config
    ctx.require("scoring")
    if ctx.is_complete("ops") and not force:
        print("ops: already complete (use --force to recompute)")
        return
    champions = load_scoring(ctx)["champions"]
    with ctx.stage("ops") as record:
        out = ctx.stage_dir("ops")
        lines = pd.read_parquet(ctx.root / "prepare" / "order_lines.parquet")
        trials = fault_trials(lines, config, ctx.rng)
        write_parquet(out / "fault_trials.parquet", trials)
        faults = summarise_faults(trials)
        skus = pd.read_parquet(ctx.root / "prepare" / "skus.parquet")
        tenant = str(skus["tenant"].value_counts().sort_index().idxmax())
        model, note = cycle_model(config, champions, tenant)
        cycle = measure_weekly_cycle(ctx.root, tenant, model)
        cycle["note"] = note
        h5 = {
            "ingest_faults": faults,
            "weekly_cycle": cycle,
            "rollback": {
                "status": "not_evaluated_here",
                "reason": (
                    "not measured: a breach is detected only inside a weekly-cycle job, so its delay is set "
                    "by the cycle schedule; product tests check that rollback happens, not its latency"
                ),
            },
            "pass_ingest": faults["pass"],
        }
        record.deviate(
            Deviation(
                id="h5_rollback_out_of_scope",
                kind="missing_output",
                section="8 (H5)",
                description=(
                    "The offline pipeline measures the ingest-fault and weekly-cycle parts of H5. The "
                    "60-second rollback after a coverage breach is not measured anywhere: breaches are "
                    "detected only inside weekly-cycle jobs, so the delay depends on the cycle schedule "
                    "(PREREGISTRATION D18)."
                ),
            )
        )
        write_json(out / "h5.json", json_safe(h5))
        for name in ("fault_trials.parquet", "h5.json"):
            ctx.add_output(record, out / name)
        record.summary = {
            "h5_ingest_pass": faults["pass"],
            "weekly_cycle_seconds": cycle["timings_seconds"]["total"],
        }
        print(
            f"ops: ingest faults caught: {faults['pass']}; weekly cycle "
            f"{cycle['timings_seconds']['total']:.2f}s"
        )
