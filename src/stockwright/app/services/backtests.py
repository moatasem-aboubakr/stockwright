"""Backtests: "proof before purchase" (ARCHITECTURE §5 Backtests, §6 ``backtest``; PRD FR-6).

The in-app protocol is a bounded version of PREREGISTRATION §3: the last ``warmup + selection + scored``
weekly origins whose full horizon is observed, horizon 8, LightGBM refit every 4 origins and local models at
every origin, conformal calibration (``mondrian``) from the last 8 earlier origins. The origins form three
consecutive windows:

* **warm-up** origins exist only so that later origins have calibration residuals; they are never scored;
* **selection** origins choose the family: the candidate with the lowest mean SQL wins, counting only the
  forecast weeks observed by the first evaluation origin (``week <= evaluation_origins[0]``), so no week the
  evaluation window scores influences the choice;
* **evaluation** (``scored``) origins are held out: every reported metric (headline, family table, per-class
  breakdown, decision replay) and the per-origin losses the promotion gate tests come from them only.

The calibration variant is fixed (``mondrian``), so the family is the only choice made on the data. The gate
needs at least ``2 * GATE_BLOCK`` evaluation origins to run at all, and with the default block of 3 it can
practically promote only from 9 origins on (ADR-0006, ADR-0013).

For the selected calibrated family the job also replays the decision (PREREGISTRATION §7, lost sales, R = 1):
the calibrated (R, S) policy over a sweep of service levels against the merchant's N-weeks rule over a
sweep of N, on the same weeks, lead times and SKUs, and compares them at matched inventory. Intervals are
SKU bootstraps: of the per-SKU means (SQL, skill, fill rate, inventory, loss) and of pooled coverage (SKUs
resampled whole, so their origins and horizons stay together; a binomial interval over the dependent SKU x
origin x horizon rows would be several times too narrow). Money and lead-time figures that the merchant did
not supply are simulated and labelled as such.

The job writes, in one tenant transaction: the backtest summary, a content-addressed artifact with the
per-SKU detail, and the best model as a ``candidate`` model version (fitted on the whole panel, with its
calibration, metrics, data hash, code version and an artifact holding the model files and the per-origin
losses the promotion gate uses). No transaction stays open while models are fitted.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import stockwright
from stockwright.app.config import Settings
from stockwright.app.db import Database, bind_tenant, utcnow
from stockwright.app.errors import BadRequestError, ConflictError, not_found
from stockwright.app.models import (
    Backtest,
    BacktestStatus,
    DemandWeekly,
    Job,
    JobStatus,
    ModelStage,
    ModelVersion,
    UsageMetric,
)
from stockwright.app.services import audit
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.billing import Entitlement, check_entitlement, record_usage
from stockwright.app.services.jobs import enqueue
from stockwright.app.services.members import lock_org
from stockwright.app.services.panel import (
    SupplyInputs,
    history_matrix,
    json_safe,
    load_demand,
    load_products,
    recent_prices,
    supply_inputs,
    supply_settings,
)
from stockwright.app.storage import org_root
from stockwright.ml import stats
from stockwright.ml.artifacts import ArtifactError, ArtifactStore
from stockwright.ml.backtest import (
    BacktestConfig,
    BacktestResult,
    ModelSpec,
    calibration_window,
    run_backtest,
)
from stockwright.ml.calibration import Calibrator
from stockwright.ml.constants import HORIZON, LEVELS, SEED, SQL_LEVELS, level_cols, quantile_matrix
from stockwright.ml.decision import CostParameters, LeadTime, merchant_order_up_to, protection_demand
from stockwright.ml.metrics import scaled_quantile_loss, summarise
from stockwright.ml.models import MODEL_REGISTRY, build
from stockwright.ml.paths import lag1_autocorrelation, sample_paths
from stockwright.ml.simulate import Frontier, ReplayResult, compare_at_matched_inventory, frontier, replay

CALIBRATION: Final = "mondrian"
CALIBRATION_WINDOW: Final[int] = 8
REFIT_EVERY: Final[int] = 4
SERVICE_LEVELS: Final[tuple[float, ...]] = (0.5, 0.7, 0.8, 0.9, 0.95, 0.98)
RULE_COVER_WEEKS: Final[tuple[float, ...]] = (2.0, 3.0, 4.0, 6.0, 8.0)
BENCHMARK: Final[str] = "seasonal_naive"
FALLBACK_BENCHMARK: Final[str] = "naive"
CHAMPION_LABEL: Final[str] = "champion"
CHRONOS_FAMILY: Final[str] = "chronos2"
FAN_LEVELS: Final[tuple[float, ...]] = (0.025, 0.1, 0.5, 0.9, 0.975)
RHO_LOOKBACK_WEEKS: Final[int] = 52
EVALUATION_FILE: Final[str] = "evaluation/losses.parquet"
CODE_VERSION: Final[str] = f"stockwright {stockwright.__version__}"
SELECTION_RULE: Final[str] = (
    "lowest mean SQL over the selection origins, counting only forecast weeks observed by the first "
    "evaluation origin; metrics and gate evidence come from the evaluation origins only"
)


# --- summary schema (stored as JSON, served by the API) -------------------------------------------------


class Interval(BaseModel):
    estimate: float | None
    ci_low: float | None
    ci_high: float | None
    confidence: float


class DataSummary(BaseModel):
    skus: int
    skus_excluded: int
    excluded_reasons: dict[str, int]
    panel_start: date
    panel_end: date
    weeks: int
    origins: list[date]
    # The held-out evaluation window: every reported metric and the gate's evidence (kept under its original
    # name for API compatibility; ``evaluation_origins`` repeats it).
    scored_origins: list[date]
    horizon: int
    # Origins whose forecasts chose the family (empty in summaries written before the split existed, when the
    # family was chosen on the scored origins themselves).
    selection_origins: list[date] = Field(default_factory=list)
    evaluation_origins: list[date] = Field(default_factory=list)
    # The last target week whose actual the selection used (the first evaluation origin).
    selection_cutoff: date | None = None


Role = Literal["candidate", "benchmark", "champion"]


class FamilyRow(BaseModel):
    model: str
    family: str
    role: Role
    sql: float | None
    wql: float | None
    mase: float | None
    scaled_crps: float | None
    coverage_80: float | None
    coverage_95: float | None
    coverage_80_uncalibrated: float | None
    coverage_95_uncalibrated: float | None
    n_skus: int
    fit_seconds: float
    predict_seconds: float
    # Mean SQL over the selection window (candidates only; the family with the lowest value was chosen).
    selection_sql: float | None = None


class ClassRow(BaseModel):
    cls: str
    n_skus: int
    sql: dict[str, float | None]
    coverage_80: float | None
    coverage_95: float | None


class Headline(BaseModel):
    """Held-out figures of the selected family (evaluation origins only)."""

    best_model: str
    calibration: str
    benchmark: str
    sql: Interval
    skill_vs_benchmark: Interval
    relative_skill: float | None
    coverage_80: Interval
    coverage_95: Interval
    coverage_80_uncalibrated: float | None
    coverage_95_uncalibrated: float | None


class FrontierPoint(BaseModel):
    parameter: float
    average_on_hand: float | None
    fill_rate: float | None
    efficient: bool


class MatchedPoint(BaseModel):
    cover_weeks: float
    rule_average_on_hand: float | None
    rule_fill_rate: float | None
    policy_fill_rate: float | None
    difference: float | None


class MatchedFill(BaseModel):
    """Fill rate of the calibrated policy at the merchant rule's average inventory."""

    policy: float | None
    rule: float | None
    difference: Interval


class MatchedInventory(BaseModel):
    """Average on-hand units the calibrated policy needs to reach the merchant rule's fill rate."""

    policy: float | None
    rule: float | None
    difference: Interval
    relative_change: float | None


class DecisionSummary(BaseModel):
    skus: int
    weeks: int
    merchant_cover_weeks: int
    merchant_lookback_weeks: int
    target_service_level: float
    review_period_weeks: int
    fill_rate_at_matched_inventory: MatchedFill
    inventory_at_matched_fill: MatchedInventory
    policy_frontier: list[FrontierPoint]
    rule_frontier: list[FrontierPoint]
    matched: list[MatchedPoint]
    simulated: bool = True
    cost_source: dict[str, int]
    lead_time_source: dict[str, int]
    skipped: dict[str, int]
    notes: list[str]


class BacktestSummary(BaseModel):
    protocol: dict[str, Any]
    data: DataSummary
    headline: Headline
    families: list[FamilyRow]
    unavailable: dict[str, str]
    per_class: list[ClassRow]
    decision: DecisionSummary | None
    candidate_model_version_id: uuid.UUID | None = None
    champion_model_version_id: uuid.UUID | None = None
    notes: list[str] = Field(default_factory=list)


# --- protocol -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Protocol:
    families: tuple[str, ...]
    scored_origins: int  # the held-out evaluation window
    warmup_origins: int
    selection_origins: int = 6
    horizon: int = HORIZON
    min_history_weeks: int = 13
    min_nonzero_weeks: int = 3
    bootstrap_resamples: int = 2_000
    sample_paths: int = 500
    sku_chunk: int = 250
    chronos_model_path: str | None = None
    seed: int = SEED

    @property
    def n_origins(self) -> int:
        return self.warmup_origins + self.selection_origins + self.scored_origins

    @property
    def required_weeks(self) -> int:
        """Panel length needed so that SKUs with the minimum history exist at the first origin."""
        return self.horizon + self.n_origins + self.min_history_weeks

    def to_dict(self) -> dict[str, Any]:
        return {
            "families": list(self.families),
            "scored_origins": self.scored_origins,
            "evaluation_origins": self.scored_origins,
            "selection_origins": self.selection_origins,
            "warmup_origins": self.warmup_origins,
            "selection_rule": SELECTION_RULE,
            "horizon": self.horizon,
            "calibration": CALIBRATION,
            "calibration_window": CALIBRATION_WINDOW,
            "refit_every": REFIT_EVERY,
            "min_history_weeks": self.min_history_weeks,
            "min_nonzero_weeks": self.min_nonzero_weeks,
            "bootstrap_resamples": self.bootstrap_resamples,
            "sample_paths": self.sample_paths,
            "service_levels": list(SERVICE_LEVELS),
            "rule_cover_weeks": list(RULE_COVER_WEEKS),
            "seed": self.seed,
            "chronos": self.chronos_model_path is not None,
        }

    @classmethod
    def from_config(cls, config: dict[str, Any], settings: Settings) -> Protocol:
        return cls(
            families=tuple(config["families"]),
            scored_origins=int(config["scored_origins"]),
            warmup_origins=int(config["warmup_origins"]),
            # Backtests queued before the selection window existed run with the current setting.
            selection_origins=int(config.get("selection_origins", settings.backtest_selection_origins)),
            horizon=int(config.get("horizon", HORIZON)),
            min_history_weeks=int(config["min_history_weeks"]),
            min_nonzero_weeks=int(config["min_nonzero_weeks"]),
            bootstrap_resamples=int(config["bootstrap_resamples"]),
            sample_paths=int(config["sample_paths"]),
            sku_chunk=settings.decision_sku_chunk,
            chronos_model_path=settings.chronos_model_path if config.get("chronos") else None,
            seed=int(config.get("seed", SEED)),
        )


def available_families(settings: Settings) -> tuple[str, ...]:
    extra = (CHRONOS_FAMILY,) if settings.chronos_model_path else ()
    return (*settings.backtest_families, *extra)


def protocol_for(settings: Settings, families: Sequence[str] | None) -> Protocol:
    allowed = available_families(settings)
    chosen = tuple(dict.fromkeys(families)) if families else allowed
    unknown = sorted(set(chosen) - set(allowed))
    if unknown:
        raise BadRequestError(
            "unknown_family",
            f"Unavailable model families: {', '.join(unknown)}",
            details={"allowed": list(allowed)},
        )
    return Protocol(
        families=chosen,
        scored_origins=settings.backtest_scored_origins,
        warmup_origins=settings.backtest_warmup_origins,
        selection_origins=settings.backtest_selection_origins,
        min_history_weeks=settings.backtest_min_history_weeks,
        min_nonzero_weeks=settings.backtest_min_nonzero_weeks,
        bootstrap_resamples=settings.backtest_bootstrap_resamples,
        sample_paths=settings.decision_sample_paths,
        sku_chunk=settings.decision_sku_chunk,
        chronos_model_path=settings.chronos_model_path if CHRONOS_FAMILY in chosen else None,
    )


@dataclass(frozen=True)
class ChampionSpec:
    model_version_id: uuid.UUID
    family: str
    params: dict[str, Any]


@dataclass(frozen=True)
class SupplyContext:
    review_period_weeks: int
    service_level: float
    rule_cover_weeks: int
    rule_lookback_weeks: int
    inputs: SupplyInputs


# --- computation ----------------------------------------------------------------------------------------


@dataclass
class Computation:
    summary: BacktestSummary
    best_family: str
    best_params: dict[str, Any]
    calibration: dict[str, Any]
    data_hash: str
    model_metrics: dict[str, Any]
    model_dir: Path
    detail_dir: Path
    workdir: Path = field(repr=False)

    def cleanup(self) -> None:
        shutil.rmtree(self.workdir, ignore_errors=True)


class InsufficientHistoryError(ValueError):
    pass


def data_hash(panel: pd.DataFrame) -> str:
    frame = panel.loc[:, ["sku", "week", "y"]].sort_values(["sku", "week"]).reset_index(drop=True)
    hashed = pd.util.hash_pandas_object(frame, index=False).to_numpy()
    return hashlib.sha256(hashed.tobytes()).hexdigest()


def select_origins(panel_end: pd.Timestamp, protocol: Protocol) -> tuple[pd.Timestamp, ...]:
    last = pd.Timestamp(panel_end) - pd.Timedelta(weeks=protocol.horizon)
    return tuple(last - pd.Timedelta(weeks=k) for k in range(protocol.n_origins - 1, -1, -1))


def eligible_panel(
    demand: pd.DataFrame, first_origin: pd.Timestamp, protocol: Protocol
) -> tuple[pd.DataFrame, dict[str, int]]:
    """SKUs with at least ``min_history_weeks`` of history and ``min_nonzero_weeks`` positive weeks at the
    first origin; the others are counted by reason."""
    before = demand.loc[demand["week"] <= first_origin]
    first_week = demand.groupby("sku")["week"].min()
    positive = before.loc[before["y"] > 0].groupby("sku").size().reindex(first_week.index, fill_value=0)
    old_enough = first_week <= first_origin - pd.Timedelta(weeks=protocol.min_history_weeks)
    active_enough = positive >= protocol.min_nonzero_weeks
    keep = old_enough & active_enough
    reasons = {
        "short_history": int((~old_enough).sum()),
        "too_few_sales": int((old_enough & ~active_enough).sum()),
    }
    return demand.loc[demand["sku"].isin(keep.index[keep])].reset_index(drop=True), reasons


def _row_sql(scored: pd.DataFrame) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        values = scaled_quantile_loss(
            scored["y"].to_numpy(dtype=np.float64),
            quantile_matrix(scored, SQL_LEVELS),
            SQL_LEVELS,
            scored["scale"].to_numpy(dtype=np.float64),
        )
    return np.where(np.isfinite(values), values, np.nan)


def origin_losses(scored: pd.DataFrame) -> pd.Series:
    """Mean SQL per (origin, sku) over the horizon (NaN where the SKU's scale is undefined)."""
    frame = scored.loc[:, ["origin", "sku"]].assign(sql=_row_sql(scored))
    return frame.groupby(["origin", "sku"], sort=True)["sql"].mean()


def sku_losses(scored: pd.DataFrame) -> pd.Series:
    frame = scored.loc[:, ["sku"]].assign(sql=_row_sql(scored))
    return frame.groupby("sku", sort=True)["sql"].mean()


def _metric(
    table: pd.DataFrame, model: str, metric: str, *, by: str = "overall", group: str = "all"
) -> float | None:
    hit = table.loc[
        (table["model"] == model)
        & (table["metric"] == metric)
        & (table["by"] == by)
        & (table["group"] == group),
        "value",
    ]
    if hit.empty or not np.isfinite(float(hit.iloc[0])):
        return None
    return float(hit.iloc[0])


def _sku_coverage(scored: pd.DataFrame, width: int, resamples: int, seed: int) -> Interval:
    """Pooled coverage (covered rows / rows) with a SKU-cluster percentile bootstrap interval.

    Rows of one SKU (its origins and overlapping horizons) are strongly dependent, so SKUs are the resampling
    unit, as for SQL: each draw takes SKUs with replacement and recomputes the pooled ratio. With equal row
    counts per SKU this is ``stats.paired_bootstrap`` of the per-SKU coverage means.
    """
    if scored.empty:
        return Interval(estimate=None, ci_low=None, ci_high=None, confidence=0.95)
    flags = pd.Series(_coverage_flags(scored, width), index=scored.index, dtype=np.float64)
    by_sku = flags.groupby(scored["sku"].to_numpy(), sort=True).agg(["sum", "size"])
    hits = by_sku["sum"].to_numpy(dtype=np.float64)
    rows = by_sku["size"].to_numpy(dtype=np.float64)
    estimate = float(hits.sum() / rows.sum())
    units = hits.size
    if units < 2:
        return Interval(estimate=estimate, ci_low=None, ci_high=None, confidence=0.95)
    rng = np.random.default_rng(seed)
    ratios = np.empty(resamples, dtype=np.float64)
    block = max(1, 4_000_000 // units)
    for start in range(0, resamples, block):
        stop = min(resamples, start + block)
        draws = rng.integers(0, units, size=(stop - start, units))
        ratios[start:stop] = hits[draws].sum(axis=1) / rows[draws].sum(axis=1)
    low, high = np.quantile(ratios, [0.025, 0.975])
    return Interval(estimate=estimate, ci_low=float(low), ci_high=float(high), confidence=0.95)


def _bootstrap(values: np.ndarray, resamples: int, seed: int) -> Interval:
    finite = values[np.isfinite(values)]
    if finite.size < 2:
        estimate = float(finite.mean()) if finite.size else None
        return Interval(estimate=estimate, ci_low=None, ci_high=None, confidence=0.95)
    result = stats.paired_bootstrap(finite, n=resamples, seed=seed)
    return Interval(estimate=result.estimate, ci_low=result.ci_low, ci_high=result.ci_high, confidence=0.95)


def _coverage_flags(scored: pd.DataFrame, width: int) -> np.ndarray:
    lo, hi = {80: (0.1, 0.9), 95: (0.025, 0.975)}[width]
    y = scored["y"].to_numpy(dtype=np.float64)
    lower = scored[level_cols((lo,))[0]].to_numpy(dtype=np.float64)
    upper = scored[level_cols((hi,))[0]].to_numpy(dtype=np.float64)
    return np.asarray((y >= lower) & (y <= upper), dtype=bool)


def _model_specs(
    protocol: Protocol, champion: ChampionSpec | None
) -> tuple[list[ModelSpec], dict[str, Role], dict[str, str]]:
    """Specs to run, label -> role and label -> family. Benchmarks join when not chosen; the champion runs
    under its own label so the gate can pair its losses with the candidate's on identical origins."""
    specs: list[ModelSpec] = []
    roles: dict[str, Role] = {}
    families: dict[str, str] = {}
    for family in protocol.families:
        params: dict[str, Any] = {}
        if family == CHRONOS_FAMILY and protocol.chronos_model_path:
            params = {"model_path": protocol.chronos_model_path}
        specs.append(ModelSpec(family, params))
        roles[family] = "candidate"
        families[family] = family
    for benchmark in (BENCHMARK, FALLBACK_BENCHMARK):
        if benchmark not in roles:
            specs.append(ModelSpec(benchmark, {}))
            roles[benchmark] = "benchmark"
            families[benchmark] = benchmark
    if champion is not None:
        specs.append(ModelSpec(champion.family, champion.params, label=CHAMPION_LABEL))
        roles[CHAMPION_LABEL] = "champion"
        families[CHAMPION_LABEL] = champion.family
    return specs, roles, families


@dataclass(frozen=True)
class _Panel:
    panel: pd.DataFrame
    excluded: dict[str, int]
    origins: tuple[pd.Timestamp, ...]
    selection_origins: tuple[pd.Timestamp, ...]
    scored_origins: tuple[pd.Timestamp, ...]
    start: pd.Timestamp
    end: pd.Timestamp
    weeks: int


def _prepare(demand: pd.DataFrame, protocol: Protocol) -> _Panel:
    if demand.empty:
        raise InsufficientHistoryError("there is no weekly demand yet; upload order history first")
    panel_start, panel_end = pd.Timestamp(demand["week"].min()), pd.Timestamp(demand["week"].max())
    weeks = (panel_end - panel_start).days // 7 + 1
    if weeks < protocol.required_weeks:
        raise InsufficientHistoryError(
            f"the backtest needs at least {protocol.required_weeks} weeks of history; the panel has {weeks}"
        )
    origins = select_origins(panel_end, protocol)
    scored_origins = origins[-protocol.scored_origins :]
    first_scored = len(origins) - protocol.scored_origins
    selection_origins = origins[first_scored - protocol.selection_origins : first_scored]
    panel, excluded = eligible_panel(demand, origins[0], protocol)
    if panel.empty:
        raise InsufficientHistoryError("no SKU has enough history and sales before the first backtest origin")
    return _Panel(panel, excluded, origins, selection_origins, scored_origins, panel_start, panel_end, weeks)


def selection_rows(
    calibrated: pd.DataFrame,
    selection_origins: tuple[pd.Timestamp, ...],
    evaluation_origins: tuple[pd.Timestamp, ...],
) -> pd.DataFrame:
    """Forecast rows the family is chosen on: selection origins, target weeks observed by the first evaluation
    origin (so the choice never sees an actual that the evaluation window scores)."""
    cutoff = evaluation_origins[0]
    keep = calibrated["origin"].isin(selection_origins) & (calibrated["week"] <= cutoff)
    return calibrated.loc[keep].reset_index(drop=True)


def _select_best(selection: pd.DataFrame, roles: dict[str, Role]) -> tuple[dict[str, float | None], str, str]:
    """Mean selection-window SQL of every candidate, the best one (lowest mean SQL) and the benchmark it is
    compared with."""
    per_sku = {str(label): sku_losses(frame) for label, frame in selection.groupby("model", sort=True)}
    candidates = [label for label, role in roles.items() if role == "candidate" and label in per_sku]
    if not candidates:
        raise ValueError("every chosen model family was unavailable")
    with np.errstate(all="ignore"):
        sql_by_model = {label: float(np.nanmean(per_sku[label].to_numpy())) for label in candidates}
    finite = {label: value for label, value in sql_by_model.items() if np.isfinite(value)}
    if not finite:
        raise ValueError("no SKU has a defined loss scale in the selection window (every series is constant)")
    best = min(finite, key=lambda label: (finite[label], label))
    reported: dict[str, float | None] = {label: finite.get(label) for label in candidates}
    return reported, best, BENCHMARK if best != BENCHMARK else FALLBACK_BENCHMARK


def _model_metrics(
    headline: Headline,
    benchmark: str,
    selection_origins: tuple[pd.Timestamp, ...],
    scored_origins: tuple[pd.Timestamp, ...],
    best_rows: pd.DataFrame,
) -> dict[str, Any]:
    metrics = {
        "sql": headline.sql.estimate,
        "sql_ci": [headline.sql.ci_low, headline.sql.ci_high],
        "coverage_80": headline.coverage_80.estimate,
        "coverage_95": headline.coverage_95.estimate,
        "skill_vs_benchmark": headline.skill_vs_benchmark.estimate,
        "relative_skill": headline.relative_skill,
        "benchmark": benchmark,
        "calibration": CALIBRATION,
        "scored_origins": [scored_origins[0].date().isoformat(), scored_origins[-1].date().isoformat()],
        "evaluation_origins": [
            scored_origins[0].date().isoformat(),
            scored_origins[-1].date().isoformat(),
        ],
        "selection_origins": (
            [selection_origins[0].date().isoformat(), selection_origins[-1].date().isoformat()]
            if selection_origins
            else []
        ),
        "n_skus": int(best_rows["sku"].nunique()),
    }
    safe: dict[str, Any] = json_safe(metrics)
    return safe


def compute_backtest(
    demand: pd.DataFrame,
    supply: SupplyContext | None,
    protocol: Protocol,
    champion: ChampionSpec | None,
) -> Computation:
    """Run the protocol on one tenant's Demand frame (pure computation; writes only to a temp directory)."""
    prepared = _prepare(demand, protocol)
    panel, origins, scored_origins = prepared.panel, prepared.origins, prepared.scored_origins
    selection_origins = prepared.selection_origins
    specs, roles, families = _model_specs(protocol, champion)
    config = BacktestConfig(
        models=tuple(specs),
        origins=origins,
        horizon=protocol.horizon,
        levels=LEVELS,
        refit_every=REFIT_EVERY,
        calibration_variants=("none", CALIBRATION),
        calibration_window=CALIBRATION_WINDOW,
        seed=protocol.seed,
    )
    result = run_backtest(panel, config, registry=MODEL_REGISTRY)
    all_calibrated = result.calibrated[CALIBRATION]
    # Held-out evaluation window: everything reported and the gate's evidence.
    calibrated = all_calibrated.loc[all_calibrated["origin"].isin(scored_origins)].reset_index(drop=True)
    uncalibrated = result.calibrated["none"]
    uncalibrated = uncalibrated.loc[uncalibrated["origin"].isin(scored_origins)].reset_index(drop=True)
    if calibrated.empty:
        raise ValueError("no model produced calibrated forecasts")

    selection = selection_rows(all_calibrated, selection_origins, scored_origins)
    selection_sql, best, benchmark = _select_best(selection, roles)
    table = summarise(calibrated, LEVELS)
    raw_table = summarise(uncalibrated, LEVELS)
    per_sku = {str(label): sku_losses(frame) for label, frame in calibrated.groupby("model", sort=True)}
    if best not in per_sku:
        raise ValueError(f"the selected family {best} produced no forecasts in the evaluation window")
    best_rows = calibrated.loc[calibrated["model"] == best]
    headline = _headline(
        best, benchmark, best_rows, uncalibrated=uncalibrated, per_sku=per_sku, protocol=protocol
    )
    family_rows = _family_rows(
        table,
        raw_table,
        calibrated=calibrated,
        result=result,
        roles=roles,
        families=families,
        selection_sql=selection_sql,
    )
    per_class = _per_class(table, best_rows, sorted(per_sku), best)

    notes: list[str] = []
    decision: DecisionSummary | None = None
    decision_rows = empty_decision_frame()
    if supply is not None:
        decision, decision_rows = decision_replay(panel, best_rows, scored_origins, supply, protocol)
        notes.extend(decision.notes)

    summary = BacktestSummary(
        protocol=protocol.to_dict(),
        data=DataSummary(
            skus=int(panel["sku"].nunique()),
            skus_excluded=sum(prepared.excluded.values()),
            excluded_reasons=prepared.excluded,
            panel_start=prepared.start.date(),
            panel_end=prepared.end.date(),
            weeks=prepared.weeks,
            origins=[o.date() for o in origins],
            scored_origins=[o.date() for o in scored_origins],
            horizon=protocol.horizon,
            selection_origins=[o.date() for o in selection_origins],
            evaluation_origins=[o.date() for o in scored_origins],
            selection_cutoff=scored_origins[0].date(),
        ),
        headline=headline,
        families=family_rows,
        unavailable=_unavailable(result, protocol),
        per_class=per_class,
        decision=decision,
        champion_model_version_id=champion.model_version_id if champion else None,
        notes=notes,
    )

    workdir = Path(tempfile.mkdtemp(prefix="stockwright-backtest-"))
    try:
        model_dir, best_params, calibration = _final_model(
            panel,
            result,
            best=best,
            family=families[best],
            specs=specs,
            origins=origins,
            calibrated=calibrated,
            benchmark=benchmark,
            workdir=workdir,
            protocol=protocol,
        )
        detail_dir = _detail_artifact(
            calibrated,
            best=best,
            benchmark=benchmark,
            per_sku=per_sku,
            decisions=decision_rows,
            workdir=workdir,
        )
    except BaseException:
        shutil.rmtree(workdir, ignore_errors=True)
        raise
    return Computation(
        summary=summary,
        best_family=families[best],
        best_params=best_params,
        calibration=calibration,
        data_hash=data_hash(panel),
        model_metrics=_model_metrics(headline, benchmark, selection_origins, scored_origins, best_rows),
        model_dir=model_dir,
        detail_dir=detail_dir,
        workdir=workdir,
    )


def _headline(
    best: str,
    benchmark: str,
    best_rows: pd.DataFrame,
    *,
    uncalibrated: pd.DataFrame,
    per_sku: dict[str, pd.Series],
    protocol: Protocol,
) -> Headline:
    best_sku = per_sku[best]
    bench_sku = per_sku.get(benchmark)
    if bench_sku is not None:
        paired = pd.concat([bench_sku.rename("bench"), best_sku.rename("best")], axis=1).dropna()
        skill = _bootstrap(
            (paired["bench"] - paired["best"]).to_numpy(), protocol.bootstrap_resamples, protocol.seed
        )
        bench_mean = float(paired["bench"].mean()) if len(paired) else float("nan")
        relative = 1.0 - float(paired["best"].mean()) / bench_mean if bench_mean > 0 else None
    else:
        skill = Interval(estimate=None, ci_low=None, ci_high=None, confidence=0.95)
        relative = None
    raw_best = uncalibrated.loc[uncalibrated["model"] == best]
    return Headline(
        best_model=best,
        calibration=CALIBRATION,
        benchmark=benchmark,
        sql=_bootstrap(best_sku.to_numpy(dtype=np.float64), protocol.bootstrap_resamples, protocol.seed),
        skill_vs_benchmark=skill,
        relative_skill=relative,
        coverage_80=_sku_coverage(best_rows, 80, protocol.bootstrap_resamples, protocol.seed),
        coverage_95=_sku_coverage(best_rows, 95, protocol.bootstrap_resamples, protocol.seed),
        coverage_80_uncalibrated=float(_coverage_flags(raw_best, 80).mean()) if len(raw_best) else None,
        coverage_95_uncalibrated=float(_coverage_flags(raw_best, 95).mean()) if len(raw_best) else None,
    )


def _family_rows(
    table: pd.DataFrame,
    raw_table: pd.DataFrame,
    *,
    calibrated: pd.DataFrame,
    result: BacktestResult,
    roles: dict[str, Role],
    families: dict[str, str],
    selection_sql: dict[str, float | None],
) -> list[FamilyRow]:
    rows: list[FamilyRow] = []
    for label, role in roles.items():
        if label not in result.timing:
            continue
        timing = result.timing[label]
        rows.append(
            FamilyRow(
                model=label,
                family=families[label],
                role=role,
                sql=_metric(table, label, "sql"),
                wql=_metric(table, label, "wql"),
                mase=_metric(table, label, "mase"),
                scaled_crps=_metric(table, label, "scaled_crps"),
                coverage_80=_metric(table, label, "coverage_80"),
                coverage_95=_metric(table, label, "coverage_95"),
                coverage_80_uncalibrated=_metric(raw_table, label, "coverage_80"),
                coverage_95_uncalibrated=_metric(raw_table, label, "coverage_95"),
                n_skus=int(calibrated.loc[calibrated["model"] == label, "sku"].nunique()),
                fit_seconds=round(timing.fit_seconds, 3),
                predict_seconds=round(timing.predict_seconds, 3),
                selection_sql=selection_sql.get(label),
            )
        )
    return rows


def _per_class(table: pd.DataFrame, best_rows: pd.DataFrame, models: list[str], best: str) -> list[ClassRow]:
    last_origin = best_rows["origin"].max()
    classes = best_rows.loc[best_rows["origin"] == last_origin].drop_duplicates("sku")["cls"].value_counts()
    rows: list[ClassRow] = []
    for cls in sorted(set(best_rows["cls"].dropna().astype(str))):
        rows.append(
            ClassRow(
                cls=cls,
                n_skus=int(classes.get(cls, 0)),
                sql={m: _metric(table, m, "sql", by="cls", group=cls) for m in models},
                coverage_80=_metric(table, best, "coverage_80", by="cls", group=cls),
                coverage_95=_metric(table, best, "coverage_95", by="cls", group=cls),
            )
        )
    return rows


def _unavailable(result: BacktestResult, protocol: Protocol) -> dict[str, str]:
    unavailable = dict(result.unavailable)
    if protocol.chronos_model_path is None:
        unavailable[CHRONOS_FAMILY] = (
            "no foundation-model weights are configured (STOCKWRIGHT_CHRONOS_MODEL_PATH); the family is "
            "reported unavailable rather than replaced"
        )
    return unavailable


def _final_model(
    panel: pd.DataFrame,
    result: BacktestResult,
    *,
    best: str,
    family: str,
    specs: list[ModelSpec],
    origins: tuple[pd.Timestamp, ...],
    calibrated: pd.DataFrame,
    benchmark: str,
    workdir: Path,
    protocol: Protocol,
) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    """Fit the best family on the whole panel, fit its calibrator on the most recent residuals, and write the
    model directory with the per-origin losses the promotion gate pairs."""
    spec = next(s for s in specs if s.model_id == best)
    params = dict(spec.params)
    if MODEL_REGISTRY[family].stochastic:
        params.setdefault("seed", protocol.seed)
    panel_end = pd.Timestamp(panel["week"].max())
    model = build(family, **params).fit(panel, panel_end)
    model_dir = workdir / "model"
    model.save(model_dir)

    raw_best = result.raw.loc[result.raw["model"] == best]
    residuals = calibration_window(raw_best, panel_end + pd.Timedelta(weeks=1), origins, CALIBRATION_WINDOW)
    calibrator = Calibrator(CALIBRATION, LEVELS).fit(residuals)

    losses = {"candidate": origin_losses(calibrated.loc[calibrated["model"] == best])}
    if benchmark in set(calibrated["model"]):
        losses["benchmark"] = origin_losses(calibrated.loc[calibrated["model"] == benchmark])
    if CHAMPION_LABEL in set(calibrated["model"]):
        losses["champion"] = origin_losses(calibrated.loc[calibrated["model"] == CHAMPION_LABEL])
    evaluation = pd.DataFrame(losses).reset_index()
    for column in ("benchmark", "champion"):
        if column not in evaluation:
            evaluation[column] = np.nan
    evaluation["origin"] = pd.to_datetime(evaluation["origin"]).astype("datetime64[ns]")
    path = model_dir / EVALUATION_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    evaluation.loc[:, ["origin", "sku", "candidate", "benchmark", "champion"]].to_parquet(path, index=False)
    return model_dir, model.params(), calibrator.to_dict()


def _detail_artifact(
    calibrated: pd.DataFrame,
    *,
    best: str,
    benchmark: str,
    per_sku: dict[str, pd.Series],
    decisions: pd.DataFrame,
    workdir: Path,
) -> Path:
    detail = workdir / "detail"
    detail.mkdir()
    keep = calibrated.loc[calibrated["model"].isin([best, benchmark])]
    columns = ["sku", "model", "origin", "h", "week", "y", *level_cols(FAN_LEVELS)]
    keep.loc[:, columns].reset_index(drop=True).to_parquet(detail / "forecasts.parquet", index=False)
    metrics = []
    for label, frame in calibrated.groupby("model", sort=True):
        grouped = frame.assign(
            cov80=_coverage_flags(frame, 80).astype(np.float64),
            cov95=_coverage_flags(frame, 95).astype(np.float64),
        ).groupby("sku")
        part = pd.DataFrame(
            {
                "sql": per_sku[str(label)],
                "coverage_80": grouped["cov80"].mean(),
                "coverage_95": grouped["cov95"].mean(),
                "n": grouped.size(),
                "cls": grouped["cls"].last(),
            }
        ).reset_index()
        part.insert(1, "model", str(label))
        metrics.append(part)
    pd.concat(metrics, ignore_index=True).to_parquet(detail / "sku_metrics.parquet", index=False)
    decisions.to_parquet(detail / "sku_decisions.parquet", index=False)
    return detail


# --- decision replay ------------------------------------------------------------------------------------


def service_quantiles(protection: np.ndarray, levels: Sequence[float]) -> np.ndarray:
    """``(n, K)`` order-up-to levels: the inverse empirical CDF of protection demand at each service level.

    The same rule as ``ml.decision.order_up_to`` (smallest sample x with F_n(x) >= level), applied to one set
    of protection-demand draws for every level of the sweep (common random numbers across the sweep).
    """
    n_paths = protection.shape[1]
    ordered = np.sort(protection, axis=1)
    rank = np.ceil(np.round(np.asarray(levels, dtype=np.float64) * n_paths, 9)).astype(np.int64)
    return ordered[:, np.clip(rank - 1, 0, n_paths - 1)]


def _quantile_cube(rows: pd.DataFrame, skus: list[str], horizon: int) -> np.ndarray:
    ordered = rows.set_index(["sku", "h"]).sort_index().loc[skus]
    return quantile_matrix(ordered.reset_index(), LEVELS).reshape(len(skus), horizon, len(LEVELS))


def _frontier_points(front: Frontier) -> list[FrontierPoint]:
    eff_inventory, eff_fill = front.efficient()
    efficient = set(zip(np.round(eff_inventory, 9).tolist(), np.round(eff_fill, 9).tolist(), strict=True))
    points = []
    for parameter, inventory, fill in zip(
        front.parameter, front.average_on_hand, front.fill_rate, strict=True
    ):
        key = (round(float(inventory), 9), round(float(fill), 9))
        points.append(
            FrontierPoint(
                parameter=float(parameter),
                average_on_hand=json_safe(float(inventory)),
                fill_rate=json_safe(float(fill)),
                efficient=key in efficient,
            )
        )
    return points


def inventory_at_fill(policy: Frontier, target: float) -> float:
    """Average on-hand the policy's efficient frontier needs for fill rate ``target`` (NaN outside it)."""
    inventory, fill = policy.efficient()
    if inventory.size == 0 or not np.isfinite(target) or target < fill[0] or target > fill[-1]:
        return float("nan")
    return float(np.interp(target, fill, inventory))


@dataclass(frozen=True)
class _ReplayInputs:
    """Aligned per-SKU inputs of the replay: SKUs with prices and a forecast at every scored origin."""

    order: list[str]
    keep: np.ndarray
    lead_times: list[LeadTime]
    costs: CostParameters
    service_levels: tuple[float, ...]
    cover_weeks: tuple[float, ...]
    skipped: dict[str, int]


def _replay_inputs(
    best_rows: pd.DataFrame, scored_origins: tuple[pd.Timestamp, ...], supply: SupplyContext
) -> _ReplayInputs:
    complete = best_rows.groupby("sku")["origin"].nunique()
    in_forecasts = set(complete.index[complete == len(scored_origins)])
    keep = np.array([s in in_forecasts for s in supply.inputs.skus], dtype=bool)
    order = [s for s, ok in zip(supply.inputs.skus, keep, strict=True) if ok]
    costs = supply.inputs.costs
    return _ReplayInputs(
        order=order,
        keep=keep,
        lead_times=[lt for lt, ok in zip(supply.inputs.lead_times, keep, strict=True) if ok],
        costs=CostParameters(
            unit_cost=costs.unit_cost[keep],
            unit_price=costs.unit_price[keep],
            holding_rate=costs.holding_rate,
        ),
        service_levels=tuple(sorted({*SERVICE_LEVELS, float(supply.service_level)})),
        cover_weeks=tuple(sorted({*RULE_COVER_WEEKS, float(supply.rule_cover_weeks)})),
        skipped={
            "no_price": len(supply.inputs.skipped),
            "incomplete_forecasts": len(in_forecasts - set(order)),
        },
    )


def _policy_levels(
    panel: pd.DataFrame,
    best_rows: pd.DataFrame,
    scored_origins: tuple[pd.Timestamp, ...],
    *,
    inputs: _ReplayInputs,
    supply: SupplyContext,
    protocol: Protocol,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(policy levels (n, W, K), rule levels (n, W, M), realised demand (n, W))``.

    ``levels[:, t]`` is S set at scored origin o_t, from the forecast made at its end (policy) or the last
    ``lookback`` weeks up to it (rule). ``demand[:, t]`` is the actual of the following week o_t + 1, so no
    level is set with the demand it serves (``_replay_sweep`` aligns the reviews; PREREGISTRATION §7).
    """
    n, weeks = len(inputs.order), len(scored_origins)
    policy = np.empty((n, weeks, len(inputs.service_levels)))
    rule = np.empty((n, weeks, len(inputs.cover_weeks)))
    actual = np.empty((n, weeks))
    rng = np.random.default_rng(protocol.seed)
    observed = panel.set_index(["sku", "week"])["y"]
    for t, origin in enumerate(scored_origins):
        rho = lag1_autocorrelation(history_matrix(panel, inputs.order, origin, RHO_LOOKBACK_WEEKS))
        cube = _quantile_cube(best_rows.loc[best_rows["origin"] == origin], inputs.order, protocol.horizon)
        for start in range(0, n, protocol.sku_chunk):
            stop = min(n, start + protocol.sku_chunk)
            paths = sample_paths(cube[start:stop], LEVELS, rho[start:stop], protocol.sample_paths, rng)
            demand = protection_demand(paths, inputs.lead_times[start:stop], 1, rng)
            policy[start:stop, t, :] = service_quantiles(demand.protection, inputs.service_levels)
        recent = history_matrix(panel, inputs.order, origin, supply.rule_lookback_weeks)
        for k, cover in enumerate(inputs.cover_weeks):
            rule[:, t, k] = merchant_order_up_to(recent, cover, supply.rule_lookback_weeks)
        index = pd.MultiIndex.from_product([inputs.order, [origin + pd.Timedelta(weeks=1)]])
        actual[:, t] = observed.reindex(index).to_numpy(dtype=np.float64)
    return policy, rule, actual


def _replay_sweep(
    levels: np.ndarray, demand_actual: np.ndarray, inputs: _ReplayInputs, seed: int
) -> list[ReplayResult]:
    """One lost-sales replay per swept parameter, equally seeded: every replay faces the same lead times.

    As in the experiment pipeline (``decisions.replay_levels``): the policy is installed at o_0 with on-hand
    ceil(S(o_0)); replay week t is calendar week o_t + 1 and its review uses S(o_{t+1}); the last week repeats
    the previous level (its order cannot arrive within the replay).
    """
    runs = []
    for k in range(levels.shape[2]):
        start = np.ceil(np.maximum(levels[:, 0, k], 0.0))
        reviews = np.concatenate([levels[:, 1:, k], levels[:, -1:, k]], axis=1)
        runs.append(
            replay(
                reviews,
                demand_actual,
                inputs.lead_times,
                np.random.default_rng(seed),
                costs=inputs.costs,
                initial_on_hand=start,
            )
        )
    return runs


@dataclass(frozen=True)
class _Matched:
    policy_fill: float
    rule_fill: float
    fill_difference: Interval
    policy_inventory: float
    rule_inventory: float
    inventory_difference: Interval


def _interval(estimate: float, draws: np.ndarray) -> Interval:
    finite = draws[np.isfinite(draws)]
    if not np.isfinite(estimate) or finite.size < 0.9 * draws.size:
        # The matched point falls outside the policy's reached range in too many resamples.
        return Interval(estimate=json_safe(estimate), ci_low=None, ci_high=None, confidence=0.95)
    low, high = np.quantile(finite, [0.025, 0.975])
    return Interval(estimate=estimate, ci_low=float(low), ci_high=float(high), confidence=0.95)


def _matched_headline(
    policy_runs: list[ReplayResult],
    rule_runs: list[ReplayResult],
    inputs: _ReplayInputs,
    merchant_index: int,
    protocol: Protocol,
) -> _Matched:
    """Fill rate at the merchant rule's inventory and inventory at its fill rate, with SKU-bootstrap CIs."""

    def point(sku_index: np.ndarray | None) -> tuple[float, float, float, float, float]:
        policy = frontier(inputs.service_levels, policy_runs, sku_index=sku_index)
        rule = frontier(inputs.cover_weeks, rule_runs, sku_index=sku_index)
        compared = compare_at_matched_inventory(policy, rule)
        rule_fill = float(rule.fill_rate[merchant_index])
        return (
            float(compared.policy_fill_rate[merchant_index]),
            rule_fill,
            float(compared.difference[merchant_index]),
            inventory_at_fill(policy, rule_fill),
            float(rule.average_on_hand[merchant_index]),
        )

    policy_fill, rule_fill, fill_diff, policy_inv, rule_inv = point(None)
    n = len(inputs.order)
    rng = np.random.default_rng(protocol.seed + 1)
    fill_draws = np.empty(protocol.bootstrap_resamples)
    inventory_draws = np.empty(protocol.bootstrap_resamples)
    for b in range(protocol.bootstrap_resamples):
        _, _, fill_draws[b], p_inv, r_inv = point(rng.integers(0, n, size=n))
        inventory_draws[b] = p_inv - r_inv
    return _Matched(
        policy_fill=policy_fill,
        rule_fill=rule_fill,
        fill_difference=_interval(fill_diff, fill_draws),
        policy_inventory=policy_inv,
        rule_inventory=rule_inv,
        inventory_difference=_interval(policy_inv - rule_inv, inventory_draws),
    )


def _skipped_decision(supply: SupplyContext, weeks: int, n: int, skipped: dict[str, int]) -> DecisionSummary:
    empty = Interval(estimate=None, ci_low=None, ci_high=None, confidence=0.95)
    return DecisionSummary(
        skus=n,
        weeks=weeks,
        merchant_cover_weeks=supply.rule_cover_weeks,
        merchant_lookback_weeks=supply.rule_lookback_weeks,
        target_service_level=supply.service_level,
        review_period_weeks=supply.review_period_weeks,
        fill_rate_at_matched_inventory=MatchedFill(policy=None, rule=None, difference=empty),
        inventory_at_matched_fill=MatchedInventory(
            policy=None, rule=None, difference=empty, relative_change=None
        ),
        policy_frontier=[],
        rule_frontier=[],
        matched=[],
        cost_source={},
        lead_time_source={},
        skipped=skipped,
        notes=["fewer than two SKUs have prices and complete forecasts; the decision replay was skipped"],
    )


def _matched_points(policy_front: Frontier, rule_front: Frontier) -> list[MatchedPoint]:
    matched = compare_at_matched_inventory(policy_front, rule_front)
    return [
        MatchedPoint(
            cover_weeks=float(c),
            rule_average_on_hand=json_safe(float(inv)),
            rule_fill_rate=json_safe(float(rf)),
            policy_fill_rate=json_safe(float(pf)),
            difference=json_safe(float(d)),
        )
        for c, inv, rf, pf, d in zip(
            matched.reference_parameter,
            matched.average_on_hand,
            matched.reference_fill_rate,
            matched.policy_fill_rate,
            matched.difference,
            strict=True,
        )
    ]


def decision_replay(
    panel: pd.DataFrame,
    best_rows: pd.DataFrame,
    scored_origins: tuple[pd.Timestamp, ...],
    supply: SupplyContext,
    protocol: Protocol,
) -> tuple[DecisionSummary, pd.DataFrame]:
    """Replay the calibrated policy and the merchant rule over the scored weeks (see the module docstring).

    Returns the summary and one row per replayed SKU (policy at the target service level, rule at the
    merchant's N)."""
    inputs = _replay_inputs(best_rows, scored_origins, supply)
    n, weeks = len(inputs.order), len(scored_origins)
    if n < 2:
        return _skipped_decision(supply, weeks, n, inputs.skipped), empty_decision_frame()
    notes: list[str] = []
    if supply.review_period_weeks != 1:
        notes.append(
            "the replay reviews weekly (R = 1) as pre-registered; order proposals use the configured R"
        )
    policy_levels, rule_levels, demand_actual = _policy_levels(
        panel, best_rows, scored_origins, inputs=inputs, supply=supply, protocol=protocol
    )
    policy_runs = _replay_sweep(policy_levels, demand_actual, inputs, protocol.seed)
    rule_runs = _replay_sweep(rule_levels, demand_actual, inputs, protocol.seed)
    merchant_index = inputs.cover_weeks.index(float(supply.rule_cover_weeks))
    matched = _matched_headline(policy_runs, rule_runs, inputs, merchant_index, protocol)
    if matched.fill_difference.estimate is None:
        notes.append(
            f"the merchant rule with N = {supply.rule_cover_weeks} holds inventory outside the range the "
            "calibrated policy reached, so fill rates cannot be compared at matched inventory"
        )
    cost_source = pd.Series(supply.inputs.cost_source)[inputs.keep].value_counts().to_dict()
    lead_source = pd.Series(supply.inputs.lead_time_source)[inputs.keep].value_counts().to_dict()
    if cost_source.get("simulated"):
        notes.append("unit costs missing for some SKUs are simulated as 60 % of the recent selling price")
    if lead_source.get("default"):
        notes.append("SKUs without a lead time use the organisation's default lead-time profile")
    policy_front = frontier(inputs.service_levels, policy_runs)
    rule_front = frontier(inputs.cover_weeks, rule_runs)
    rule_inv = matched.rule_inventory
    summary = DecisionSummary(
        skus=n,
        weeks=weeks,
        merchant_cover_weeks=supply.rule_cover_weeks,
        merchant_lookback_weeks=supply.rule_lookback_weeks,
        target_service_level=supply.service_level,
        review_period_weeks=supply.review_period_weeks,
        fill_rate_at_matched_inventory=MatchedFill(
            policy=json_safe(matched.policy_fill),
            rule=json_safe(matched.rule_fill),
            difference=matched.fill_difference,
        ),
        inventory_at_matched_fill=MatchedInventory(
            policy=json_safe(matched.policy_inventory),
            rule=json_safe(rule_inv),
            difference=matched.inventory_difference,
            relative_change=(
                json_safe((matched.policy_inventory - rule_inv) / rule_inv) if rule_inv > 0 else None
            ),
        ),
        policy_frontier=_frontier_points(policy_front),
        rule_frontier=_frontier_points(rule_front),
        matched=_matched_points(policy_front, rule_front),
        cost_source={str(k): int(v) for k, v in cost_source.items()},
        lead_time_source={str(k): int(v) for k, v in lead_source.items()},
        skipped=inputs.skipped,
        notes=notes,
    )
    target = policy_runs[inputs.service_levels.index(float(supply.service_level))]
    rule = rule_runs[merchant_index]
    per_sku = pd.DataFrame(
        {
            "sku": inputs.order,
            "policy_service_level": float(supply.service_level),
            "policy_fill_rate": target.fill_rate,
            "policy_average_on_hand": target.average_on_hand,
            "policy_stockout_weeks": target.stockout_weeks,
            "rule_cover_weeks": float(supply.rule_cover_weeks),
            "rule_fill_rate": rule.fill_rate,
            "rule_average_on_hand": rule.average_on_hand,
            "rule_stockout_weeks": rule.stockout_weeks,
            "lead_time_mean_weeks": [lt.mean for lt in inputs.lead_times],
            "cost_source": pd.Series(supply.inputs.cost_source)[inputs.keep].to_list(),
        }
    )
    return summary, per_sku


def empty_decision_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "sku": pd.Series(dtype=str),
            "policy_service_level": pd.Series(dtype=np.float64),
            "policy_fill_rate": pd.Series(dtype=np.float64),
            "policy_average_on_hand": pd.Series(dtype=np.float64),
            "policy_stockout_weeks": pd.Series(dtype=np.int64),
            "rule_cover_weeks": pd.Series(dtype=np.float64),
            "rule_fill_rate": pd.Series(dtype=np.float64),
            "rule_average_on_hand": pd.Series(dtype=np.float64),
            "rule_stockout_weeks": pd.Series(dtype=np.int64),
            "lead_time_mean_weeks": pd.Series(dtype=np.float64),
            "cost_source": pd.Series(dtype=str),
        }
    )


# --- job orchestration ----------------------------------------------------------------------------------


def _supply_context(db: Session, org_id: uuid.UUID, demand: pd.DataFrame) -> SupplyContext:
    settings_row = supply_settings(db, org_id)
    products = load_products(db, org_id)
    skus = sorted(demand["sku"].unique().tolist())
    prices = recent_prices(demand, pd.Timestamp(demand["week"].max())) if not demand.empty else pd.Series()
    return SupplyContext(
        review_period_weeks=int(settings_row.review_period_weeks),
        service_level=float(settings_row.service_level),
        rule_cover_weeks=int(settings_row.rule_cover_weeks),
        rule_lookback_weeks=int(settings_row.rule_lookback_weeks),
        inputs=supply_inputs(skus, products, prices, settings_row),
    )


def current_champion(db: Session, org_id: uuid.UUID, *, lock: bool = False) -> ModelVersion | None:
    bind_tenant(db, org_id)
    query = select(ModelVersion).where(
        ModelVersion.org_id == org_id, ModelVersion.stage == ModelStage.CHAMPION.value
    )
    if lock:
        query = query.with_for_update()
    return db.scalars(query).one_or_none()


def _mark_failed(database: Database, org_id: uuid.UUID, backtest_id: uuid.UUID, message: str) -> bool:
    """Record a deterministic failure. Returns False, writing nothing, when a concurrent copy of the job has
    already succeeded (its data or available families differed): its result must not be overwritten."""
    with database.tenant_tx(org_id) as db:
        backtest = db.scalars(
            select(Backtest).where(Backtest.org_id == org_id, Backtest.id == backtest_id).with_for_update()
        ).one()
        if backtest.status == BacktestStatus.SUCCEEDED.value:
            return False
        backtest.status = BacktestStatus.FAILED.value
        backtest.summary = {"error": message[:2000]}
        backtest.finished_at = utcnow()
        return True


class BacktestFailedError(Exception):
    """A deterministic failure (data or configuration); retrying would fail the same way."""


def run_backtest_job(
    database: Database, settings: Settings, org_id: uuid.UUID, backtest_id: uuid.UUID
) -> dict[str, Any]:
    with database.tenant_tx(org_id) as db:
        backtest = db.scalars(
            select(Backtest).where(Backtest.org_id == org_id, Backtest.id == backtest_id).with_for_update()
        ).one_or_none()
        if backtest is None:
            raise BacktestFailedError(f"backtest {backtest_id} not found")
        if backtest.status == BacktestStatus.SUCCEEDED.value:
            return {"backtest_id": str(backtest_id), "already_finished": True}
        backtest.status = BacktestStatus.RUNNING.value
        protocol = Protocol.from_config(backtest.config, settings)
        demand = load_demand(db, org_id)
        supply = _supply_context(db, org_id, demand)
        champion_row = current_champion(db, org_id)
        champion = (
            ChampionSpec(champion_row.id, champion_row.family, dict(champion_row.params))
            if champion_row is not None
            else None
        )

    try:
        computation = compute_backtest(demand, supply, protocol, champion)
    except ValueError as exc:
        if not _mark_failed(database, org_id, backtest_id, str(exc)):
            return {"backtest_id": str(backtest_id), "already_finished": True}
        raise BacktestFailedError(str(exc)) from exc
    try:
        root = org_root(settings, org_id)
        model_digest = ArtifactStore(root / "models").put_dir(computation.model_dir)
        detail_digest = ArtifactStore(root / "backtests").put_dir(computation.detail_dir)
    finally:
        computation.cleanup()

    with database.tenant_tx(org_id) as db:
        # Re-checked under the row lock: a copy of this job that ran concurrently (the job was reaped while
        # its first worker was still computing, or that worker's orphaned child finished) may have finished
        # first. Writing again would add a second candidate and overwrite the summary.
        backtest = db.scalars(
            select(Backtest).where(Backtest.org_id == org_id, Backtest.id == backtest_id).with_for_update()
        ).one()
        if backtest.status == BacktestStatus.SUCCEEDED.value:
            return {"backtest_id": str(backtest_id), "already_finished": True}
        version = ModelVersion(
            org_id=org_id,
            family=computation.best_family,
            params=json_safe(computation.best_params),
            calibration=computation.calibration,
            stage=ModelStage.CANDIDATE.value,
            data_hash=computation.data_hash,
            code_version=CODE_VERSION,
            artifact_digest=model_digest,
            metrics=computation.model_metrics | {"backtest_id": str(backtest_id)},
            parent_id=champion.model_version_id if champion else None,
        )
        db.add(version)
        db.flush()
        summary = computation.summary.model_copy(update={"candidate_model_version_id": version.id})
        backtest.summary = summary.model_dump(mode="json")
        backtest.artifact_digest = detail_digest
        backtest.status = BacktestStatus.SUCCEEDED.value
        backtest.finished_at = utcnow()
        audit.record(
            db,
            "backtest.completed",
            actor=audit.SYSTEM,
            org_id=org_id,
            target_type="backtest",
            target_id=backtest_id,
            details={"candidate_model_version_id": str(version.id), "best_model": computation.best_family},
        )
    return {
        "backtest_id": str(backtest_id),
        "candidate_model_version_id": str(version.id),
        "best_model": computation.best_family,
    }


# --- API ------------------------------------------------------------------------------------------------


def panel_weeks(db: Session, org_id: uuid.UUID) -> int:
    bind_tenant(db, org_id)
    first, last = db.execute(
        select(func.min(DemandWeekly.week), func.max(DemandWeekly.week)).where(DemandWeekly.org_id == org_id)
    ).one()
    if first is None or last is None:
        return 0
    return (last - first).days // 7 + 1


def request_backtest(
    db: Session, settings: Settings, access: OrgAccess, *, families: Sequence[str] | None, now: datetime
) -> Backtest:
    """Queue a backtest. The organisation row is locked first (the same lock promotions, rollbacks and the
    cycle take), so two simultaneous requests are serialised: the second sees the first's queued job
    (``backtest_in_progress``) and its metered usage (the monthly entitlement), instead of both passing the
    checks before either commits."""
    protocol = protocol_for(settings, families)
    lock_org(db, access.org_id)
    weeks = panel_weeks(db, access.org_id)
    if weeks < protocol.required_weeks:
        raise ConflictError(
            "insufficient_history",
            f"A backtest needs at least {protocol.required_weeks} weeks of order history.",
            details={"required_weeks": protocol.required_weeks, "available_weeks": weeks},
        )
    active = db.scalars(
        select(Backtest.id)
        .join(Job, Job.id == Backtest.job_id)
        .where(
            Backtest.org_id == access.org_id,
            Job.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
        )
        .limit(1)
    ).first()
    if active is not None:
        raise ConflictError(
            "backtest_in_progress",
            "A backtest is already queued or running.",
            details={"backtest_id": str(active)},
        )
    check_entitlement(db, access.org_id, Entitlement.BACKTESTS_PER_MONTH, now=now)
    backtest = create_backtest_record(db, access, protocol, now=now, job_id=None)
    job = enqueue(
        db,
        "backtest",
        org_id=access.org_id,
        payload={"backtest_id": str(backtest.id)},
        created_by=access.user_id,
        idempotency_key=f"backtest:{backtest.id}",
    )
    backtest.job_id = job.id
    return backtest


def create_backtest_record(
    db: Session, access: OrgAccess, protocol: Protocol, *, now: datetime, job_id: uuid.UUID | None
) -> Backtest:
    """Insert a queued backtest, meter it and audit the request (the caller enqueues or runs it)."""
    bind_tenant(db, access.org_id)
    backtest = Backtest(
        org_id=access.org_id,
        status=BacktestStatus.QUEUED.value,
        config=protocol.to_dict(),
        created_by=access.user_id,
        job_id=job_id,
    )
    db.add(backtest)
    db.flush()
    record_usage(db, access.org_id, UsageMetric.BACKTEST_RUNS, now=now)
    audit.record(
        db,
        "backtest.requested",
        actor=access.actor,
        org_id=access.org_id,
        target_type="backtest",
        target_id=backtest.id,
        details={"families": list(protocol.families)},
    )
    return backtest


def effective_status(backtest: Backtest, job: Job | None) -> tuple[str, str | None]:
    """The backtest's status, reporting a job that failed for good (retries exhausted) as failed."""
    unfinished = backtest.status in (BacktestStatus.QUEUED.value, BacktestStatus.RUNNING.value)
    if unfinished and job is not None and job.status in (JobStatus.FAILED.value, JobStatus.CANCELLED.value):
        return BacktestStatus.FAILED.value, job.error
    error = backtest.summary.get("error") if backtest.summary else None
    return backtest.status, error if isinstance(error, str) else None


def list_backtests(
    db: Session, org_id: uuid.UUID, *, offset: int, limit: int
) -> tuple[list[tuple[Backtest, Job | None]], int]:
    bind_tenant(db, org_id)
    total = db.scalar(select(func.count()).select_from(Backtest).where(Backtest.org_id == org_id)) or 0
    rows = db.execute(
        select(Backtest, Job)
        .outerjoin(Job, Job.id == Backtest.job_id)
        .where(Backtest.org_id == org_id)
        .order_by(Backtest.created_at.desc(), Backtest.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return [(b, j) for b, j in rows], int(total)


def get_backtest(db: Session, org_id: uuid.UUID, backtest_id: uuid.UUID) -> tuple[Backtest, Job | None]:
    bind_tenant(db, org_id)
    row = db.execute(
        select(Backtest, Job)
        .outerjoin(Job, Job.id == Backtest.job_id)
        .where(Backtest.org_id == org_id, Backtest.id == backtest_id)
    ).one_or_none()
    if row is None:
        raise not_found("backtest")
    return row[0], row[1]


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return [json_safe(r) for r in frame.to_dict("records")]


def sku_detail(
    db: Session, settings: Settings, org_id: uuid.UUID, backtest_id: uuid.UUID, sku: str
) -> dict[str, Any]:
    backtest, _ = get_backtest(db, org_id, backtest_id)
    if backtest.artifact_digest is None:
        raise ConflictError(
            "backtest_not_ready", "The backtest has not finished.", details={"status": backtest.status}
        )
    try:
        directory = ArtifactStore(org_root(settings, org_id) / "backtests").get_dir(backtest.artifact_digest)
    except ArtifactError as exc:
        raise ConflictError(
            "artifact_corrupt", "The backtest's stored detail failed verification and cannot be shown."
        ) from exc
    selector = [("sku", "==", sku)]
    metrics = pd.read_parquet(directory / "sku_metrics.parquet", filters=selector)
    if metrics.empty:
        raise not_found("sku")
    forecasts = pd.read_parquet(directory / "forecasts.parquet", filters=selector)
    decisions = pd.read_parquet(directory / "sku_decisions.parquet", filters=selector)
    series: dict[str, list[dict[str, Any]]] = {}
    for label, frame in forecasts.sort_values(["origin", "h"]).groupby("model", sort=True):
        series[str(label)] = [
            {
                "origin": r["origin"],
                "h": r["h"],
                "week": r["week"],
                "y": r["y"],
                "quantiles": {
                    f"{q:g}": r[c] for q, c in zip(FAN_LEVELS, level_cols(FAN_LEVELS), strict=True)
                },
            }
            for r in _records(frame)
        ]
    return {
        "backtest_id": backtest_id,
        "sku": sku,
        "cls": str(metrics["cls"].iloc[0]) if metrics["cls"].notna().any() else None,
        "metrics": _records(metrics.drop(columns=["sku", "cls"])),
        "forecasts": series,
        "decision": _records(decisions.drop(columns=["sku"]))[0] if not decisions.empty else None,
    }
