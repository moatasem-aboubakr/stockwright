"""Stage ``prepare``: clean -> weekly panel -> SKU filter -> tenants, lead times, costs (PREREGISTRATION §2).

Outputs (``prepare/``):

- ``order_lines.parquet``: cleaned OrderLines (all SKUs; the ingest-fault study in ``ops`` uses them);
- ``demand.parquet``: the weekly Demand panel of the selected SKUs (full history to the panel end);
- ``skus.parquet``: one row per selected SKU: tenant, class at the first origin, first sale week, simulated
  unit cost and price, lead-time profile;
- ``cleaning_report.json`` and ``summary.json`` (counts, class mix, expected-vs-observed values).
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from experiments.pipeline.config import ExperimentConfig
from experiments.pipeline.deviations import Deviation
from experiments.pipeline.runctx import RunContext, RunError, StageRecord, write_json, write_parquet
from experiments.pipeline.synthetic import make_raw_order_lines
from stockwright.ml.constants import week_floor
from stockwright.ml.data.classify import classify, sku_filter
from stockwright.ml.data.cleaning import clean_online_retail
from stockwright.ml.data.weekly import to_weekly
from stockwright.ml.decision import LeadTime


def tenant_of(sku: str, n_tenants: int = 3) -> str:
    """Pre-registered synthetic tenancy: ``T{int(sha256(stock_code)[:8], 16) % 3}`` (PREREGISTRATION §2.3)."""
    return f"T{int(hashlib.sha256(sku.encode()).hexdigest()[:8], 16) % n_tenants}"


def subset_skus(skus: list[str], max_skus: int | None) -> list[str]:
    """Deterministic subset for smoke runs: the first ``max_skus`` SKUs in SHA-256 order (spreads tenants)."""
    if max_skus is None or len(skus) <= max_skus:
        return sorted(skus)
    ranked = sorted(skus, key=lambda s: hashlib.sha256(f"subset/{s}".encode()).hexdigest())
    return sorted(ranked[:max_skus])


def unit_prices(lines: pd.DataFrame, cutoff: pd.Timestamp) -> pd.Series:
    """Median line unit price per SKU over lines in weeks up to and including ``cutoff``."""
    weeks = week_floor(lines["ordered_at"])
    before = lines.loc[np.asarray(weeks <= cutoff)]
    return before.groupby("sku")["unit_price"].median().rename("unit_price")


def _compare_expected(
    record: StageRecord, config: ExperimentConfig, n_selected: int, classes: dict[str, int], report: Any
) -> None:
    cal = config.calendar
    expected_count = config.sku_filter.expected_count
    if expected_count is not None and n_selected != expected_count:
        record.deviate(
            Deviation(
                id="sku_filter_count",
                kind="data",
                section="2.2",
                description=(
                    "The SKU filter recomputed by the pipeline selects a different number of SKUs than the "
                    "count computed at freeze time; the pipeline follows the library's recomputation."
                ),
                expected=expected_count,
                observed=n_selected,
            )
        )
    if config.sku_filter.expected_classes and classes != config.sku_filter.expected_classes:
        record.deviate(
            Deviation(
                id="sku_class_counts",
                kind="data",
                section="2.2",
                description="Syntetos-Boylan class counts of the selected SKUs at the first origin differ.",
                expected=config.sku_filter.expected_classes,
                observed=classes,
            )
        )
    observed_panel = (report.panel_start, report.panel_end, tuple(report.closed_weeks))
    expected_panel = (cal.expected_panel_start, cal.expected_panel_end, cal.expected_closures)
    if observed_panel != expected_panel:
        record.deviate(
            Deviation(
                id="panel_calendar",
                kind="data",
                section="2.1",
                description="Panel bounds or closure weeks differ from the pre-registered calendar.",
                expected=[str(x) for x in expected_panel],
                observed=[str(x) for x in observed_panel],
            )
        )


def _input_file(ctx: RunContext, record: StageRecord, input_path: Path | None, *, synthetic: bool) -> Path:
    """The raw order-line parquet: the given file, or the synthetic fixture written into the run."""
    if synthetic:
        source = ctx.stage_dir("inputs") / "synthetic_order_lines.parquet"
        write_parquet(source, make_raw_order_lines(ctx.config.synthetic_skus, seed=ctx.config.seed))
        ctx.add_input(record, source)
        record.deviate(
            Deviation(
                id="synthetic_input",
                kind="synthetic_input",
                section="2",
                description="Input is the seeded synthetic order-line fixture, not UCI Online Retail II.",
            )
        )
        return source
    if input_path is None or not input_path.is_file():
        raise RunError(f"input {input_path} does not exist; run experiments/fetch_data.py first")
    ctx.add_input(record, input_path, external=True)
    return input_path


def sku_table(
    config: ExperimentConfig,
    selected: list[str],
    *,
    demand: pd.DataFrame,
    classes: pd.Series,
    prices: pd.Series,
) -> pd.DataFrame:
    """Tenant, class at the first origin, first sale week, simulated price and cost, lead-time profile."""
    tenancy = config.tenancy
    profiles = {p.tenant: p for p in tenancy.profiles}
    tenants = [tenant_of(s, tenancy.n_tenants) for s in selected]
    price = prices.reindex(selected).to_numpy(dtype=np.float64)
    return pd.DataFrame(
        {
            "sku": selected,
            "tenant": tenants,
            "cls": classes.reindex(selected).to_numpy(),
            "first_week": demand.groupby("sku")["week"]
            .min()
            .reindex(selected)
            .to_numpy(dtype="datetime64[ns]"),
            "unit_price": price,
            "unit_cost": tenancy.unit_cost_factor * price,
            "lead_time_mean_weeks": [profiles[t].lead_time_mean_weeks for t in tenants],
            "lead_time_cv": [profiles[t].lead_time_cv for t in tenants],
        }
    )


def lead_time_summary(config: ExperimentConfig) -> dict[str, dict[str, Any]]:
    """Nominal and effective (discretised, truncated) lead-time profile of every tenant."""
    tenancy = config.tenancy
    summary = {}
    for p in tenancy.profiles:
        lead = LeadTime(p.lead_time_mean_weeks, p.lead_time_cv, tenancy.lead_time_max_weeks)
        summary[p.tenant] = {
            "profile": p.profile,
            "nominal_mean_weeks": p.lead_time_mean_weeks,
            "cv": p.lead_time_cv,
            "effective_mean_weeks": lead.mean,
            "pmf": lead.pmf().round(6).tolist(),
        }
    return summary


def run_prepare(ctx: RunContext, *, input_path: Path | None, synthetic: bool, force: bool = False) -> None:
    config = ctx.config
    if ctx.is_complete("prepare") and not force:
        print("prepare: already complete (use --force to recompute)")
        return
    if synthetic == (input_path is not None):
        raise RunError("prepare needs exactly one of --input PATH or --synthetic")
    params = {"synthetic": synthetic, "input": None if input_path is None else input_path.name}
    with ctx.stage("prepare", params=params) as record:
        out = ctx.stage_dir("prepare")
        source = _input_file(ctx, record, input_path, synthetic=synthetic)
        raw = pd.read_parquet(source)

        lines, report = clean_online_retail(raw)
        write_json(out / "cleaning_report.json", report.to_dict())
        demand_all = to_weekly(lines, panel_end=report.panel_end, closures=set(report.closed_weeks))
        cutoff = config.calendar.first_origin
        eligible = sku_filter(
            demand_all, cutoff, config.sku_filter.min_history_weeks, config.sku_filter.min_nonzero_weeks
        )
        eligible_classes = classify(demand_all.loc[demand_all["sku"].isin(eligible)], cutoff)
        class_counts = {str(k): int(v) for k, v in eligible_classes.value_counts().sort_index().items()}
        if not synthetic:
            _compare_expected(record, config, len(eligible), class_counts, report)

        selected = subset_skus(eligible, config.sku_filter.max_skus)
        if len(selected) < len(eligible):
            record.deviate(
                Deviation(
                    id="smoke_sku_subset",
                    kind="smoke_mode",
                    section="2.2",
                    description="Only a deterministic subset of the filtered SKUs is used (smoke run).",
                    expected=len(eligible),
                    observed=len(selected),
                )
            )
        if not selected:
            raise RunError("no SKU passes the pre-registered filter")
        origins = config.calendar.origins
        last_target = origins[-1] + pd.Timedelta(weeks=config.calendar.horizon)
        if last_target > report.panel_end:
            raise RunError(f"the last origin's horizon ends {last_target.date()}, after the panel end")

        demand = demand_all.loc[demand_all["sku"].isin(selected)].reset_index(drop=True)
        prices = unit_prices(lines, cutoff).reindex(selected)
        if prices.isna().any():
            raise RunError(
                f"SKUs without a price before the first origin: {list(prices.index[prices.isna()])}"
            )
        skus = sku_table(config, selected, demand=demand, classes=eligible_classes, prices=prices)

        write_parquet(out / "order_lines.parquet", lines)
        write_parquet(out / "demand.parquet", demand)
        write_parquet(out / "skus.parquet", skus)
        lead_times = lead_time_summary(config)
        summary = {
            "input_rows": report.input_rows,
            "clean_rows": report.output_rows,
            "panel_start": str(report.panel_start.date()),
            "panel_end": str(report.panel_end.date()),
            "closed_weeks": [str(w.date()) for w in report.closed_weeks],
            "panel_skus": int(demand_all["sku"].nunique()),
            "panel_rows": len(demand_all),
            "filter_cutoff": str(cutoff.date()),
            "filtered_skus": len(eligible),
            "expected_filtered_skus": config.sku_filter.expected_count,
            "filtered_classes": class_counts,
            "expected_classes": config.sku_filter.expected_classes,
            "selected_skus": len(selected),
            "skus_per_tenant": {
                str(k): int(v) for k, v in skus["tenant"].value_counts().sort_index().items()
            },
            "origins": [str(o.date()) for o in origins],
            "periods": {str(o.date()): config.calendar.period_of(k) for k, o in enumerate(origins)},
            "lead_times": lead_times,
            "synthetic": synthetic,
        }
        write_json(out / "summary.json", summary)
        record.summary = {k: summary[k] for k in ("filtered_skus", "selected_skus", "skus_per_tenant")}
        for name in (
            "cleaning_report.json",
            "summary.json",
            "order_lines.parquet",
            "demand.parquet",
            "skus.parquet",
        ):
            ctx.add_output(record, out / name)
        print(f"prepare: {len(eligible)} SKUs pass the filter, {len(selected)} selected")


def load_prepared(ctx: RunContext) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The selected SKUs' Demand panel and SKU table written by ``prepare``."""
    ctx.require("prepare")
    out = ctx.root / "prepare"
    return pd.read_parquet(out / "demand.parquet"), pd.read_parquet(out / "skus.parquet")
