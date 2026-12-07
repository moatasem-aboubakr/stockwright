"""Closed vocabularies stored as text columns guarded by CHECK constraints."""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    ANALYST = "analyst"
    VIEWER = "viewer"

    @property
    def rank(self) -> int:
        return _ROLE_RANK[self]

    def at_least(self, minimum: Role) -> bool:
        return self.rank >= minimum.rank


_ROLE_RANK = {Role.VIEWER: 0, Role.ANALYST: 1, Role.ADMIN: 2, Role.OWNER: 3}


class Plan(StrEnum):
    FREE = "free"
    TEAM = "team"
    BUSINESS = "business"


class SubscriptionStatus(StrEnum):
    ACTIVE = "active"
    TRIALING = "trialing"
    PAST_DUE = "past_due"
    CANCELED = "canceled"


class TokenPurpose(StrEnum):
    VERIFY_EMAIL = "verify_email"
    RESET_PASSWORD = "reset_password"  # noqa: S105 - a token purpose label, not a secret
    INVITE = "invite"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class UsageMetric(StrEnum):
    BACKTEST_RUNS = "backtest_runs"
    FORECAST_RUNS = "forecast_runs"
    ROWS_INGESTED = "rows_ingested"


class ApiKeyScope(StrEnum):
    READ = "read"
    INGEST_WRITE = "ingest:write"


class UploadKind(StrEnum):
    ORDERS = "orders"
    PRODUCTS = "products"
    INVENTORY = "inventory"


class UploadStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class QuarantineReason(StrEnum):
    """Row-level reason codes of the ingest contract (ARCHITECTURE §3.3)."""

    MISSING_VALUE = "missing_value"
    BAD_DATE = "bad_date"
    BAD_NUMBER = "bad_number"
    NON_POSITIVE_PRICE = "non_positive_price"
    NON_PRODUCT_CODE = "non_product_code"
    DUPLICATE_LINE = "duplicate_line"
    FUTURE_DATE = "future_date"
    QUANTITY_OUTLIER = "quantity_outlier"
    CANCELLATION = "cancellation"
    UNIT_SCALE_JUMP = "unit_scale_jump"
    DATE_SHIFT_SUSPECTED = "date_shift_suspected"


class ModelStage(StrEnum):
    CANDIDATE = "candidate"
    SHADOW = "shadow"
    CHAMPION = "champion"
    ARCHIVED = "archived"
    REJECTED = "rejected"


class BacktestStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ProposalStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPORTED = "exported"


class GateOutcome(StrEnum):
    PROMOTE = "promote"
    KEEP = "keep"
    INSUFFICIENT_DATA = "insufficient_data"
