"""Forecast endpoints (ARCHITECTURE §5 Forecasts): run a forecast job with the champion, read the latest run
and a SKU's fan chart with its history."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel

from stockwright.app.api.deps import AnalystAccess, DbDep, NowDep
from stockwright.app.api.jobs import JobView
from stockwright.app.api.product_deps import Limit, Offset, ReadAccess
from stockwright.app.services import forecasting

router = APIRouter(tags=["forecasts"])


class ForecastRunView(BaseModel):
    id: uuid.UUID
    origin: date
    model_version_id: uuid.UUID
    family: str
    created_at: datetime
    job_id: uuid.UUID | None
    skus: int


class Band(BaseModel):
    p10: float | None
    p50: float | None
    p90: float | None


class ForecastSummaryItem(BaseModel):
    sku: str
    next_week: Band
    # Expected (mean) demand over the whole horizon: the sum of each week's mean, estimated from its quantiles
    # (services.forecasting.mean_weights). A sum of weekly medians would read 0 for most slow movers.
    horizon_expected_total: float | None
    recent_weekly_mean: float | None


class LatestForecast(BaseModel):
    run: ForecastRunView
    items: list[ForecastSummaryItem]
    total: int
    offset: int
    limit: int


class FanPoint(BaseModel):
    h: int
    week: date
    quantiles: dict[str, float]


class WeekPoint(BaseModel):
    week: date
    quantity: float
    closed: bool


class FanChart(BaseModel):
    run_id: uuid.UUID
    sku: str
    origin: date
    model_version_id: uuid.UUID
    family: str
    levels: list[float]
    forecast: list[FanPoint]
    history: list[WeekPoint]
    actuals: list[WeekPoint]


@router.post("/orgs/{org_id}/forecasts", response_model=JobView, status_code=status.HTTP_202_ACCEPTED)
def request_forecast(access: AnalystAccess, db: DbDep, now: NowDep) -> JobView:
    job = forecasting.request_forecast(db, access, now=now)
    db.flush()
    db.refresh(job)
    return JobView.of(job)


@router.get("/orgs/{org_id}/forecasts/latest", response_model=LatestForecast)
def latest(
    access: ReadAccess,
    db: DbDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    offset: Offset = 0,
    limit: Limit = 50,
) -> LatestForecast:
    run, model, items, total = forecasting.latest_summary(
        db, access.org_id, query=q, offset=offset, limit=limit
    )
    return LatestForecast(
        run=ForecastRunView(
            id=run.id,
            origin=run.origin,
            model_version_id=model.id,
            family=model.family,
            created_at=run.created_at,
            job_id=run.job_id,
            skus=forecasting.run_sku_count(db, access.org_id, run.id),
        ),
        items=[ForecastSummaryItem.model_validate(i) for i in items],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/orgs/{org_id}/forecasts/{run_id}/skus/{sku:path}", response_model=FanChart)
def sku_fan(run_id: uuid.UUID, sku: str, access: ReadAccess, db: DbDep) -> FanChart:
    return FanChart.model_validate(forecasting.sku_fan(db, access.org_id, run_id, sku))
