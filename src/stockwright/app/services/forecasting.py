"""Forecast runs with the champion (ARCHITECTURE §5 Forecasts, §6 ``forecast``, §11; PRD FR-8).

A run loads the champion's artifact (verified against its SHA-256 manifest; a corrupt artifact fails the run,
leaves the champion in place and records an alert), forecasts every active SKU from the last complete week
(the origin) for ``HORIZON`` weeks and applies the champion's stored calibration. Local models are refit at
the origin (their fit only records the cutoff; they estimate per series at prediction time); global models
(LightGBM) predict with the booster trained when the version was created. Quantiles are stored in
``ml.constants.LEVELS`` order.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Final

import numpy as np
import pandas as pd
from sqlalchemy import func, insert, select, text
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.db import Database, bind_tenant
from stockwright.app.errors import ConflictError, not_found
from stockwright.app.models import DemandWeekly, ForecastRun, ForecastValue, Job, ModelVersion, UsageMetric
from stockwright.app.services import audit
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.backtests import current_champion, panel_weeks
from stockwright.app.services.billing import record_usage
from stockwright.app.services.jobs import active_job, enqueue
from stockwright.app.services.members import lock_org
from stockwright.app.services.panel import load_demand
from stockwright.app.storage import org_root
from stockwright.ml.artifacts import ArtifactError, ArtifactStore
from stockwright.ml.calibration import Calibrator, normalising_scale
from stockwright.ml.constants import HORIZON, LEVELS, quantile_matrix
from stockwright.ml.data.classify import classify
from stockwright.ml.models import load_model

logger = logging.getLogger(__name__)
# Message of the warning logged when a champion's stored model fails verification (OBSERVABILITY alert).
ARTIFACT_FAILED_MESSAGE: Final[str] = "champion artifact failed verification"

HISTORY_WEEKS: Final[int] = 52
_BATCH: Final[int] = 5_000


def mean_weights(levels: tuple[float, ...] = LEVELS) -> tuple[float, ...]:
    """Weights w with ``sum(w * q)`` the mean of a distribution given by its quantiles ``q`` at ``levels``.

    The mean is the integral of the quantile function over (0, 1); this is the trapezoid rule between the
    levels, with the function held at the outermost quantile beyond them (the tails past 1 % and 99 % add
    nothing, so a heavy right tail is understated slightly). The weights sum to 1.
    """
    tau, n = levels, len(levels)
    weights = [(tau[min(i + 1, n - 1)] - tau[max(i - 1, 0)]) / 2.0 for i in range(n)]
    weights[0] += tau[0]  # the quantile function held at the first quantile on (0, tau_1)
    weights[-1] += 1.0 - tau[-1]  # and at the last one on (tau_n, 1)
    return tuple(weights)


_SUMMARY_SQL: Final[str] = """
WITH rows AS (
    SELECT v.sku, v.h, v.quantiles,
           (SELECT sum(q * w)
              FROM unnest(v.quantiles, CAST(:mean_weights AS double precision[])) AS t(q, w)) AS weekly_mean
      FROM forecast_values v
     WHERE v.org_id = :org AND v.run_id = :run
       AND (CAST(:pattern AS text) IS NULL OR v.sku ILIKE :pattern ESCAPE '\\')
)
SELECT sku,
       max(quantiles[:p10]) FILTER (WHERE h = 1) AS next_p10,
       max(quantiles[:p50]) FILTER (WHERE h = 1) AS next_p50,
       max(quantiles[:p90]) FILTER (WHERE h = 1) AS next_p90,
       sum(weekly_mean) AS horizon_expected_total,
       count(*) OVER () AS total_count
  FROM rows
 GROUP BY sku
 ORDER BY sku
 LIMIT :limit OFFSET :offset
"""
# A page past the last SKU has no row to carry the window count, so that case counts separately.
_SUMMARY_COUNT_SQL: Final[str] = """
SELECT count(DISTINCT v.sku)
  FROM forecast_values v
 WHERE v.org_id = :org AND v.run_id = :run
   AND (CAST(:pattern AS text) IS NULL OR v.sku ILIKE :pattern ESCAPE '\\')
"""


class ForecastFailedError(Exception):
    """A deterministic failure (no champion, corrupt artifact, unusable data): not retried."""


@dataclass(frozen=True)
class ChampionSnapshot:
    id: uuid.UUID
    family: str
    artifact_digest: str | None
    calibration: dict[str, Any] | None


def request_forecast(db: Session, access: OrgAccess, *, now: Any) -> Job:
    # The organisation row lock serialises simultaneous requests, so the second one sees the first's queued
    # job instead of both passing the "no active forecast" check before either commits.
    lock_org(db, access.org_id)
    champion = current_champion(db, access.org_id)
    if champion is None:
        raise ConflictError("no_champion", "Promote a model to champion before forecasting.")
    if panel_weeks(db, access.org_id) == 0:
        raise ConflictError("no_demand", "Upload order history before forecasting.")
    existing = active_job(db, access.org_id, "forecast")
    if existing is not None:
        return existing
    job = enqueue(db, "forecast", org_id=access.org_id, payload={}, created_by=access.user_id)
    record_usage(db, access.org_id, UsageMetric.FORECAST_RUNS, now=now)
    return job


def compute_forecast(
    settings: Settings, org_id: uuid.UUID, champion: ChampionSnapshot, demand: pd.DataFrame
) -> pd.DataFrame:
    """Calibrated Forecast frame from the champion at the panel's last week."""
    if demand.empty:
        raise ForecastFailedError("there is no weekly demand to forecast from")
    if champion.artifact_digest is None or champion.calibration is None:
        raise ForecastFailedError("the champion has no stored model artifact or calibration")
    try:
        directory = ArtifactStore(org_root(settings, org_id) / "models").get_dir(champion.artifact_digest)
    except ArtifactError as exc:
        raise ForecastFailedError(f"the champion's artifact failed verification: {exc}") from exc
    model = load_model(directory)
    origin = pd.Timestamp(demand["week"].max())
    if not model.is_global:
        model.fit(demand, origin)
    elif model.cutoff is not None and origin < model.cutoff:
        raise ForecastFailedError("the demand panel ends before the champion's training cutoff")
    forecast = model.predict(demand, origin, HORIZON, LEVELS)
    classes = {str(k): str(v) for k, v in classify(demand, origin).items()}
    scales = {str(k): float(v) for k, v in normalising_scale(demand, origin).items()}
    calibrator = Calibrator.from_dict(champion.calibration)
    return calibrator.apply(forecast, classes, scales)


def run_forecast(
    database: Database, settings: Settings, org_id: uuid.UUID, *, job_id: uuid.UUID | None
) -> dict[str, Any]:
    """Forecast with the current champion and store the run (idempotent per job)."""
    with database.tenant_tx(org_id) as db:
        if job_id is not None:
            existing = db.scalars(
                select(ForecastRun).where(ForecastRun.org_id == org_id, ForecastRun.job_id == job_id)
            ).one_or_none()
            if existing is not None:
                return {"forecast_run_id": str(existing.id), "already_finished": True}
        row = current_champion(db, org_id)
        if row is None:
            raise ForecastFailedError("the organisation has no champion model")
        champion = ChampionSnapshot(row.id, row.family, row.artifact_digest, row.calibration)
        demand = load_demand(db, org_id)
    try:
        calibrated = compute_forecast(settings, org_id, champion, demand)
    except ForecastFailedError as exc:
        if "verification" in str(exc):
            logger.warning(
                ARTIFACT_FAILED_MESSAGE,
                extra={"org_id": str(org_id), "model_version_id": str(champion.id), "error": str(exc)[:500]},
            )
            with database.tenant_tx(org_id) as db:
                audit.record(
                    db,
                    "model.artifact_corrupt",
                    actor=audit.SYSTEM,
                    org_id=org_id,
                    target_type="model_version",
                    target_id=champion.id,
                    details={"error": str(exc)[:500]},
                )
        raise
    origin = pd.Timestamp(calibrated["origin"].iloc[0]).date()
    with database.tenant_tx(org_id) as db:
        run = ForecastRun(org_id=org_id, model_version_id=champion.id, origin=origin, job_id=job_id)
        db.add(run)
        db.flush()
        quantiles = quantile_matrix(calibrated, LEVELS)
        rows = [
            {
                "run_id": run.id,
                "org_id": org_id,
                "sku": str(sku),
                "h": int(h),
                "week": pd.Timestamp(week).date(),
                "quantiles": [float(q) for q in quantiles[i]],
            }
            for i, (sku, h, week) in enumerate(
                zip(calibrated["sku"], calibrated["h"], calibrated["week"], strict=True)
            )
        ]
        for start in range(0, len(rows), _BATCH):
            db.execute(insert(ForecastValue), rows[start : start + _BATCH])
        run_id = run.id
    return {
        "forecast_run_id": str(run_id),
        "origin": origin.isoformat(),
        "skus": int(calibrated["sku"].nunique()),
        "model_version_id": str(champion.id),
    }


def latest_run(db: Session, org_id: uuid.UUID) -> tuple[ForecastRun, ModelVersion] | None:
    bind_tenant(db, org_id)
    row = db.execute(
        select(ForecastRun, ModelVersion)
        .join(
            ModelVersion,
            (ModelVersion.org_id == ForecastRun.org_id) & (ModelVersion.id == ForecastRun.model_version_id),
        )
        .where(ForecastRun.org_id == org_id)
        .order_by(ForecastRun.created_at.desc(), ForecastRun.id.desc())
        .limit(1)
    ).one_or_none()
    return (row[0], row[1]) if row is not None else None


def get_run(db: Session, org_id: uuid.UUID, run_id: uuid.UUID) -> tuple[ForecastRun, ModelVersion]:
    bind_tenant(db, org_id)
    row = db.execute(
        select(ForecastRun, ModelVersion)
        .join(
            ModelVersion,
            (ModelVersion.org_id == ForecastRun.org_id) & (ModelVersion.id == ForecastRun.model_version_id),
        )
        .where(ForecastRun.org_id == org_id, ForecastRun.id == run_id)
    ).one_or_none()
    if row is None:
        raise not_found("forecast_run")
    return row[0], row[1]


def run_sku_count(db: Session, org_id: uuid.UUID, run_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count(func.distinct(ForecastValue.sku))).where(
                ForecastValue.org_id == org_id, ForecastValue.run_id == run_id
            )
        )
        or 0
    )


def _like(query: str | None) -> str | None:
    if query is None or not query.strip():
        return None
    return "%" + query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def latest_summary(
    db: Session, org_id: uuid.UUID, *, query: str | None, offset: int, limit: int
) -> tuple[ForecastRun, ModelVersion, list[dict[str, Any]], int]:
    found = latest_run(db, org_id)
    if found is None:
        raise not_found("forecast_run")
    run, model = found
    positions = {"p10": LEVELS.index(0.1) + 1, "p50": LEVELS.index(0.5) + 1, "p90": LEVELS.index(0.9) + 1}
    result = db.execute(
        text(_SUMMARY_SQL),
        {
            "org": org_id,
            "run": run.id,
            "pattern": _like(query),
            "limit": limit,
            "offset": offset,
            "mean_weights": list(mean_weights()),
            **positions,
        },
    )
    rows = [dict(r) for r in result.mappings()]
    if rows:
        total = int(rows[0]["total_count"])
    elif offset > 0:
        count_params = {"org": org_id, "run": run.id, "pattern": _like(query)}
        total = int(db.execute(text(_SUMMARY_COUNT_SQL), count_params).scalar_one())
    else:
        total = 0
    skus = [r["sku"] for r in rows]
    recent = _recent_means(db, org_id, skus, run.origin)
    items = [
        {
            "sku": r["sku"],
            "next_week": {"p10": r["next_p10"], "p50": r["next_p50"], "p90": r["next_p90"]},
            "horizon_expected_total": r["horizon_expected_total"],
            "recent_weekly_mean": recent.get(r["sku"]),
        }
        for r in rows
    ]
    return run, model, items, total


def _recent_means(db: Session, org_id: uuid.UUID, skus: list[str], origin: date) -> dict[str, float]:
    if not skus:
        return {}
    rows = db.execute(
        select(DemandWeekly.sku, func.avg(DemandWeekly.quantity))
        .where(
            DemandWeekly.org_id == org_id,
            DemandWeekly.sku.in_(skus),
            DemandWeekly.week > origin - timedelta(weeks=8),
            DemandWeekly.week <= origin,
        )
        .group_by(DemandWeekly.sku)
    ).all()
    return {sku: float(mean) for sku, mean in rows}


def sku_fan(db: Session, org_id: uuid.UUID, run_id: uuid.UUID, sku: str) -> dict[str, Any]:
    run, model = get_run(db, org_id, run_id)
    values = db.scalars(
        select(ForecastValue)
        .where(ForecastValue.org_id == org_id, ForecastValue.run_id == run.id, ForecastValue.sku == sku)
        .order_by(ForecastValue.h)
    ).all()
    if not values:
        raise not_found("sku")
    history = db.execute(
        select(DemandWeekly.week, DemandWeekly.quantity, DemandWeekly.closed)
        .where(
            DemandWeekly.org_id == org_id,
            DemandWeekly.sku == sku,
            DemandWeekly.week > run.origin - timedelta(weeks=HISTORY_WEEKS),
        )
        .order_by(DemandWeekly.week)
    ).all()
    labels = [f"{q:g}" for q in LEVELS]
    return {
        "run_id": run.id,
        "sku": sku,
        "origin": run.origin,
        "model_version_id": model.id,
        "family": model.family,
        "levels": list(LEVELS),
        "forecast": [
            {
                "h": v.h,
                "week": v.week,
                "quantiles": dict(zip(labels, (float(q) for q in v.quantiles), strict=True)),
            }
            for v in values
        ],
        "history": [
            {"week": week, "quantity": float(quantity), "closed": closed}
            for week, quantity, closed in history
            if week <= run.origin
        ],
        "actuals": [
            {"week": week, "quantity": float(quantity), "closed": closed}
            for week, quantity, closed in history
            if week > run.origin
        ],
    }


def quantile_cube(db: Session, org_id: uuid.UUID, run_id: uuid.UUID) -> tuple[list[str], np.ndarray]:
    """``(skus, Q)`` of a run with ``Q`` of shape ``(n, HORIZON, len(LEVELS))``; SKUs missing a horizon are
    left out."""
    rows = db.execute(
        select(ForecastValue.sku, ForecastValue.h, ForecastValue.quantiles)
        .where(ForecastValue.org_id == org_id, ForecastValue.run_id == run_id)
        .order_by(ForecastValue.sku, ForecastValue.h)
    ).all()
    frame = pd.DataFrame(rows, columns=["sku", "h", "quantiles"])
    counts = frame.groupby("sku")["h"].nunique()
    complete = sorted(counts.index[counts == HORIZON].astype(str))
    frame = frame.loc[frame["sku"].isin(complete)]
    cube = np.asarray(frame["quantiles"].to_list(), dtype=np.float64).reshape(
        len(complete), HORIZON, len(LEVELS)
    )
    return complete, cube
