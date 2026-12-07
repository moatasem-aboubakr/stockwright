"""Monitoring endpoints (ARCHITECTURE §5 Monitoring): coverage and loss series per model version with the
breach rule applied, rollback events, and the weekly cycle job."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from stockwright.app.api.deps import AnalystAccess, DbDep, SettingsDep
from stockwright.app.api.jobs import JobView
from stockwright.app.api.product_deps import ReadAccess
from stockwright.app.services import cycles, monitoring

router = APIRouter(tags=["monitoring"])


class MonitoringRule(BaseModel):
    metric: str
    nominal: float
    window_weeks: int
    alpha: float
    min_observations: int
    description: str


class BreachCheckView(BaseModel):
    window_end: date
    weeks: int
    covered: int
    n: int
    coverage: float
    upper_bound: float
    threshold: float
    breach: bool


class BreachView(BreachCheckView):
    model_version_id: uuid.UUID


class MonitorPointView(BaseModel):
    week: date
    coverage80: float | None
    coverage95: float | None
    sql: float | None
    n: int
    rolling_coverage80: float | None
    rolling_upper_bound: float | None
    breach: bool


class SeriesView(BaseModel):
    model_version_id: uuid.UUID
    family: str
    stage: str
    points: list[MonitorPointView]


class EventView(BaseModel):
    """A sanitised model event: the full entry (including error text) is in the admin-only audit log."""

    created_at: datetime
    action: str
    target_id: str | None
    model_version_id: uuid.UUID | None = None
    previous_champion_id: uuid.UUID | None = None
    restored_model_version_id: uuid.UUID | None = None
    outcome: str | None = None
    reason: Literal["manual", "coverage_breach"] | None = None
    details: dict[str, str] = Field(
        default_factory=dict,
        description="Deprecated: only the whitelisted key 'reason' (same value as the reason field).",
    )


class MonitoringView(BaseModel):
    champion_id: uuid.UUID | None
    rule: MonitoringRule
    current: BreachCheckView | None
    series: list[SeriesView]
    breaches: list[BreachView]
    events: list[EventView]


@router.get("/orgs/{org_id}/monitoring", response_model=MonitoringView)
def get_monitoring(
    access: ReadAccess, db: DbDep, settings: SettingsDep, model_version_id: uuid.UUID | None = None
) -> MonitoringView:
    return MonitoringView.model_validate(
        monitoring.overview(db, settings, access.org_id, model_version_id=model_version_id)
    )


@router.post("/orgs/{org_id}/cycles", response_model=JobView, status_code=status.HTTP_202_ACCEPTED)
def run_cycle(access: AnalystAccess, db: DbDep) -> JobView:
    job = cycles.request_cycle(db, access)
    db.flush()
    db.refresh(job)
    return JobView.of(job)
