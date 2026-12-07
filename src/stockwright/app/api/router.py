"""Assembles the ``/api/v1`` router from the platform routers plus any product routers passed to
``stockwright.app.main.create_app(extra_routers=...)``."""

from __future__ import annotations

from fastapi import APIRouter

from stockwright.app.api import api_keys, auth, billing, health, jobs, orgs

PLATFORM_ROUTERS: tuple[APIRouter, ...] = (
    health.router,
    auth.router,
    orgs.router,
    api_keys.router,
    billing.router,
    jobs.router,
)


def build_api_router(extra: tuple[APIRouter, ...] = ()) -> APIRouter:
    api = APIRouter(prefix="/api/v1")
    for router in (*PLATFORM_ROUTERS, *extra):
        api.include_router(router)
    return api
