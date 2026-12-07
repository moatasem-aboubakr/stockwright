"""Liveness, readiness (database reachable and migrated to the expected head) and Prometheus metrics."""

from __future__ import annotations

import hmac
import logging
from typing import Annotated

from fastapi import APIRouter, Header, Request, Response
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from stockwright.app.api.deps import PlatformDep
from stockwright.app.db import MIGRATION_HEAD
from stockwright.app.errors import NotFoundError, ServiceUnavailableError
from stockwright.app.metrics import HttpMetrics

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


class Health(BaseModel):
    status: str


class Readiness(BaseModel):
    status: str
    migration: str


@router.get("/healthz", response_model=Health)
def healthz() -> Health:
    return Health(status="ok")


@router.get("/readyz", response_model=Readiness)
def readyz(platform: PlatformDep) -> Readiness:
    try:
        revision = platform.database.current_migration()
    except SQLAlchemyError as exc:
        logger.warning("readiness check: database unavailable", extra={"error": type(exc).__name__})
        raise ServiceUnavailableError("database_unavailable", "The database is unreachable.") from exc
    if revision != MIGRATION_HEAD:
        raise ServiceUnavailableError(
            "migrations_pending",
            "The database schema is not at the expected revision.",
            details={"expected": MIGRATION_HEAD, "current": revision},
        )
    return Readiness(status="ready", migration=revision)


@router.get("/metrics", include_in_schema=False)
def metrics(
    request: Request, platform: PlatformDep, authorization: Annotated[str | None, Header()] = None
) -> Response:
    token = platform.settings.metrics_token
    # Without a configured token the endpoint does not exist; with one, only "Bearer <token>" is accepted.
    if token is None:
        raise NotFoundError("not_found", "Not found.")
    expected = f"Bearer {token.get_secret_value()}"
    if authorization is None or not hmac.compare_digest(authorization.encode(), expected.encode()):
        raise NotFoundError("not_found", "Not found.")
    registry: HttpMetrics = request.app.state.metrics
    return Response(registry.render(), media_type="text/plain; version=0.0.4; charset=utf-8")
