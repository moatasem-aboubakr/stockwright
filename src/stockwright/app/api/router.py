"""Assembles the ``/api/v1`` router from the platform routers, the product routers and any extra routers
passed to ``stockwright.app.main.create_app(extra_routers=...)``."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from stockwright.app.api import (
    api_keys,
    auth,
    backtests,
    billing,
    data,
    forecasts,
    health,
    ingest,
    jobs,
    models,
    monitoring,
    orders,
    orgs,
)
from stockwright.app.errors import ErrorEnvelope

PLATFORM_ROUTERS: tuple[APIRouter, ...] = (
    health.router,
    auth.router,
    orgs.router,
    api_keys.router,
    billing.router,
    jobs.router,
)
PRODUCT_ROUTERS: tuple[APIRouter, ...] = (
    data.router,
    ingest.router,
    backtests.router,
    models.router,
    forecasts.router,
    orders.router,
    monitoring.router,
)

# Every 4xx and 5xx the API sends is the error envelope (main.install_error_handlers and the last-resort
# middleware). Documenting "4XX" also stops FastAPI from adding its default 422 schema ({"detail": [...]}),
# which the API never sends.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    "4XX": {"model": ErrorEnvelope, "description": "Client error (error envelope)"},
    "5XX": {"model": ErrorEnvelope, "description": "Server error (error envelope)"},
}


def build_api_router(extra: tuple[APIRouter, ...] = ()) -> APIRouter:
    api = APIRouter(prefix="/api/v1", responses=ERROR_RESPONSES)
    for router in (*PLATFORM_ROUTERS, *PRODUCT_ROUTERS, *extra):
        api.include_router(router)
    return api
