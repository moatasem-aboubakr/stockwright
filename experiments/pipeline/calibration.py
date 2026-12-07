"""Stage ``calibration``: the four pre-registered variants per tenant and model, and the variant choice.

For origin k the calibrator is fitted on residuals from the last ``calibration_window`` origins before k whose
target week is at or before k (:func:`stockwright.ml.backtest.calibration_window`), exactly as the backtest
harness does, and applied to the forecasts made at k (PREREGISTRATION §3, §6). Variant ``none`` is the raw
forecast. Output: ``calibration/calibrated/<tenant>/<label>.parquet`` (Scored frame + ``variant``).

The product's variant is chosen on development origins only: per ladder model, mean |coverage - nominal| over
the 80/90/95/98 % central intervals; averaged over models; ties broken by mean SQL (``selection.json``).
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from experiments.pipeline.config import ExperimentConfig
from experiments.pipeline.deviations import Deviation
from experiments.pipeline.forecasts import collect_units
from experiments.pipeline.runctx import RunContext, RunError, json_safe, read_json, write_json, write_parquet
from stockwright.ml.backtest import calibration_window
from stockwright.ml.calibration import CAL_SCALE_COLUMN, Calibrator, Variant
from stockwright.ml.constants import INTERVALS, LEVELS
from stockwright.ml.metrics import summarise


def calibrate_unit(raw: pd.DataFrame, config: ExperimentConfig) -> pd.DataFrame:
    """All configured variants for one (tenant, model) raw Scored frame."""
    origins = config.calendar.origins
    bt = config.backtest
    pieces: list[pd.DataFrame] = []
    for variant in bt.variants:
        for origin in origins:
            current = raw.loc[raw["origin"] == origin]
            if current.empty:
                continue
            if variant == "none":
                pieces.append(current.assign(variant=variant))
                continue
            residuals = calibration_window(raw, origin, origins, bt.calibration_window)
            if residuals.empty:
                continue
            calibrator = Calibrator(variant, LEVELS, bt.min_bin_size, bt.tracking_step).fit(residuals)
            classes = dict(zip(current["sku"], current["cls"], strict=True))
            scales = dict(zip(current["sku"], current[CAL_SCALE_COLUMN], strict=True))
            pieces.append(calibrator.apply(current, classes, scales).assign(variant=variant))
    return pd.concat(pieces, ignore_index=True)


def with_periods(frame: pd.DataFrame, config: ExperimentConfig) -> pd.DataFrame:
    periods = config.calendar.period_frame()
    return frame.merge(periods, on="origin", how="left", validate="many_to_one")


def variant_scores(summary: pd.DataFrame, ladder: list[str]) -> pd.DataFrame:
    """Per variant: mean over ladder models of mean |coverage - nominal| (four intervals) and of SQL."""
    overall = summary.loc[(summary["by"] == "overall") & summary["model"].isin(ladder)]
    wide = overall.pivot_table(index=["variant", "model"], columns="metric", values="value", aggfunc="first")
    errors = pd.DataFrame(
        {f"abs_err_{w}": (wide[f"coverage_{w}"] - w / 100.0).abs() for w in INTERVALS}, index=wide.index
    )
    per_model = pd.DataFrame(
        {"coverage_error": errors.mean(axis=1), "sql": wide["sql"]}, index=wide.index
    ).reset_index()
    scores = per_model.groupby("variant").agg(
        coverage_error=("coverage_error", "mean"), sql=("sql", "mean"), n_models=("model", "nunique")
    )
    return scores.sort_values(["coverage_error", "sql"], kind="stable").reset_index()


def run_calibration(ctx: RunContext, *, force: bool = False) -> None:
    config = ctx.config
    ctx.require("prepare", "forecasts")
    if ctx.is_complete("calibration") and not force:
        print("calibration: already complete (use --force to recompute)")
        return
    with ctx.stage("calibration") as record:
        frames, missing = collect_units(ctx)
        for (tenant, label), reason in sorted(missing.items()):
            record.deviate(
                Deviation(
                    id=f"missing_forecasts_{label}_{tenant}",
                    kind="missing_output",
                    section="4",
                    description=f"No forecasts for {label} in tenant {tenant}: {reason}.",
                    observed=reason,
                )
            )
        if not frames:
            raise RunError("no completed forecast unit to calibrate")
        out = ctx.stage_dir("calibration")
        for (tenant, label), raw in sorted(frames.items()):
            calibrated = calibrate_unit(raw, config)
            path = out / "calibrated" / tenant / f"{label}.parquet"
            write_parquet(path, calibrated)
            ctx.add_output(record, path)
            print(f"calibration: {tenant}/{label} -> {len(calibrated)} rows")

        ladder = [m.label for m in config.ladder]
        # Pool the development rows of every tenant before choosing (one variant for the product).
        pooled = _pooled_development_summary(ctx, frames, config)
        if pooled.empty or not set(pooled["model"]) & set(ladder):
            raise RunError("no development-origin forecasts of a ladder model to choose a variant from")
        scores = variant_scores(pooled, ladder)
        chosen: Variant = scores.iloc[0]["variant"]
        selection: dict[str, Any] = {
            "selected_variant": chosen,
            "criterion": "mean |coverage - nominal| over 80/90/95/98% intervals, development "
            "origins with target weeks up to the first confirmation origin; ties: SQL",
            "selection_cutoff": config.calendar.selection_cutoff.date().isoformat(),
            "scores": scores.to_dict(orient="records"),
            "ladder_models_scored": sorted(set(pooled["model"]) & set(ladder)),
        }
        write_json(out / "selection.json", json_safe(selection))
        ctx.add_output(record, out / "selection.json")
        record.summary = {"selected_variant": chosen, "units": len(frames)}
        print(f"calibration: selected variant {chosen!r}")


def selection_rows(frame: pd.DataFrame, config: ExperimentConfig) -> pd.DataFrame:
    """Rows a choice may use: development origins, target weeks at or before ``calendar.selection_cutoff``.

    Development origins forecast up to ``horizon`` weeks ahead, so without the cutoff their actuals would
    include target weeks that the confirmation window scores.
    """
    keep = (frame["period"] == "development") & (frame["week"] <= config.calendar.selection_cutoff)
    return frame.loc[keep]


def _pooled_development_summary(
    ctx: RunContext, frames: dict[tuple[str, str], pd.DataFrame], config: ExperimentConfig
) -> pd.DataFrame:
    """Metric summary of the selection rows (``selection_rows``), pooled over tenants, per model and
    variant."""
    out = ctx.root / "calibration" / "calibrated"
    by_model: dict[str, list[pd.DataFrame]] = {}
    for tenant, label in frames:
        frame = with_periods(pd.read_parquet(out / tenant / f"{label}.parquet"), config)
        dev = selection_rows(frame, config).drop(columns="period")
        by_model.setdefault(label, []).append(dev)
    tables = []
    for pieces in by_model.values():
        dev = pd.concat(pieces, ignore_index=True)
        if not dev.empty:
            tables.append(summarise(dev, LEVELS))
    return pd.concat(tables, ignore_index=True) if tables else pd.DataFrame(columns=["model", "variant"])


def load_selection(ctx: RunContext) -> dict[str, Any]:
    ctx.require("calibration")
    selection: dict[str, Any] = read_json(ctx.root / "calibration" / "selection.json")
    return selection
