"""Backtest endpoints (ARCHITECTURE §5 Backtests): request a backtest job, read its evidence report and the
per-SKU detail."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field

from stockwright.app.api.deps import AnalystAccess, DbDep, NowDep, SettingsDep
from stockwright.app.api.product_deps import Limit, Offset, Page, ReadAccess
from stockwright.app.models import Backtest, BacktestStatus, Job
from stockwright.app.services import backtests
from stockwright.app.services.backtests import BacktestSummary, Headline

router = APIRouter(tags=["backtests"])


class BacktestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    families: list[str] | None = Field(
        default=None, min_length=1, max_length=12, description="Model families to compare (default: all)"
    )


class BacktestView(BaseModel):
    id: uuid.UUID
    status: BacktestStatus
    error: str | None
    job_id: uuid.UUID | None
    config: dict[str, Any]
    headline: Headline | None
    summary: BacktestSummary | None
    created_at: datetime
    finished_at: datetime | None


class SkuMetric(BaseModel):
    model: str
    sql: float | None
    coverage_80: float | None
    coverage_95: float | None
    n: int


class BacktestForecastPoint(BaseModel):
    origin: date
    h: int
    week: date
    y: float | None
    quantiles: dict[str, float | None]


class SkuDecision(BaseModel):
    policy_service_level: float
    policy_fill_rate: float | None
    policy_average_on_hand: float | None
    policy_stockout_weeks: int
    rule_cover_weeks: float
    rule_fill_rate: float | None
    rule_average_on_hand: float | None
    rule_stockout_weeks: int
    lead_time_mean_weeks: float
    cost_source: str


class BacktestSkuDetail(BaseModel):
    backtest_id: uuid.UUID
    sku: str
    cls: str | None
    metrics: list[SkuMetric]
    forecasts: dict[str, list[BacktestForecastPoint]]
    decision: SkuDecision | None


def _view(backtest: Backtest, job: Job | None, *, full: bool) -> BacktestView:
    state, error = backtests.effective_status(backtest, job)
    summary = (
        BacktestSummary.model_validate(backtest.summary)
        if state == BacktestStatus.SUCCEEDED.value and backtest.summary
        else None
    )
    return BacktestView(
        id=backtest.id,
        status=BacktestStatus(state),
        error=error,
        job_id=backtest.job_id,
        config=backtest.config,
        headline=summary.headline if summary else None,
        summary=summary if full else None,
        created_at=backtest.created_at,
        finished_at=backtest.finished_at,
    )


@router.post("/orgs/{org_id}/backtests", response_model=BacktestView, status_code=status.HTTP_202_ACCEPTED)
def request_backtest(
    access: AnalystAccess, db: DbDep, settings: SettingsDep, now: NowDep, body: BacktestRequest | None = None
) -> BacktestView:
    requested = body.families if body is not None else None
    backtest = backtests.request_backtest(db, settings, access, families=requested, now=now)
    db.flush()
    db.refresh(backtest)
    return _view(backtest, None, full=False)


@router.get("/orgs/{org_id}/backtests", response_model=Page[BacktestView])
def list_backtests(
    access: ReadAccess, db: DbDep, offset: Offset = 0, limit: Limit = 20
) -> Page[BacktestView]:
    rows, total = backtests.list_backtests(db, access.org_id, offset=offset, limit=limit)
    return Page[BacktestView](
        items=[_view(b, j, full=False) for b, j in rows], total=total, offset=offset, limit=limit
    )


@router.get("/orgs/{org_id}/backtests/{backtest_id}", response_model=BacktestView)
def get_backtest(backtest_id: uuid.UUID, access: ReadAccess, db: DbDep) -> BacktestView:
    backtest, job = backtests.get_backtest(db, access.org_id, backtest_id)
    return _view(backtest, job, full=True)


@router.get("/orgs/{org_id}/backtests/{backtest_id}/skus/{sku:path}", response_model=BacktestSkuDetail)
def backtest_sku(
    backtest_id: uuid.UUID, sku: str, access: ReadAccess, db: DbDep, settings: SettingsDep
) -> BacktestSkuDetail:
    return BacktestSkuDetail.model_validate(
        backtests.sku_detail(db, settings, access.org_id, backtest_id, sku)
    )
