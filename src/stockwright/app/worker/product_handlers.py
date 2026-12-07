"""Product job handlers (ARCHITECTURE §6): ``ingest_upload``, ``rebuild_demand``, ``backtest``,
``forecast`` and ``weekly_cycle``. Loaded by default through ``STOCKWRIGHT_WORKER_HANDLER_MODULES``.

Deterministic failures (bad payload, data that cannot be modelled, a corrupt champion artifact) raise
``PermanentJobError`` so the job fails at once with a readable error; anything else (database hiccups) is
retried by the queue with backoff. Handlers never hold a transaction open across model fitting.
"""

from __future__ import annotations

import uuid
from typing import Any

from stockwright.app.db import utcnow
from stockwright.app.services import backtests, cycles, forecasting, uploads
from stockwright.app.worker.registry import JobContext, PermanentJobError, register


def _org(ctx: JobContext) -> uuid.UUID:
    if ctx.org_id is None:
        raise PermanentJobError(f"{ctx.kind} requires an organisation")
    return ctx.org_id


def _uuid_field(ctx: JobContext, name: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(ctx.payload[name]))
    except (KeyError, ValueError) as exc:
        raise PermanentJobError(f"{ctx.kind} payload needs a valid {name}") from exc


def ingest_upload(ctx: JobContext) -> dict[str, Any]:
    org_id = _org(ctx)
    upload_id = _uuid_field(ctx, "upload_id")
    try:
        return uploads.ingest_upload(ctx.database, ctx.settings, org_id, upload_id, now=utcnow())
    except LookupError as exc:
        raise PermanentJobError(str(exc)) from exc


def rebuild_demand(ctx: JobContext) -> dict[str, Any]:
    return uploads.rebuild_demand(ctx.database, _org(ctx), now=utcnow())


def backtest(ctx: JobContext) -> dict[str, Any]:
    org_id = _org(ctx)
    backtest_id = _uuid_field(ctx, "backtest_id")
    try:
        return backtests.run_backtest_job(ctx.database, ctx.settings, org_id, backtest_id)
    except backtests.BacktestFailedError as exc:
        raise PermanentJobError(str(exc)) from exc


def forecast(ctx: JobContext) -> dict[str, Any]:
    try:
        return forecasting.run_forecast(ctx.database, ctx.settings, _org(ctx), job_id=ctx.job_id)
    except forecasting.ForecastFailedError as exc:
        raise PermanentJobError(str(exc)) from exc


def weekly_cycle(ctx: JobContext) -> dict[str, Any]:
    return cycles.run_cycle(ctx.database, ctx.settings, _org(ctx), job_id=ctx.job_id, now=utcnow())


register("ingest_upload", ingest_upload)
register("rebuild_demand", rebuild_demand)
register("backtest", backtest)
register("forecast", forecast)
register("weekly_cycle", weekly_cycle)
