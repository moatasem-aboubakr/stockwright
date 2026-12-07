"""Assembles the ``/api/v1`` router from the platform routers, the product routers and any extra routers
passed to ``stockwright.app.main.create_app(extra_routers=...)``."""

from __future__ import annotations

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


def build_api_router(extra: tuple[APIRouter, ...] = ()) -> APIRouter:
    api = APIRouter(prefix="/api/v1")
    for router in (*PLATFORM_ROUTERS, *PRODUCT_ROUTERS, *extra):
        api.include_router(router)
    return api
