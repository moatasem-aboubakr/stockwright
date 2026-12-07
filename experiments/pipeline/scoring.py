"""Stage ``scoring``: metrics, champion selection and the paired statistics of H2 and H3.

Development origins (PREREGISTRATION §3: 9-20 in the full protocol) are the only ones used for choices
(calibration variant, champion); confirmation origins (21-24) give the headline numbers. Every table carries a
``period`` column and the two are never pooled.

Outputs (``scoring/``):

- ``metrics.parquet``: :func:`stockwright.ml.metrics.summarise` per period, model and variant (overall, per
  horizon, per class, per tenant);
- ``per_sku.parquet``: per tenant, SKU, model, variant and period, mean SQL and interval coverage, with the
  SKU's class at the period's first origin (the resampling unit of every bootstrap);
- ``loss_by_origin.parquet``: per-origin SKU SQL averaged over horizons (the gate's loss matrices);
- ``origin_horizon.parquet``: per origin and horizon, SKU-mean SQL (for the supplementary DM-HLN tests);
- ``champions.json``, ``h2.json``, ``h3.json``, ``wilcoxon.parquet``, ``pit.parquet``.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from experiments.pipeline.calibration import load_selection, selection_rows, with_periods
from experiments.pipeline.config import SCORED_PERIODS, ExperimentConfig
from experiments.pipeline.forecasts import expected_units
from experiments.pipeline.runctx import RunContext, RunError, json_safe, read_json, write_json, write_parquet
from stockwright.ml.constants import INTERVALS, LEVELS, SQL_LEVELS, level_col, quantile_matrix
from stockwright.ml.metrics import coverage, pit_values, scaled_quantile_loss, summarise
from stockwright.ml.stats import dm_hln, paired_bootstrap, wilcoxon_holm


def load_model_frames(ctx: RunContext, label: str) -> pd.DataFrame:
    """Calibrated frames of one model for every tenant that has them, with ``tenant`` and ``period``."""
    base = ctx.root / "calibration" / "calibrated"
    pieces = []
    for tenant, unit_label in expected_units(ctx):
        path = base / tenant / f"{label}.parquet"
        if unit_label == label and path.exists():
            pieces.append(pd.read_parquet(path).assign(tenant=tenant))
    if not pieces:
        return pd.DataFrame()
    return with_periods(pd.concat(pieces, ignore_index=True), ctx.config)


def row_metrics(frame: pd.DataFrame) -> pd.DataFrame:
    """Per-row SQL and central-interval coverage (library metrics), aligned with ``frame``."""
    y = frame["y"].to_numpy(dtype=np.float64)
    scale = frame["scale"].to_numpy(dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        sql = scaled_quantile_loss(y, quantile_matrix(frame, SQL_LEVELS), SQL_LEVELS, scale)
    columns: dict[str, np.ndarray] = {"sql": np.where(np.isfinite(sql), sql, np.nan)}
    for width, (lo, hi) in INTERVALS.items():
        columns[f"coverage_{width}"] = coverage(
            y,
            frame[level_col(lo)].to_numpy(dtype=np.float64),
            frame[level_col(hi)].to_numpy(dtype=np.float64),
        )
    return pd.DataFrame(columns, index=frame.index)


def per_sku_table(frame: pd.DataFrame, rows: pd.DataFrame) -> pd.DataFrame:
    keys = ["tenant", "sku", "model", "variant", "period"]
    data = pd.concat([frame[[*keys, "origin", "cls"]], rows], axis=1)
    first_class = (
        data.sort_values("origin", kind="stable").groupby(keys, sort=True)["cls"].first().rename("cls")
    )
    metric_cols = list(rows.columns)
    means = data.groupby(keys, sort=True)[metric_cols].mean()
    counts = data.groupby(keys, sort=True)["sql"].count().rename("n_scored")
    return pd.concat([first_class, means, counts], axis=1).reset_index()


def loss_by_origin(frame: pd.DataFrame, rows: pd.DataFrame) -> pd.DataFrame:
    keys = ["tenant", "sku", "model", "variant", "period", "origin"]
    data = pd.concat([frame[keys], rows[["sql"]]], axis=1)
    return data.groupby(keys, sort=True)["sql"].mean().reset_index()


def origin_horizon(frame: pd.DataFrame, rows: pd.DataFrame) -> pd.DataFrame:
    keys = ["model", "variant", "period", "origin", "h"]
    data = pd.concat([frame[keys], rows[["sql"]]], axis=1)
    return data.groupby(keys, sort=True)["sql"].mean().reset_index()


def choose_champions(
    metrics: pd.DataFrame, selected: str, ladder: list[str], tenants: list[str]
) -> dict[str, Any]:
    """Lowest SQL on the selection rows (``calibration.selection_rows``, summarised with ``period`` set to
    ``selection``) under the selected variant: pooled and per tenant (ladder models only)."""
    dev = metrics.loc[
        (metrics["period"] == "selection")
        & (metrics["variant"] == selected)
        & (metrics["metric"] == "sql")
        & metrics["model"].isin(ladder)
    ]
    overall = dev.loc[dev["by"] == "overall"].set_index("model")["value"].dropna()
    if overall.empty:
        raise RunError("no ladder model has selection-window SQL; cannot choose a champion")
    # Only models with forecasts for every tenant can be the pooled champion.
    per_tenant_rows = dev.loc[dev["by"] == "tenant"]
    complete = per_tenant_rows.groupby("model")["group"].nunique()
    eligible = overall.loc[overall.index.isin(complete.index[complete == len(tenants)])]
    if eligible.empty:
        raise RunError("no ladder model has development forecasts for every tenant")
    pooled = str(eligible.sort_values(kind="stable").index[0])
    by_tenant: dict[str, str] = {}
    table: dict[str, dict[str, float]] = {}
    for tenant in tenants:
        values = per_tenant_rows.loc[per_tenant_rows["group"] == tenant].set_index("model")["value"].dropna()
        if values.empty:
            raise RunError(f"no selection-window SQL for tenant {tenant}")
        by_tenant[tenant] = str(values.sort_values(kind="stable").index[0])
        table[tenant] = {str(k): float(v) for k, v in values.items()}
    return {
        "selected_variant": selected,
        "pooled_champion": pooled,
        "tenant_champions": by_tenant,
        "selection_sql_pooled": {str(k): float(v) for k, v in overall.items()},
        "selection_sql_by_tenant": table,
    }


def _bootstrap(values: np.ndarray, config: ExperimentConfig) -> dict[str, Any]:
    finite = values[np.isfinite(values)]
    if finite.size < 2:
        return {
            "estimate": None,
            "ci_low": None,
            "ci_high": None,
            "n_units": int(finite.size),
            "excludes_zero": None,
        }
    res = paired_bootstrap(
        finite, n=config.scoring.n_bootstrap, seed=config.seed, confidence=config.scoring.confidence
    )
    return {
        "estimate": res.estimate,
        "ci_low": res.ci_low,
        "ci_high": res.ci_high,
        "n_units": res.n_units,
        "n_resamples": res.n_resamples,
        "confidence": res.confidence,
        "excludes_zero": res.excludes_zero,
    }


def sql_table(per_sku: pd.DataFrame, variant: str, period: str, models: list[str]) -> pd.DataFrame:
    """SKU x model table of mean SQL (index ``tenant``/``sku``)."""
    sel = per_sku.loc[
        (per_sku["variant"] == variant) & (per_sku["period"] == period) & per_sku["model"].isin(models)
    ]
    return sel.pivot_table(index=["tenant", "sku"], columns="model", values="sql", aggfunc="first")


def skill_and_win_rate(table: pd.DataFrame, baseline: str, clip: tuple[float, float]) -> pd.DataFrame:
    """fev-style skill score (1 - geometric mean of clipped SQL ratios) and win rate versus the baseline."""
    rows = []
    for model in table.columns:
        if model == baseline:
            continue
        pair = table[[model, baseline]].dropna()
        pair = pair.loc[pair[baseline] > 0]
        if pair.empty:
            continue
        ratio = np.clip(pair[model] / pair[baseline], clip[0], clip[1])
        wins = (pair[model] < pair[baseline]).mean() + 0.5 * (pair[model] == pair[baseline]).mean()
        rows.append(
            {
                "model": model,
                "skill_score": float(1.0 - np.exp(np.log(ratio).mean())),
                "win_rate": float(wins),
                "n_skus": len(pair),
            }
        )
    return pd.DataFrame(rows)


def _score_models(ctx: RunContext, labels: list[str]) -> tuple[dict[str, pd.DataFrame], list[str]]:
    """Score every model's calibrated frames: period metrics, selection-window metrics, per-SKU, per-origin
    and per-horizon tables. Returns the tables and the labels that had forecasts."""
    parts: dict[str, list[pd.DataFrame]] = {
        "metrics": [],
        "selection": [],
        "per_sku": [],
        "loss_by_origin": [],
        "origin_horizon": [],
    }
    present: list[str] = []
    for label in labels:
        frame = load_model_frames(ctx, label)
        if frame.empty:
            continue
        present.append(label)
        frame = frame.loc[frame["period"].isin(SCORED_PERIODS)].reset_index(drop=True)
        rows = row_metrics(frame)
        for period in SCORED_PERIODS:
            part = frame.loc[frame["period"] == period].drop(columns="period")
            if not part.empty:
                parts["metrics"].append(summarise(part, LEVELS).assign(period=period))
        chosen_from = selection_rows(frame, ctx.config).drop(columns="period")
        if not chosen_from.empty:
            parts["selection"].append(summarise(chosen_from, LEVELS).assign(period="selection"))
        parts["per_sku"].append(per_sku_table(frame, rows))
        parts["loss_by_origin"].append(loss_by_origin(frame, rows))
        parts["origin_horizon"].append(origin_horizon(frame, rows))
        print(f"scoring: {label} ({len(frame)} scored rows)")
    if not present:
        raise RunError("no calibrated forecasts to score")
    if not parts["selection"]:
        raise RunError("no development forecasts before the first confirmation origin to choose from")
    return {name: pd.concat(pieces, ignore_index=True) for name, pieces in parts.items()}, present


def run_scoring(ctx: RunContext, *, force: bool = False) -> None:
    config = ctx.config
    ctx.require("calibration")
    if ctx.is_complete("scoring") and not force:
        print("scoring: already complete (use --force to recompute)")
        return
    selected = str(load_selection(ctx)["selected_variant"])
    labels = [m.label for m in config.models]
    ladder = [m.label for m in config.ladder]
    tenants = list(config.tenancy.tenants)
    with ctx.stage("scoring") as record:
        out = ctx.stage_dir("scoring")
        tables, present = _score_models(ctx, labels)
        metrics, selection_metrics = tables["metrics"], tables["selection"]
        per_sku, losses, oh = tables["per_sku"], tables["loss_by_origin"], tables["origin_horizon"]
        for name, table in (
            ("metrics", metrics),
            ("per_sku", per_sku),
            ("loss_by_origin", losses),
            ("origin_horizon", oh),
            ("selection_metrics", selection_metrics),
        ):
            write_parquet(out / f"{name}.parquet", table)
            ctx.add_output(record, out / f"{name}.parquet")

        champions = choose_champions(
            selection_metrics, selected, [m for m in ladder if m in present], tenants
        )
        champions["selection_cutoff"] = config.calendar.selection_cutoff.date().isoformat()
        if config.champion_scope == "pooled":
            champions["tenant_champions"] = dict.fromkeys(tenants, champions["pooled_champion"])
        champions["champion_scope"] = config.champion_scope
        write_json(out / "champions.json", json_safe(champions))

        h3, wilcoxon = hypothesis_h3(per_sku, oh, champions, config, [m for m in ladder if m in present])
        write_json(out / "h3.json", json_safe(h3))
        write_parquet(out / "wilcoxon.parquet", wilcoxon)
        h2 = hypothesis_h2(per_sku, champions, config, present)
        write_json(out / "h2.json", json_safe(h2))
        pit = pit_histogram(ctx, champions, config)
        write_parquet(out / "pit.parquet", pit)
        for name in ("champions.json", "h3.json", "wilcoxon.parquet", "h2.json", "pit.parquet"):
            ctx.add_output(record, out / name)
        record.summary = {
            "selected_variant": selected,
            "pooled_champion": champions["pooled_champion"],
            "tenant_champions": champions["tenant_champions"],
            "h2_pass": h2["pass"],
            "h3_pass": h3["pass"],
        }
        print(
            f"scoring: champion {champions['pooled_champion']} (per tenant {champions['tenant_champions']})"
        )


def hypothesis_h3(
    per_sku: pd.DataFrame,
    oh: pd.DataFrame,
    champions: dict[str, Any],
    config: ExperimentConfig,
    ladder: list[str],
) -> tuple[dict[str, Any], pd.DataFrame]:
    """Best model vs baseline (bootstrap over SKUs), all-pairs Wilcoxon-Holm overall and by class."""
    selected = champions["selected_variant"]
    best = champions["pooled_champion"]
    baseline = config.scoring.baseline
    result: dict[str, Any] = {"best_model": best, "baseline": baseline, "variant": selected}
    wilcoxon_parts = []
    for period in SCORED_PERIODS:
        table = sql_table(per_sku, selected, period, ladder)
        if table.empty or baseline not in table.columns or best not in table.columns:
            result[period] = {"status": "not_evaluable", "reason": "missing best model or baseline"}
            continue
        overall = _bootstrap((table[best] - table[baseline]).to_numpy(dtype=np.float64), config)
        tenants = {
            t: _bootstrap((sub[best] - sub[baseline]).to_numpy(dtype=np.float64), config)
            for t, sub in table.groupby(level="tenant")
        }
        versus = {
            m: _bootstrap((table[m] - table[baseline]).to_numpy(dtype=np.float64), config)
            for m in table.columns
            if m != baseline
        }
        skill = skill_and_win_rate(table, baseline, config.scoring.skill_ratio_clip)
        result[period] = {
            "best_minus_baseline": overall,
            "best_minus_baseline_by_tenant": tenants,
            "all_models_minus_baseline": versus,
            "skill_and_win_rate": skill.to_dict(orient="records"),
            "mean_sql": {str(k): float(v) for k, v in table.mean().items()},
            "dm_hln": dm_tests(oh, best, baseline, selected, period),
        }
        if table.shape[1] >= 2:
            pairs = table.dropna(axis=1, how="all")
            wilcoxon_parts.append(
                wilcoxon_holm(pairs.reset_index(drop=True), alpha=config.scoring.alpha).assign(
                    period=period, cls="all"
                )
            )
            classes = per_sku.loc[
                (per_sku["variant"] == selected) & (per_sku["period"] == period) & (per_sku["model"] == best)
            ].set_index(["tenant", "sku"])["cls"]
            for cls, idx in classes.groupby(classes).groups.items():
                sub = pairs.loc[pairs.index.isin(idx)]
                if len(sub) >= 2:
                    try:
                        wilcoxon_parts.append(
                            wilcoxon_holm(sub.reset_index(drop=True), alpha=config.scoring.alpha).assign(
                                period=period, cls=str(cls)
                            )
                        )
                    except ValueError:
                        continue
    confirmation = result.get("confirmation", {})
    ci = confirmation.get("best_minus_baseline", {}) if isinstance(confirmation, dict) else {}
    high = ci.get("ci_high") if isinstance(ci, dict) else None
    result["pass"] = bool(high is not None and high < 0)
    result["criterion"] = (
        "confirmation: 95% bootstrap CI of mean per-SKU SQL(best) - SQL(baseline) below zero"
    )
    wilcoxon = pd.concat(wilcoxon_parts, ignore_index=True) if wilcoxon_parts else pd.DataFrame()
    return result, wilcoxon


def dm_tests(oh: pd.DataFrame, best: str, baseline: str, variant: str, period: str) -> list[dict[str, Any]]:
    """Supplementary DM-HLN per horizon on the per-origin SKU-mean SQL difference (best - baseline)."""
    sel = oh.loc[(oh["variant"] == variant) & (oh["period"] == period) & oh["model"].isin([best, baseline])]
    wide = sel.pivot_table(index=["h", "origin"], columns="model", values="sql", aggfunc="first")
    tests: list[dict[str, Any]] = []
    if best not in wide.columns or baseline not in wide.columns:
        return tests
    for h in sorted(int(v) for v in wide.index.get_level_values("h").unique()):
        block = wide.xs(h, level="h")
        d = (block[best] - block[baseline]).dropna().to_numpy(dtype=np.float64)
        entry: dict[str, Any] = {"h": h, "n_origins": int(d.size)}
        if d.size < h + 2:
            entry.update(status="too_few_origins")
        else:
            try:
                res = dm_hln(d, h, "less")
                entry.update(
                    status="ok",
                    statistic=res.statistic,
                    p_value=res.p_value,
                    mean_diff=res.mean_diff,
                    variance_truncated=res.variance_truncated,
                )
            except ValueError as exc:
                entry.update(status="undefined", reason=str(exc))
        tests.append(entry)
    return tests


def hypothesis_h2(
    per_sku: pd.DataFrame, champions: dict[str, Any], config: ExperimentConfig, present: list[str]
) -> dict[str, Any]:
    """Champion coverage of the H2 intervals on confirmation origins, within the tolerance of nominal."""
    selected = champions["selected_variant"]
    tolerance = config.scoring.coverage_tolerance_pp / 100.0
    conf = per_sku.loc[per_sku["period"] == "confirmation"]
    parts = [
        conf.loc[(conf["tenant"] == t) & (conf["model"] == m) & (conf["variant"] == selected)]
        for t, m in champions["tenant_champions"].items()
    ]
    champion_rows = pd.concat(parts, ignore_index=True)
    result: dict[str, Any] = {"variant": selected, "tolerance_pp": config.scoring.coverage_tolerance_pp}
    checks = []
    intervals: dict[str, Any] = {}
    for width in config.scoring.h2_intervals:
        column = f"coverage_{width}"
        pooled = _bootstrap(champion_rows[column].to_numpy(dtype=np.float64), config)
        by_tenant = {
            str(t): _bootstrap(g[column].to_numpy(dtype=np.float64), config)
            for t, g in champion_rows.groupby("tenant")
        }
        estimate = pooled["estimate"]
        ok = estimate is not None and abs(estimate - width / 100.0) <= tolerance
        checks.append(ok)
        intervals[str(width)] = {
            "nominal": width / 100.0,
            "coverage": pooled,
            "by_tenant": by_tenant,
            "pass": ok,
        }
    result["champion"] = intervals
    uncalibrated: dict[str, Any] = {}
    for model in config.scoring.uncalibrated_report_models:
        if model not in present:
            uncalibrated[model] = {"status": "unavailable"}
            continue
        rows = conf.loc[(conf["model"] == model) & (conf["variant"] == "none")]
        uncalibrated[model] = {
            str(w): {
                "coverage": float(rows[f"coverage_{w}"].mean()),
                "miss_pp": float(100.0 * (rows[f"coverage_{w}"].mean() - w / 100.0)),
            }
            for w in config.scoring.h2_intervals
        }
    result["uncalibrated"] = uncalibrated
    result["pass"] = bool(checks and all(checks))
    result["criterion"] = (
        "confirmation coverage of the champion's 80% and 95% intervals within +-3 pp of nominal"
    )
    return result


def pit_histogram(ctx: RunContext, champions: dict[str, Any], config: ExperimentConfig) -> pd.DataFrame:
    """Randomised PIT of the champions' calibrated confirmation forecasts, binned (PREREGISTRATION §5)."""
    base = ctx.root / "calibration" / "calibrated"
    pieces = []
    for tenant, model in champions["tenant_champions"].items():
        frame = with_periods(pd.read_parquet(base / tenant / f"{model}.parquet"), config)
        frame = frame.loc[
            (frame["variant"] == champions["selected_variant"]) & (frame["period"] == "confirmation")
        ]
        pieces.append(frame.sort_values(["sku", "origin", "h"], kind="stable"))
    rows = pd.concat(pieces, ignore_index=True)
    if rows.empty:
        return pd.DataFrame(columns=["bin_low", "bin_high", "count", "share"])
    pit = pit_values(
        rows["y"].to_numpy(dtype=np.float64), quantile_matrix(rows, LEVELS), LEVELS, ctx.rng("pit")
    )
    edges = np.linspace(0.0, 1.0, config.scoring.pit_bins + 1)
    counts, _ = np.histogram(pit, bins=edges)
    return pd.DataFrame(
        {
            "bin_low": edges[:-1],
            "bin_high": edges[1:],
            "count": counts,
            "share": counts / max(1, counts.sum()),
        }
    )


def load_scoring(ctx: RunContext) -> dict[str, Any]:
    ctx.require("scoring")
    out = ctx.root / "scoring"
    return {
        "champions": read_json(out / "champions.json"),
        "h2": read_json(out / "h2.json"),
        "h3": read_json(out / "h3.json"),
    }
