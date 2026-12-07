"""Domain errors rendered as the API error envelope ``{"error": {"code", "message", "details"?}}``."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema


class ErrorBody(BaseModel):
    """The inside of the error envelope (OpenAPI schema; ARCHITECTURE §5)."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(description="Stable snake_case machine-readable code, e.g. validation_error.")
    message: str = Field(description="Human-readable message; safe to show to the user.")
    # Omitted rather than null when there is nothing to add.
    details: dict[str, Any] | SkipJsonSchema[None] = Field(
        default=None,
        description=(
            "Optional structured context; for validation_error, "
            '{"errors": [{"loc": [...], "msg": "...", "type": "..."}]}.'
        ),
    )


class ErrorEnvelope(BaseModel):
    """The body of every API error response (4xx and 5xx)."""

    model_config = ConfigDict(extra="forbid")

    error: ErrorBody


class AppError(Exception):
    """An expected failure with a stable machine-readable ``code`` and an HTTP status."""

    status_code: int = 400

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
        details: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        self.details = dict(details) if details else None
        self.headers = dict(headers) if headers else {}

    def envelope(self) -> dict[str, Any]:
        body: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            body["details"] = self.details
        return {"error": body}


class BadRequestError(AppError):
    status_code = 400


class UnauthorizedError(AppError):
    status_code = 401


class ForbiddenError(AppError):
    status_code = 403


class NotFoundError(AppError):
    status_code = 404


class ConflictError(AppError):
    status_code = 409


class ServiceUnavailableError(AppError):
    status_code = 503


class RateLimitedError(AppError):
    status_code = 429

    def __init__(self, retry_after_seconds: float) -> None:
        seconds = max(1, math.ceil(retry_after_seconds))
        super().__init__(
            "rate_limited",
            "Too many requests; try again later.",
            details={"retry_after_seconds": seconds},
            headers={"Retry-After": str(seconds)},
        )


class PlanLimitExceededError(AppError):
    status_code = 403

    def __init__(self, entitlement: str, limit: int, current: int, requested: int) -> None:
        super().__init__(
            "plan_limit_exceeded",
            f"Your plan allows {limit} {entitlement.replace('_', ' ')}; upgrade to add more.",
            details={"entitlement": entitlement, "limit": limit, "current": current, "requested": requested},
        )


def not_found(what: str) -> NotFoundError:
    return NotFoundError(f"{what}_not_found", f"{what.replace('_', ' ').capitalize()} not found.")
