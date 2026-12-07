"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException

import stockwright
from stockwright.app.api.middleware import (
    BodySizeLimitMiddleware,
    OriginCheckMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from stockwright.app.api.router import build_api_router
from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.errors import AppError
from stockwright.app.logging import configure_logging
from stockwright.app.metrics import HttpMetrics

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
# Endpoints that accept large bodies (uploads and API-key ingest, ARCHITECTURE §5 and §7).
LARGE_BODY_PATHS = (rf"{API_PREFIX}/orgs/[^/]+/uploads", rf"{API_PREFIX}/ingest/.+")
ORIGIN_EXEMPT_PATHS = (f"{API_PREFIX}/billing/webhook",)


def _error_response(
    status: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {"code": code, "message": message}
    if details:
        body["details"] = details
    return JSONResponse({"error": body}, status_code=status, headers=headers)


# Codes for framework-raised HTTP errors where the RFC 9110 phrase is not the established name.
_STATUS_CODES = {413: "payload_too_large", 422: "validation_error"}


def _status_code_name(status: int) -> str:
    if status in _STATUS_CODES:
        return _STATUS_CODES[status]
    try:
        return HTTPStatus(status).phrase.lower().replace(" ", "_").replace("-", "_")
    except ValueError:
        return "http_error"


def install_error_handlers(app: FastAPI) -> None:
    """Every error leaves as the envelope of ARCHITECTURE §5."""

    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(exc.envelope(), status_code=exc.status_code, headers=exc.headers or None)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Inputs are deliberately not echoed back: they may contain passwords or tokens.
        errors = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": err.get("msg", ""),
                "type": err.get("type", ""),
            }
            for err in exc.errors()
        ]
        return _error_response(422, "validation_error", "The request is invalid.", {"errors": errors})

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else HTTPStatus(exc.status_code).phrase
        headers = dict(exc.headers) if exc.headers else None
        return _error_response(exc.status_code, _status_code_name(exc.status_code), message, headers=headers)

    @app.exception_handler(DataError)
    async def unstorable_value(request: Request, exc: DataError) -> JSONResponse:
        # A value the database cannot represent, such as a NUL character in text: the client's input, not a
        # server fault (docs/security/ISSUES.md SEC-03).
        logger.warning("database rejected a request value", extra={"error": type(exc.orig).__name__})
        return _error_response(400, "invalid_input", "The request contains a value that cannot be stored.")

    @app.exception_handler(OperationalError)
    @app.exception_handler(PoolTimeoutError)
    async def database_unavailable(request: Request, exc: Exception) -> JSONResponse:
        logger.error("database unavailable", extra={"error": type(exc).__name__})
        return _error_response(503, "database_unavailable", "The service is temporarily unavailable.")


def create_app(
    settings: Settings | None = None,
    *,
    platform: Platform | None = None,
    extra_routers: Sequence[APIRouter] = (),
) -> FastAPI:
    """Build the API. Product routers are mounted under ``/api/v1`` via ``extra_routers``."""
    resolved = platform.settings if platform is not None else (settings or Settings())
    configure_logging(resolved.log_level, json_output=resolved.log_json)
    if resolved.encryption_key_is_ephemeral:
        logger.warning(
            "SECRET_ENCRYPTION_KEY is not set; using a per-process key (MFA secrets will not survive "
            "a restart)"
        )
    shared = platform or Platform.build(resolved)
    metrics = HttpMetrics()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        if platform is None:
            shared.database.dispose()

    expose_openapi = resolved.expose_openapi or not resolved.is_production
    app = FastAPI(
        title="Stockwright API",
        version=stockwright.__version__,
        openapi_url=f"{API_PREFIX}/openapi.json" if expose_openapi else None,
        docs_url=None,
        redoc_url=None,
        debug=resolved.debug,
        lifespan=lifespan,
    )
    app.state.platform = shared
    app.state.metrics = metrics
    app.include_router(build_api_router(tuple(extra_routers)))

    install_error_handlers(app)

    # Added innermost first; security headers wrap everything so even last-resort errors carry them.
    app.add_middleware(
        OriginCheckMiddleware, app_origin=resolved.app_origin, exempt_paths=ORIGIN_EXEMPT_PATHS
    )
    app.add_middleware(
        BodySizeLimitMiddleware,
        default_limit=resolved.max_request_body_bytes,
        large_limit=resolved.max_upload_bytes,
        large_paths=LARGE_BODY_PATHS,
    )
    app.add_middleware(RequestContextMiddleware, metrics=metrics)
    app.add_middleware(SecurityHeadersMiddleware, settings=resolved)
    return app
