"""Live coverage monitoring (ARCHITECTURE §5 Monitoring, §11; PRD FR-10).

Scoring: once the actual demand of a target week is known, the forecasts made for it are scored into
``monitor_points`` (one row per model version and target week): 80 % and 95 % central-interval coverage over
SKUs, mean scaled quantile loss (scaled per SKU by the one-step naive error up to the run's origin) and the
number of SKUs. When several runs of a version forecast the same week, the most recent one (the smallest
horizon) is scored, so the series is the one-step-ahead view whenever the cycle runs weekly. Known closure
weeks (``demand_weekly.closed``: no order line at all that week) are excluded from coverage and loss: their
zero actual says the shop was shut, not that demand fell outside the interval. A week in which every SKU was
closed is still recorded (``n = 0``, no coverage) so it is not re-scored, and the breach rule skips it.

Events: the overview lists model events (promotion, rollback, corrupt artifact, breach) for every reader as a
sanitised summary (action, time, model ids, outcome or reason from a fixed vocabulary). Free-text details
such as artifact verification errors stay in the admin-only audit log.

Breach rule (pre-defined, ADR-0005): over the last ``MONITOR_WINDOW_WEEKS`` (default 4) scored weeks of the
champion, pool the SKU-weeks: k covered out of n. The champion breaches when the one-sided
``1 - MONITOR_BREACH_ALPHA`` (default 99 %) Clopper-Pearson upper bound of its 80 % coverage is below 0.80,
i.e. the data reject "coverage is at least nominal" at level alpha. At least ``MONITOR_WINDOW_WEEKS`` scored
weeks and ``MONITOR_MIN_OBSERVATIONS`` SKU-weeks are required before the rule can fire. SKU-weeks within a
week share shocks, so the binomial bound is optimistic about precision; the small alpha keeps false alarms
rare in practice, and a breach triggers a rollback, never a promotion.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, Final

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.db import bind_tenant
from stockwright.app.models import (
    AuditLog,
    ForecastRun,
    ForecastValue,
    ModelStage,
    ModelVersion,
    MonitorPoint,
)
from stockwright.app.services.backtests import current_champion
from stockwright.app.services.panel import json_safe, load_demand
from stockwright.ml import stats
from stockwright.ml.constants import LEVELS, SQL_LEVELS, level_cols, quantile_matrix
from stockwright.ml.metrics import metric_scale, scaled_quantile_loss

NOMINAL_COVERAGE: Final[float] = 0.8
EVENT_ACTIONS: Final[tuple[str, ...]] = (
    "model.promoted",
    "model.rolled_back",
    "model.artifact_corrupt",
    "monitoring.breach",
)
# The only detail values readers see: anything else in an audit entry stays in the admin audit log.
ROLLBACK_REASONS: Final[frozenset[str]] = frozenset({"manual", "coverage_breach"})
EVENT_OUTCOMES: Final[dict[str, str]] = {
    "model.promoted": "promoted",
    "model.rolled_back": "rolled_back",
    "model.artifact_corrupt": "artifact_failed_verification",
    "monitoring.breach": "coverage_breach",
}


def _uuid_or_none(value: Any) -> str | None:
    try:
        return str(uuid.UUID(str(value))) if value is not None else None
    except ValueError:
        return None


def sanitised_event(entry: AuditLog) -> dict[str, Any]:
    """A model event as readers see it: no free text from the audit entry's details."""
    details = entry.details if isinstance(entry.details, dict) else {}
    model_id = _uuid_or_none(entry.target_id)
    previous: str | None = None
    restored: str | None = None
    reason: str | None = None
    if entry.action == "model.rolled_back":
        model_id = _uuid_or_none(details.get("from")) or model_id
        restored = _uuid_or_none(details.get("to"))
        raw_reason = details.get("reason")
        reason = raw_reason if isinstance(raw_reason, str) and raw_reason in ROLLBACK_REASONS else None
    elif entry.action == "model.promoted":
        previous = _uuid_or_none(details.get("champion_id"))
    safe: dict[str, str] = {}
    if reason is not None:
        safe["reason"] = reason
    return {
        "created_at": entry.created_at,
        "action": entry.action,
        "target_id": model_id,
        "model_version_id": model_id,
        "previous_champion_id": previous,
        "restored_model_version_id": restored,
        "outcome": EVENT_OUTCOMES.get(entry.action),
        "reason": reason,
        # Kept for clients of the earlier response shape; only whitelisted keys, never free text.
        "details": safe,
    }


@dataclass(frozen=True)
class BreachCheck:
    window_end: date
    weeks: int
    covered: int
    n: int
    coverage: float
    upper_bound: float
    threshold: float
    breach: bool


def breach_check(
    points: list[tuple[date, float | None, int]], *, window: int, alpha: float, min_observations: int
) -> BreachCheck | None:
    """Apply the breach rule to ``(week, coverage80, n)`` points (any order); None if not enough data."""
    usable = sorted((p for p in points if p[1] is not None and p[2] > 0), key=lambda p: p[0])[-window:]
    if len(usable) < window:
        return None
    covered = round(sum(float(c) * n for _, c, n in usable if c is not None))
    total = sum(n for _, _, n in usable)
    if total < min_observations:
        return None
    _, upper = stats.clopper_pearson(covered, total, confidence=1.0 - 2.0 * alpha)
    return BreachCheck(
        window_end=usable[-1][0],
        weeks=len(usable),
        covered=covered,
        n=total,
        coverage=covered / total,
        upper_bound=upper,
        threshold=NOMINAL_COVERAGE,
        breach=upper < NOMINAL_COVERAGE,
    )


def _scored_frame(values: pd.DataFrame, demand: pd.DataFrame) -> pd.DataFrame:
    """Join the latest forecast per (sku, week) with its actual and the SKU scale at the run's origin."""
    latest = values.sort_values("origin").groupby(["sku", "week"], sort=False).tail(1)
    quantiles = pd.DataFrame(latest["quantiles"].to_list(), columns=level_cols(LEVELS), index=latest.index)
    frame = pd.concat([latest.drop(columns=["quantiles"]), quantiles], axis=1)
    frame = frame.merge(demand.loc[:, ["sku", "week", "y", "closed"]], on=["sku", "week"], how="inner")
    scales = []
    for origin in frame["origin"].unique():
        scale = metric_scale(demand, pd.Timestamp(origin)).rename("scale").reset_index()
        scales.append(scale.assign(origin=origin))
    if not scales:
        return frame.assign(scale=np.nan)
    return frame.merge(pd.concat(scales, ignore_index=True), on=["sku", "origin"], how="left")


def score_forecasts(db: Session, org_id: uuid.UUID) -> int:
    """Insert monitor points for every observed target week not yet scored; returns how many were added."""
    bind_tenant(db, org_id)
    demand = load_demand(db, org_id)
    if demand.empty:
        return 0
    panel_end = pd.Timestamp(demand["week"].max()).date()
    scored = select(MonitorPoint.week).where(
        MonitorPoint.org_id == org_id, MonitorPoint.model_version_id == ForecastRun.model_version_id
    )
    rows = db.execute(
        select(
            ForecastRun.model_version_id,
            ForecastRun.origin,
            ForecastValue.sku,
            ForecastValue.week,
            ForecastValue.quantiles,
        )
        .join(
            ForecastRun,
            (ForecastRun.org_id == ForecastValue.org_id) & (ForecastRun.id == ForecastValue.run_id),
        )
        .where(
            ForecastValue.org_id == org_id,
            ForecastValue.week <= panel_end,
            ForecastValue.week > ForecastRun.origin,
            ForecastValue.week.not_in(scored),
        )
    ).all()
    if not rows:
        return 0
    values = pd.DataFrame(rows, columns=["model_version_id", "origin", "sku", "week", "quantiles"])
    values["origin"] = pd.to_datetime(values["origin"]).astype("datetime64[ns]")
    values["week"] = pd.to_datetime(values["week"]).astype("datetime64[ns]")
    added = 0
    for version_id, part in values.groupby("model_version_id", sort=True):
        frame = _scored_frame(part.drop(columns=["model_version_id"]), demand)
        for week, group in frame.groupby("week", sort=True):
            point = _point(group)
            statement = insert(MonitorPoint).values(
                org_id=org_id, model_version_id=version_id, week=pd.Timestamp(str(week)).date(), **point
            )
            inserted = db.execute(
                statement.on_conflict_do_nothing(
                    index_elements=["org_id", "model_version_id", "week"]
                ).returning(MonitorPoint.week)
            ).scalar_one_or_none()
            added += int(inserted is not None)
    return added


def _point(frame: pd.DataFrame) -> dict[str, Any]:
    group = frame.loc[~frame["closed"].astype(bool)]
    if group.empty:  # every SKU was closed that week: nothing to score, but mark the week as handled
        return {"coverage80": None, "coverage95": None, "sql": None, "n": 0}
    y = group["y"].to_numpy(dtype=np.float64)
    low80, high80 = (group[c].to_numpy(dtype=np.float64) for c in level_cols((0.1, 0.9)))
    low95, high95 = (group[c].to_numpy(dtype=np.float64) for c in level_cols((0.025, 0.975)))
    scale = group["scale"].to_numpy(dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        sql = scaled_quantile_loss(y, quantile_matrix(group, SQL_LEVELS), SQL_LEVELS, scale)
    finite = sql[np.isfinite(sql)]
    return {
        "coverage80": float(np.mean((y >= low80) & (y <= high80))),
        "coverage95": float(np.mean((y >= low95) & (y <= high95))),
        "sql": float(finite.mean()) if finite.size else None,
        "n": int(y.size),
    }


def points_for(db: Session, org_id: uuid.UUID, version_id: uuid.UUID) -> list[MonitorPoint]:
    bind_tenant(db, org_id)
    return list(
        db.scalars(
            select(MonitorPoint)
            .where(MonitorPoint.org_id == org_id, MonitorPoint.model_version_id == version_id)
            .order_by(MonitorPoint.week)
        )
    )


def check_version(
    db: Session, settings: Settings, org_id: uuid.UUID, version_id: uuid.UUID
) -> BreachCheck | None:
    points = points_for(db, org_id, version_id)
    return breach_check(
        [(p.week, p.coverage80, p.n) for p in points],
        window=settings.monitor_window_weeks,
        alpha=settings.monitor_breach_alpha,
        min_observations=settings.monitor_min_observations,
    )


def rule_description(settings: Settings) -> dict[str, Any]:
    return {
        "metric": "coverage80",
        "nominal": NOMINAL_COVERAGE,
        "window_weeks": settings.monitor_window_weeks,
        "alpha": settings.monitor_breach_alpha,
        "min_observations": settings.monitor_min_observations,
        "description": (
            f"Breach when the one-sided {100 * (1 - settings.monitor_breach_alpha):g} % Clopper-Pearson "
            f"upper bound of pooled 80 % coverage over the last {settings.monitor_window_weeks} scored weeks "
            f"is below {NOMINAL_COVERAGE:.2f}. The weekly cycle then rolls the champion back to the previous "
            "champion; a first champion has none, so it stays in place and the breach is flagged where its "
            "forecasts are used."
        ),
    }


def overview(
    db: Session, settings: Settings, org_id: uuid.UUID, *, model_version_id: uuid.UUID | None
) -> dict[str, Any]:
    bind_tenant(db, org_id)
    query = select(ModelVersion).where(ModelVersion.org_id == org_id)
    if model_version_id is not None:
        query = query.where(ModelVersion.id == model_version_id)
    versions = list(db.scalars(query.order_by(ModelVersion.created_at)))
    # The filter narrows the series only: the champion and its breach check describe the organisation.
    champion = current_champion(db, org_id)
    series: list[dict[str, Any]] = []
    breaches: list[dict[str, Any]] = []
    for version in versions:
        points = points_for(db, org_id, version.id)
        if not points and version.stage != ModelStage.CHAMPION.value:
            continue
        rendered = []
        history: list[tuple[date, float | None, int]] = []
        for point in points:
            history.append((point.week, point.coverage80, point.n))
            check = breach_check(
                history,
                window=settings.monitor_window_weeks,
                alpha=settings.monitor_breach_alpha,
                min_observations=settings.monitor_min_observations,
            )
            rendered.append(
                {
                    "week": point.week,
                    "coverage80": point.coverage80,
                    "coverage95": point.coverage95,
                    "sql": point.sql,
                    "n": point.n,
                    "rolling_coverage80": check.coverage if check else None,
                    "rolling_upper_bound": check.upper_bound if check else None,
                    "breach": bool(check and check.breach),
                }
            )
            if check is not None and check.breach:
                breaches.append({"model_version_id": version.id, **asdict(check)})
        series.append(
            {
                "model_version_id": version.id,
                "family": version.family,
                "stage": version.stage,
                "points": rendered,
            }
        )
    events = db.scalars(
        select(AuditLog)
        .where(AuditLog.org_id == org_id, AuditLog.action.in_(EVENT_ACTIONS))
        .order_by(AuditLog.id.desc())
        .limit(50)
    )
    current = check_version(db, settings, org_id, champion.id) if champion is not None else None
    view: dict[str, Any] = json_safe(
        {
            "champion_id": champion.id if champion else None,
            "rule": rule_description(settings),
            "current": asdict(current) if current else None,
            "series": series,
            "breaches": breaches,
            "events": [sanitised_event(e) for e in events],
        }
    )
    return view
