"""Stage ``decisions``: (R, S) policy vs the merchant's N-weeks rule, lost-sales replay (PREREG §7, H1).

Per tenant, with that tenant's champion forecasts under the selected calibration variant:

1. at each development and confirmation origin, 1,000 joint demand paths are drawn from the calibrated
   quantiles (Gaussian AR(1) copula with the SKU's shrunk lag-1 autocorrelation from data up to the origin)
   and S is the target quantile of protection-interval demand (R = 1 + a lead-time draw), for each service
   level of the sweep; lead-time draws are shared across service levels (common random numbers);
2. the merchant rule sets S = N x mean of the last 8 observed weeks, for each N;
3. every policy is replayed over the same 16 weeks of realised demand with the same lead-time draws (common
   random numbers), starting from ceil(S) at the first development origin (see the ``replay_timing``
   deviation for the exact timing);
4. frontiers of (average on-hand units, pooled fill rate) are compared at the inventory of each rule point,
   with a percentile bootstrap over SKUs (frontiers recomputed on each resample; 10,000 resamples).

Money figures are simulated (unit cost 0.6 x median price, holding 25 %/year) and a sensitivity grid varies
the holding rate and the cost factor; fill rate and inventory do not depend on them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from experiments.pipeline.calibration import with_periods
from experiments.pipeline.config import ExperimentConfig
from experiments.pipeline.deviations import Deviation
from experiments.pipeline.prepare import load_prepared
from experiments.pipeline.runctx import RunContext, RunError, json_safe, write_json, write_parquet
from experiments.pipeline.scoring import load_scoring
from stockwright.ml.constants import LEVELS, level_cols
from stockwright.ml.decision import CostParameters, LeadTime, merchant_order_up_to, order_up_to
from stockwright.ml.paths import lag1_autocorrelation, sample_paths
from stockwright.ml.simulate import ReplayResult, compare_at_matched_inventory, frontier, replay


def history_matrix(demand: pd.DataFrame, skus: list[str]) -> pd.DataFrame:
    """SKU x week demand with NaN before each SKU's first sale (columns sorted by week)."""
    wide = demand.pivot_table(index="sku", columns="week", values="y", aggfunc="first")
    return wide.reindex(index=skus).sort_index(axis=1)


def observed_until(history: pd.DataFrame, origin: pd.Timestamp) -> np.ndarray:
    """(n, T) demand of the weeks up to and including ``origin`` (what is known at the origin)."""
    known = np.asarray(pd.DatetimeIndex(history.columns) <= origin)
    return history.to_numpy(dtype=np.float64)[:, known]


def quantile_cube(frame: pd.DataFrame, skus: list[str], horizon: int) -> np.ndarray:
    """(n, H, L) calibrated quantiles of one origin, rows ordered like ``skus``."""
    block = frame.set_index(["sku", "h"]).sort_index()
    index = pd.MultiIndex.from_product([skus, range(1, horizon + 1)], names=["sku", "h"])
    values = block.reindex(index)[level_cols(LEVELS)].to_numpy(dtype=np.float64)
    if np.isnan(values).any():
        raise RunError("calibrated forecasts are incomplete for the replay origins")
    return values.reshape(len(skus), horizon, len(LEVELS))


@dataclass(frozen=True)
class TenantReplay:
    """What the replay of one tenant needs: champion forecasts, history, realised demand, supply, costs."""

    tenant: str
    model: str
    frame: pd.DataFrame
    skus: list[str]
    history: pd.DataFrame
    actual: np.ndarray
    lead_time: LeadTime
    costs: CostParameters
    profile: str


def policy_levels(
    ctx: RunContext, inputs: TenantReplay, *, origins: tuple[pd.Timestamp, ...]
) -> tuple[np.ndarray, int]:
    """S per service level, SKU and origin: shape (n_levels, n, n_origins); and the extrapolated count."""
    config = ctx.config
    dc = config.decisions
    levels = np.empty((len(dc.service_levels), len(inputs.skus), len(origins)))
    extrapolated = 0
    for j, origin in enumerate(origins):
        frame = inputs.frame.loc[inputs.frame["origin"] == origin]
        cube = quantile_cube(frame, inputs.skus, config.calendar.horizon)
        past = observed_until(inputs.history, origin)
        rho = lag1_autocorrelation(past, shrinkage=dc.autocorrelation_shrinkage)
        key = (inputs.tenant, str(origin.date()))
        paths = sample_paths(cube, LEVELS, rho, dc.n_paths, ctx.rng("paths", *key))
        for i, level in enumerate(dc.service_levels):
            # The same lead-time stream for every service level: common random numbers across the sweep.
            result = order_up_to(paths, inputs.lead_time, dc.review_period, level, ctx.rng("lead", *key))
            levels[i, :, j] = result.level
            extrapolated = max(extrapolated, int(result.extrapolated.sum()))
    return levels, extrapolated


def merchant_levels(
    history: pd.DataFrame, origins: tuple[pd.Timestamp, ...], cover_weeks: tuple[float, ...], lookback: int
) -> np.ndarray:
    """S of the N-weeks rule: shape (n_rules, n, n_origins)."""
    levels = np.empty((len(cover_weeks), history.shape[0], len(origins)))
    for j, origin in enumerate(origins):
        past = observed_until(history, origin)
        for i, n in enumerate(cover_weeks):
            levels[i, :, j] = merchant_order_up_to(past, n, lookback)
    return levels


def replay_levels(levels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Split S at origins (o_0 .. o_{W-1}) into the start stock and the W weekly review levels.

    The policy is installed at o_0 with on-hand ceil(S(o_0)); the review at the end of replay week t (calendar
    week o_{t+1}) uses S(o_{t+1}); the last week repeats the previous level (its order cannot arrive in time).
    """
    start = np.ceil(np.maximum(levels[:, 0], 0.0))
    reviews = np.concatenate([levels[:, 1:], levels[:, -1:]], axis=1)
    return start, reviews


def _bootstrap_matched(
    rng: np.random.Generator,
    n_boot: int,
    *,
    service_levels: tuple[float, ...],
    policy: list[ReplayResult],
    cover_weeks: tuple[float, ...],
    merchant: list[ReplayResult],
) -> np.ndarray:
    """(n_boot, n_rules) matched-inventory fill-rate differences on SKU resamples (NaN when out of range)."""
    n = policy[0].demanded.size
    draws = np.empty((n_boot, len(cover_weeks)))
    for b in range(n_boot):
        index = rng.integers(0, n, size=n)
        comparison = compare_at_matched_inventory(
            frontier(service_levels, policy, sku_index=index),
            frontier(cover_weeks, merchant, sku_index=index),
        )
        draws[b] = comparison.difference
    return draws


def _costs_rows(
    tenant: str,
    method: str,
    *,
    parameter: float,
    result: ReplayResult,
    unit_price: np.ndarray,
    config: ExperimentConfig,
) -> list[dict[str, Any]]:
    """Simulated holding and lost-margin cost over the replay for the sensitivity grid."""
    on_hand_units = result.on_hand.sum(axis=1)
    rows = []
    for rate in config.decisions.sensitivity_holding_rates:
        for factor in config.decisions.sensitivity_unit_cost_factors:
            cost = factor * unit_price
            holding = float((rate * cost / 52.0 * on_hand_units).sum())
            lost = float(((unit_price - cost) * result.lost).sum())
            rows.append(
                {
                    "tenant": tenant,
                    "method": method,
                    "parameter": parameter,
                    "holding_rate": rate,
                    "unit_cost_factor": factor,
                    "simulated_holding_cost": holding,
                    "simulated_lost_margin": lost,
                    "simulated_total_cost": holding + lost,
                }
            )
    return rows


def tenant_inputs(
    ctx: RunContext, tenant: str, *, demand: pd.DataFrame, skus_table: pd.DataFrame, champions: dict[str, Any]
) -> TenantReplay:
    config = ctx.config
    origins = config.calendar.origins_in("development", "confirmation")
    replay_weeks = [o + pd.Timedelta(weeks=1) for o in origins]
    model = str(champions["tenant_champions"][tenant])
    path = ctx.root / "calibration" / "calibrated" / tenant / f"{model}.parquet"
    frame = with_periods(pd.read_parquet(path), config)
    frame = frame.loc[(frame["variant"] == champions["selected_variant"]) & frame["origin"].isin(origins)]
    table = skus_table.loc[skus_table["tenant"] == tenant].sort_values("sku")
    skus = table["sku"].tolist()
    history = history_matrix(demand.loc[demand["sku"].isin(skus)], skus)
    missing_weeks = [w for w in replay_weeks if w not in history.columns]
    if missing_weeks:
        raise RunError(f"replay weeks {missing_weeks} are outside the panel")
    actual = history.loc[:, replay_weeks].to_numpy(dtype=np.float64)
    if np.isnan(actual).any():
        raise RunError("realised demand is missing in the replay window")
    profile = config.tenancy.profile(tenant)
    return TenantReplay(
        tenant=tenant,
        model=model,
        frame=frame,
        skus=skus,
        history=history,
        actual=actual,
        lead_time=LeadTime(
            profile.lead_time_mean_weeks, profile.lead_time_cv, config.tenancy.lead_time_max_weeks
        ),
        costs=CostParameters(
            unit_cost=table["unit_cost"].to_numpy(dtype=np.float64),
            unit_price=table["unit_price"].to_numpy(dtype=np.float64),
            holding_rate=config.tenancy.holding_rate,
        ),
        profile=profile.profile,
    )


@dataclass
class TenantOutcome:
    frontier_rows: list[dict[str, Any]] = field(default_factory=list)
    matched_rows: list[dict[str, Any]] = field(default_factory=list)
    cost_rows: list[dict[str, Any]] = field(default_factory=list)
    h1: dict[str, Any] = field(default_factory=dict)


def _frontier_row(
    inputs: TenantReplay, method: str, parameter: float, result: ReplayResult
) -> dict[str, Any]:
    demanded = float(result.demanded.sum())
    return {
        "tenant": inputs.tenant,
        "model": inputs.model if method == "policy" else "merchant_rule",
        "method": method,
        "parameter": parameter,
        "average_on_hand": float(result.average_on_hand.mean()),
        "fill_rate": float(result.served.sum()) / demanded if demanded > 0 else float("nan"),
        "cycle_service_level": float(result.cycle_service_level.mean()),
        "stockout_weeks": float(result.stockout_weeks.mean()),
        "units_demanded": demanded,
        "units_lost": float(result.lost.sum()),
        "simulated_holding_cost": float(result.holding_cost.sum()),
        "simulated_lost_margin": float(result.lost_margin_cost.sum()),
    }


def decide_tenant(ctx: RunContext, inputs: TenantReplay) -> TenantOutcome:
    """Sweep, replay, frontiers and the matched-inventory comparison with its bootstrap for one tenant."""
    config = ctx.config
    dc = config.decisions
    origins = config.calendar.origins_in("development", "confirmation")
    policy_s, extrapolated = policy_levels(ctx, inputs, origins=origins)
    rule_s = merchant_levels(inputs.history, origins, dc.merchant_cover_weeks, dc.merchant_lookback_weeks)

    def run(levels: np.ndarray) -> ReplayResult:
        start, reviews = replay_levels(levels)
        # Every policy faces the same lead-time draws: common random numbers across the comparison.
        rng = ctx.rng("replay", inputs.tenant)
        return replay(
            reviews, inputs.actual, inputs.lead_time, rng, costs=inputs.costs, initial_on_hand=start
        )

    policy_results = [run(policy_s[i]) for i in range(len(dc.service_levels))]
    rule_results = [run(rule_s[i]) for i in range(len(dc.merchant_cover_weeks))]
    outcome = TenantOutcome()
    unit_price = inputs.costs.unit_price
    for method, params, results in (
        ("policy", dc.service_levels, policy_results),
        ("merchant", dc.merchant_cover_weeks, rule_results),
    ):
        for parameter, result in zip(params, results, strict=True):
            outcome.frontier_rows.append(_frontier_row(inputs, method, parameter, result))
            outcome.cost_rows.extend(
                _costs_rows(
                    inputs.tenant,
                    method,
                    parameter=parameter,
                    result=result,
                    unit_price=unit_price,
                    config=config,
                )
            )
    observed = compare_at_matched_inventory(
        frontier(dc.service_levels, policy_results), frontier(dc.merchant_cover_weeks, rule_results)
    )
    draws = _bootstrap_matched(
        ctx.rng("decisions-bootstrap", inputs.tenant),
        dc.n_bootstrap,
        service_levels=dc.service_levels,
        policy=policy_results,
        cover_weeks=dc.merchant_cover_weeks,
        merchant=rule_results,
    )
    alpha = 1.0 - config.scoring.confidence
    for k, n in enumerate(dc.merchant_cover_weeks):
        valid = draws[:, k][np.isfinite(draws[:, k])]
        # A percentile interval is only reported when the observed comparison is defined and almost every
        # resample stays inside the policy's inventory range (dropping the others conditions the interval).
        reliable = bool(np.isfinite(observed.difference[k]) and valid.size >= (1.0 - alpha) * dc.n_bootstrap)
        low, high = np.quantile(valid, [alpha / 2, 1 - alpha / 2]) if reliable else (np.nan, np.nan)
        outcome.matched_rows.append(
            {
                "tenant": inputs.tenant,
                "model": inputs.model,
                "cover_weeks": n,
                "merchant_average_on_hand": float(observed.average_on_hand[k]),
                "merchant_fill_rate": float(observed.reference_fill_rate[k]),
                "policy_fill_rate": float(observed.policy_fill_rate[k]),
                "difference": float(observed.difference[k]),
                "ci_low": float(low),
                "ci_high": float(high),
                "n_resamples": dc.n_bootstrap,
                "n_resamples_in_range": int(valid.size),
            }
        )
    row = next(r for r in outcome.matched_rows if r["cover_weeks"] == dc.h1_cover_weeks)
    evaluable = bool(np.isfinite(row["difference"]) and np.isfinite(row["ci_low"]))
    outcome.h1 = {
        "champion": inputs.model,
        "profile": inputs.profile,
        "n_skus": len(inputs.skus),
        "difference": row["difference"],
        "ci_low": row["ci_low"],
        "ci_high": row["ci_high"],
        "evaluable": evaluable,
        "pass": bool(evaluable and row["ci_low"] > 0),
        "extrapolated_skus": extrapolated,
    }
    return outcome


def run_decisions(ctx: RunContext, *, force: bool = False) -> None:
    config = ctx.config
    ctx.require("scoring")
    if ctx.is_complete("decisions") and not force:
        print("decisions: already complete (use --force to recompute)")
        return
    demand, skus_table = load_prepared(ctx)
    champions = load_scoring(ctx)["champions"]
    dc = config.decisions
    origins = config.calendar.origins_in("development", "confirmation")
    with ctx.stage("decisions") as record:
        out = ctx.stage_dir("decisions")
        total = TenantOutcome()
        h1: dict[str, Any] = {
            "cover_weeks": dc.h1_cover_weeks,
            "variant": champions["selected_variant"],
            "tenants": {},
        }
        for tenant in config.tenancy.tenants:
            inputs = tenant_inputs(ctx, tenant, demand=demand, skus_table=skus_table, champions=champions)
            outcome = decide_tenant(ctx, inputs)
            total.frontier_rows += outcome.frontier_rows
            total.matched_rows += outcome.matched_rows
            total.cost_rows += outcome.cost_rows
            h1["tenants"][tenant] = outcome.h1
            if not outcome.h1["evaluable"]:
                record.deviate(
                    Deviation(
                        id=f"h1_not_evaluable_{tenant}",
                        kind="missing_output",
                        section="8 (H1)",
                        description=(
                            f"Tenant {tenant}: the rule's N={dc.h1_cover_weeks:g} inventory lies outside the "
                            "inventory range the policy sweep reached (observed, or in more than 5% of the "
                            "bootstrap resamples), so the matched comparison has no reliable interval."
                        ),
                    )
                )
            print(
                f"decisions: {tenant} ({inputs.model}) H1 diff {outcome.h1['difference']:.4f} "
                f"[{outcome.h1['ci_low']:.4f}, {outcome.h1['ci_high']:.4f}]"
            )
        h1["pass"] = all(v["pass"] for v in h1["tenants"].values())
        h1["criterion"] = (
            f"per tenant: fill rate of the calibrated policy at the N={dc.h1_cover_weeks:g} rule's average "
            "inventory minus the rule's fill rate, 95% percentile bootstrap CI over SKUs above zero"
        )
        h1["replay_weeks"] = [str((o + pd.Timedelta(weeks=1)).date()) for o in origins]
        write_parquet(out / "frontier.parquet", pd.DataFrame(total.frontier_rows))
        write_parquet(out / "matched.parquet", pd.DataFrame(total.matched_rows))
        write_parquet(out / "cost_sensitivity.parquet", pd.DataFrame(total.cost_rows))
        write_json(out / "h1.json", json_safe(h1))
        for name in ("frontier.parquet", "matched.parquet", "cost_sensitivity.parquet", "h1.json"):
            ctx.add_output(record, out / name)
        record.summary = {"h1_pass": h1["pass"]}
