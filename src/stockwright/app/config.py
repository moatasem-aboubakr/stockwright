"""Runtime configuration (ARCHITECTURE §8).

Every setting is read from the environment with the ``STOCKWRIGHT_`` prefix. Construction fails with a
``ValueError`` (wrapped by pydantic in a ``ValidationError``) when a production configuration is unsafe,
so the API and worker refuse to start instead of running with weak secrets or development backends.
"""

from __future__ import annotations

import base64
import binascii
import os
from enum import StrEnum
from functools import cached_property
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from argon2.profiles import RFC_9106_LOW_MEMORY
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FieldSerializationInfo,
    PrivateAttr,
    SecretStr,
    field_serializer,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

ENCRYPTION_KEY_BYTES = 32
# A uniformly random 32-byte key has ~26-32 distinct byte values; fewer than 16 means a pattern or a typo.
_MIN_DISTINCT_KEY_BYTES = 16
_FORBIDDEN_PRODUCTION_DB_USERS = frozenset({"stockwright_owner", "postgres"})
# Model families the in-app backtest may run (PREREGISTRATION §4); Chronos joins when weights are configured.
IN_APP_FAMILIES: tuple[str, ...] = (
    "naive",
    "seasonal_naive",
    "moving_average",
    "croston_sba",
    "tsb",
    "ets",
    "lightgbm",
)


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class RateLimitRule(BaseModel):
    """A token bucket: ``capacity`` tokens, refilled continuously at ``refill_per_second``."""

    model_config = ConfigDict(frozen=True)

    capacity: float = Field(gt=0)
    refill_per_second: float = Field(gt=0)


def decode_encryption_key(raw: str) -> bytes:
    """Decode a base64 (standard or URL-safe alphabet) 256-bit key."""
    text = raw.strip()
    padded = text + "=" * (-len(text) % 4)
    try:
        key = base64.b64decode(padded.replace("-", "+").replace("_", "/"), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("SECRET_ENCRYPTION_KEY must be base64-encoded") from exc
    if len(key) != ENCRYPTION_KEY_BYTES:
        raise ValueError(f"SECRET_ENCRYPTION_KEY must decode to {ENCRYPTION_KEY_BYTES} bytes, got {len(key)}")
    return key


def _normalise_database_url(raw: str) -> str:
    url = make_url(raw)
    if url.drivername in {"postgresql", "postgres", "postgresql+psycopg"}:
        return url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
    raise ValueError(f"unsupported database driver {url.drivername!r}; use postgresql+psycopg")


class Settings(BaseSettings):
    # hide_input_in_errors: a rejected value (a database URL with its password, a malformed key) must not be
    # echoed into start-up errors and logs (docs/security/ISSUES.md SEC-04).
    model_config = SettingsConfigDict(
        env_prefix="STOCKWRIGHT_", extra="ignore", frozen=True, hide_input_in_errors=True
    )

    environment: Environment = Environment.DEVELOPMENT
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = True

    # Database. ``database_url`` is the least-privileged runtime role (stockwright_api); the owner URL is used
    # only by ``stockwright migrate``.
    database_url: SecretStr = SecretStr("postgresql+psycopg://stockwright_api@localhost:5432/stockwright")
    migration_database_url: SecretStr | None = None
    database_pool_size: int = Field(default=10, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)
    database_pool_timeout_seconds: float = Field(default=5.0, gt=0)
    database_connect_timeout_seconds: int = Field(default=5, ge=1)
    database_statement_timeout_ms: int = Field(default=15_000, ge=100)
    database_lock_timeout_ms: int = Field(default=5_000, ge=100)
    migrations_dir: Path | None = None

    # Web.
    app_origin: str = "http://localhost:5173"
    cookie_secure: bool = False
    expose_openapi: bool = False
    trusted_proxy_count: int = Field(default=0, ge=0)
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024)
    max_upload_bytes: int = Field(default=25 * 1_048_576, ge=1024)
    metrics_token: SecretStr | None = None

    # Sessions and authentication.
    session_idle_hours: float = Field(default=12.0, gt=0)
    session_absolute_days: float = Field(default=7.0, gt=0)
    mfa_pending_minutes: float = Field(default=10.0, gt=0)
    secret_encryption_key: SecretStr | None = None
    password_hash_time_cost: int = Field(default=RFC_9106_LOW_MEMORY.time_cost, ge=1)
    password_hash_memory_kib: int = Field(default=RFC_9106_LOW_MEMORY.memory_cost, ge=8)
    password_hash_parallelism: int = Field(default=RFC_9106_LOW_MEMORY.parallelism, ge=1)
    lockout_threshold: int = Field(default=5, ge=1)
    lockout_base_seconds: float = Field(default=60.0, gt=0)
    lockout_max_seconds: float = Field(default=3600.0, gt=0)
    verify_email_token_hours: float = Field(default=24.0, gt=0)
    reset_password_token_minutes: float = Field(default=60.0, gt=0)
    invitation_token_days: float = Field(default=7.0, gt=0)

    # Rate limits (Postgres token buckets).
    rate_limit_login_ip: RateLimitRule = RateLimitRule(capacity=30, refill_per_second=30 / 600)
    rate_limit_login_account: RateLimitRule = RateLimitRule(capacity=10, refill_per_second=10 / 900)
    rate_limit_register_ip: RateLimitRule = RateLimitRule(capacity=10, refill_per_second=10 / 3600)
    rate_limit_email_send: RateLimitRule = RateLimitRule(capacity=3, refill_per_second=3 / 3600)
    rate_limit_mfa_session: RateLimitRule = RateLimitRule(capacity=10, refill_per_second=10 / 600)
    rate_limit_upload_org: RateLimitRule = RateLimitRule(capacity=30, refill_per_second=30 / 3600)
    # Order proposals are computed inside the request (ISSUES.md SEC-08): a per-organisation budget keeps one
    # tenant from occupying the API's thread pool with repeated large proposals.
    rate_limit_proposal_org: RateLimitRule = RateLimitRule(capacity=20, refill_per_second=20 / 3600)

    # Email.
    email_backend: Literal["smtp", "file"] = "file"
    email_outbox_dir: Path = Path("var/outbox")
    email_from: str = "Stockwright <no-reply@localhost>"
    smtp_host: str = "localhost"
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_security: Literal["starttls", "tls", "none"] = "starttls"
    smtp_timeout_seconds: float = Field(default=10.0, gt=0)

    # Billing (Stripe is optional; without keys billing endpoints answer 503 billing_unavailable).
    stripe_secret_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None
    stripe_price_team: str | None = None
    stripe_price_business: str | None = None
    stripe_api_base: str = "https://api.stripe.com"
    stripe_webhook_tolerance_seconds: int = Field(default=300, ge=1)
    stripe_timeout_seconds: float = Field(default=10.0, gt=0)

    # Storage.
    artifact_dir: Path = Path("var/artifacts")

    # Worker (ARCHITECTURE §6).
    worker_poll_interval_seconds: float = Field(default=1.0, gt=0)
    job_heartbeat_seconds: float = Field(default=15.0, gt=0)
    job_stale_seconds: float = Field(default=120.0, gt=0)
    job_backoff_base_seconds: float = Field(default=30.0, ge=0)
    worker_shutdown_grace_seconds: float = Field(default=30.0, ge=0)
    worker_start_method: Literal["spawn", "forkserver", "fork"] = "spawn"
    # Product modules imported at worker start-up, after the platform handlers; each registers its handlers
    # (stockwright.app.worker.registry).
    worker_handler_modules: tuple[str, ...] = ("stockwright.app.worker.product_handlers",)

    # Product: uploads (ARCHITECTURE §7). The compressed size is bounded by MAX_UPLOAD_BYTES.
    upload_max_rows: int = Field(default=1_000_000, ge=1)
    upload_max_columns: int = Field(default=64, ge=1, le=1024)
    upload_max_cell_length: int = Field(default=1_000, ge=1)
    upload_max_decompressed_bytes: int = Field(default=200 * 1_048_576, ge=1024)
    upload_quarantine_rows_stored: int = Field(default=1_000, ge=0, le=1_000)

    # Product: in-app backtest protocol (a bounded version of PREREGISTRATION §3).
    backtest_families: tuple[str, ...] = IN_APP_FAMILIES
    # Scored = the held-out evaluation window (metrics and gate evidence); selection = the earlier window the
    # family is chosen on (services/backtests.py). The gate practically promotes only from 3 * GATE_BLOCK
    # scored origins on.
    backtest_scored_origins: int = Field(default=12, ge=6, le=52)
    backtest_selection_origins: int = Field(default=6, ge=1, le=52)
    backtest_warmup_origins: int = Field(default=4, ge=1, le=26)
    backtest_min_history_weeks: int = Field(default=13, ge=2, le=156)
    backtest_min_nonzero_weeks: int = Field(default=3, ge=1, le=156)
    backtest_bootstrap_resamples: int = Field(default=2_000, ge=100, le=100_000)
    decision_sample_paths: int = Field(default=500, ge=100, le=5_000)
    decision_sku_chunk: int = Field(default=250, ge=1, le=10_000)
    # Chronos-2 weights directory (or a Hub repo id in the local cache); unset = family reported unavailable.
    chronos_model_path: str | None = None

    # Product: promotion gate (ADR-0006) and coverage monitoring.
    gate_alpha: float = Field(default=0.05, gt=0, lt=1)
    gate_block: int = Field(default=3, ge=1, le=12)
    gate_bootstrap_resamples: int = Field(default=5_000, ge=99, le=100_000)
    monitor_window_weeks: int = Field(default=4, ge=1, le=26)
    monitor_breach_alpha: float = Field(default=0.01, gt=0, lt=0.5)
    monitor_min_observations: int = Field(default=30, ge=1)

    # Demo tenants replay bundled history one week per weekly cycle; None = enabled outside production.
    demo_enabled: bool | None = None

    # Retention (docs/privacy/PRIVACY_REVIEW.md §5), applied by worker maintenance (services/retention.py).
    retention_interval_seconds: float = Field(default=3600.0, ge=60)
    # Rows per statement and statements per rule per run: short transactions, never a long lock.
    retention_batch_size: int = Field(default=1_000, ge=1, le=50_000)
    retention_max_batches: int = Field(default=20, ge=1, le=10_000)
    retention_email_payload_days: int = Field(default=30, ge=1)
    retention_job_days: int = Field(default=90, ge=1)
    retention_export_days: int = Field(default=7, ge=1)
    retention_token_days: int = Field(default=7, ge=0)
    retention_session_days: int = Field(default=30, ge=0)
    retention_rate_limit_hours: float = Field(default=24.0, gt=0)
    retention_raw_upload_days: int = Field(default=180, ge=1)
    retention_billing_event_days: int = Field(default=90, ge=1)
    # The database function that applies it refuses cutoffs younger than 30 days (migration 0003_retention).
    retention_audit_ip_days: int = Field(default=365, ge=30)

    _ephemeral_key: bytes | None = PrivateAttr(default=None)

    @field_validator("backtest_families")
    @classmethod
    def _validate_families(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = sorted(set(value) - set(IN_APP_FAMILIES))
        if not value or unknown or len(set(value)) != len(value):
            raise ValueError(
                f"BACKTEST_FAMILIES must be distinct members of {list(IN_APP_FAMILIES)}; unknown: {unknown}"
            )
        return value

    @field_validator("database_url", "migration_database_url", mode="before")
    @classmethod
    def _normalise_db(cls, value: object) -> object:
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if isinstance(raw, str):
            return SecretStr(_normalise_database_url(raw))
        return value

    @field_validator("app_origin")
    @classmethod
    def _validate_origin(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("APP_ORIGIN must be an absolute http(s) URL")
        if parts.path not in {"", "/"} or parts.query or parts.fragment or parts.username:
            raise ValueError("APP_ORIGIN must be a bare origin (scheme://host[:port])")
        return f"{parts.scheme}://{parts.netloc}".lower()

    @field_validator("secret_encryption_key")
    @classmethod
    def _validate_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            decode_encryption_key(value.get_secret_value())
        return value

    @field_serializer(
        "database_url",
        "migration_database_url",
        "metrics_token",
        "secret_encryption_key",
        "smtp_password",
        "stripe_secret_key",
        "stripe_webhook_secret",
        when_used="json",
    )
    def _serialise_secret(self, value: SecretStr | None, info: FieldSerializationInfo) -> str | None:
        """Secrets stay masked in JSON unless the caller passes ``context={"reveal_secrets": True}``
        (used only to hand settings to worker child processes)."""
        if value is None:
            return None
        context = info.context
        if isinstance(context, dict) and context.get("reveal_secrets") is True:
            return value.get_secret_value()
        return str(value)

    @model_validator(mode="after")
    def _rate_limit_buckets_outlive_their_refill(self) -> Self:
        """Pruning a bucket before it has refilled would hand the next caller a full bucket early."""
        rules = [
            value
            for name in type(self).model_fields
            if isinstance(value := getattr(self, name), RateLimitRule)
        ]
        slowest = max((rule.capacity / rule.refill_per_second for rule in rules), default=0.0)
        if self.retention_rate_limit_hours * 3600 < slowest:
            raise ValueError(
                f"RETENTION_RATE_LIMIT_HOURS must cover the slowest bucket refill ({slowest:g} s)"
            )
        return self

    @model_validator(mode="after")
    def _refuse_unsafe_production(self) -> Self:
        if self.environment is not Environment.PRODUCTION:
            return self
        problems: list[str] = []
        if self.secret_encryption_key is None:
            problems.append("SECRET_ENCRYPTION_KEY is required")
        else:
            key = decode_encryption_key(self.secret_encryption_key.get_secret_value())
            if len(set(key)) < _MIN_DISTINCT_KEY_BYTES:
                problems.append("SECRET_ENCRYPTION_KEY is weak (not random)")
        if self.email_backend == "file":
            problems.append("the file email outbox is for development only")
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE must be true")
        if not self.app_origin.startswith("https://"):
            problems.append("APP_ORIGIN must use https")
        if self.database_user in _FORBIDDEN_PRODUCTION_DB_USERS:
            problems.append(
                "DATABASE_URL must use the least-privileged runtime role, not the owner/superuser"
            )
        if self.debug:
            problems.append("DEBUG must be false")
        if (
            self.password_hash_time_cost < RFC_9106_LOW_MEMORY.time_cost
            or self.password_hash_memory_kib < RFC_9106_LOW_MEMORY.memory_cost
        ):
            problems.append("password hashing parameters are below the RFC 9106 low-memory profile")
        if problems:
            raise ValueError("unsafe production configuration: " + "; ".join(problems))
        return self

    def model_post_init(self, context: object, /) -> None:
        if self.secret_encryption_key is None and self.environment is not Environment.PRODUCTION:
            self._ephemeral_key = os.urandom(ENCRYPTION_KEY_BYTES)

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @property
    def encryption_key_is_ephemeral(self) -> bool:
        return self._ephemeral_key is not None

    @cached_property
    def encryption_key(self) -> bytes:
        """The AES-256 key; development and test fall back to a per-process random key."""
        if self.secret_encryption_key is not None:
            return decode_encryption_key(self.secret_encryption_key.get_secret_value())
        if self._ephemeral_key is None:  # unreachable: production validation requires the key
            raise RuntimeError("SECRET_ENCRYPTION_KEY is not configured")
        return self._ephemeral_key

    @property
    def database_user(self) -> str | None:
        return make_url(self.database_url.get_secret_value()).username

    @property
    def sqlalchemy_url(self) -> URL:
        return make_url(self.database_url.get_secret_value())

    @property
    def session_cookie_name(self) -> str:
        # The __Host- prefix requires Secure, Path=/ and no Domain; browsers drop it over plain http.
        return "__Host-sw_session" if self.cookie_secure else "sw_session"

    @property
    def demo_allowed(self) -> bool:
        return self.demo_enabled if self.demo_enabled is not None else not self.is_production

    @property
    def stripe_configured(self) -> bool:
        return self.stripe_secret_key is not None and self.stripe_webhook_secret is not None

    def stripe_price_for(self, plan: str) -> str | None:
        return {"team": self.stripe_price_team, "business": self.stripe_price_business}.get(plan)
