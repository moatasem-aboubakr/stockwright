"""Platform (global) tables, ARCHITECTURE §4.1. These carry no RLS; services scope every query explicitly."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, INET
from sqlalchemy.orm import Mapped, mapped_column

from stockwright.app.models.base import Base, JsonDict, enum_check, now_default, user_ref, uuid_pk
from stockwright.app.models.enums import (
    ApiKeyScope,
    JobStatus,
    Plan,
    Role,
    SubscriptionStatus,
    TokenPurpose,
    UsageMetric,
)

SHA256_LEN = 32


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("char_length(display_name) BETWEEN 1 AND 100", name="display_name_length"),
        CheckConstraint("failed_logins >= 0", name="failed_logins_non_negative"),
        CheckConstraint(
            "mfa_enabled_at IS NULL OR mfa_secret_enc IS NOT NULL", name="mfa_enabled_has_secret"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(CITEXT, unique=True)
    password_hash: Mapped[str]
    display_name: Mapped[str]
    email_verified_at: Mapped[datetime | None]
    mfa_secret_enc: Mapped[bytes | None]
    mfa_enabled_at: Mapped[datetime | None]
    # Last accepted TOTP time step (RFC 6238 counter); codes at or before it are replays.
    mfa_last_step: Mapped[int | None] = mapped_column(BigInteger)
    failed_logins: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    locked_until: Mapped[datetime | None]
    is_platform_admin: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_at: Mapped[datetime] = now_default()
    deleted_at: Mapped[datetime | None]


class UserSession(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint(f"octet_length(token_hash) = {SHA256_LEN}", name="token_hash_length"),
        CheckConstraint(f"octet_length(csrf_hash) = {SHA256_LEN}", name="csrf_hash_length"),
        CheckConstraint("idle_expires_at <= expires_at", name="idle_within_absolute"),
        Index("ix_sessions_user_id_active", "user_id", postgresql_where=text("revoked_at IS NULL")),
        Index("ix_sessions_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    csrf_hash: Mapped[bytes]
    mfa_satisfied: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_at: Mapped[datetime] = now_default()
    last_seen_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    idle_expires_at: Mapped[datetime]
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(512))
    revoked_at: Mapped[datetime | None]


class OneTimeToken(Base):
    __tablename__ = "one_time_tokens"
    __table_args__ = (
        enum_check("purpose", TokenPurpose),
        enum_check("role", Role),
        CheckConstraint(f"octet_length(token_hash) = {SHA256_LEN}", name="token_hash_length"),
        CheckConstraint(
            "purpose <> 'invite' OR (org_id IS NOT NULL AND role IS NOT NULL AND email IS NOT NULL)",
            name="invite_fields",
        ),
        CheckConstraint("purpose = 'invite' OR user_id IS NOT NULL", name="user_token_has_user"),
        Index(
            "uq_one_time_tokens_pending_invite",
            "org_id",
            "email",
            unique=True,
            postgresql_where=text("purpose = 'invite' AND used_at IS NULL"),
        ),
        Index("ix_one_time_tokens_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    purpose: Mapped[str]
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    role: Mapped[str | None]
    email: Mapped[str | None] = mapped_column(CITEXT)
    created_by: Mapped[uuid.UUID | None] = user_ref()
    created_at: Mapped[datetime] = now_default()


class MfaRecoveryCode(Base):
    __tablename__ = "mfa_recovery_codes"
    __table_args__ = (
        UniqueConstraint("user_id", "code_hash"),
        CheckConstraint(f"octet_length(code_hash) = {SHA256_LEN}", name="code_hash_length"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    code_hash: Mapped[bytes]
    used_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = now_default()


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (
        enum_check("plan", Plan),
        CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="name_length"),
        CheckConstraint("slug ~ '^[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?$'", name="slug_format"),
        # Migration 0002_demo_dataset; declared here so the ORM metadata matches the migrated schema.
        CheckConstraint(
            "demo_dataset IS NULL OR demo_dataset ~ '^[a-z0-9_]{1,64}$'", name="demo_dataset_format"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str]
    slug: Mapped[str] = mapped_column(unique=True)
    plan: Mapped[str] = mapped_column(default=Plan.FREE.value, server_default=Plan.FREE.value)
    created_at: Mapped[datetime] = now_default()
    deleted_at: Mapped[datetime | None]
    # Set only by ``stockwright seed-demo`` (services/demo.py); NULL for every real organisation.
    demo_dataset: Mapped[str | None]


class Membership(Base):
    """At least one owner per organisation is enforced by the membership service under an org row lock."""

    __tablename__ = "memberships"
    __table_args__ = (
        PrimaryKeyConstraint("org_id", "user_id"),
        enum_check("role", Role),
        Index("ix_memberships_user_id", "user_id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str]
    created_at: Mapped[datetime] = now_default()


class ApiKey(Base):
    __tablename__ = "api_keys"
    __table_args__ = (
        CheckConstraint("prefix ~ '^[a-z0-9]{8}$'", name="prefix_format"),
        CheckConstraint(f"octet_length(key_hash) = {SHA256_LEN}", name="key_hash_length"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="name_length"),
        CheckConstraint(
            "cardinality(scopes) >= 1 AND scopes <@ ARRAY["
            + ", ".join(f"'{s.value}'" for s in ApiKeyScope)
            + "]::text[]",
            name="scopes_valid",
        ),
        Index("ix_api_keys_org_id", "org_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    name: Mapped[str]
    prefix: Mapped[str] = mapped_column(unique=True)
    key_hash: Mapped[bytes]
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    created_by: Mapped[uuid.UUID | None] = user_ref()
    created_at: Mapped[datetime] = now_default()
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (enum_check("plan", Plan), enum_check("status", SubscriptionStatus))

    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    plan: Mapped[str] = mapped_column(default=Plan.FREE.value, server_default=Plan.FREE.value)
    status: Mapped[str] = mapped_column(
        default=SubscriptionStatus.ACTIVE.value, server_default=SubscriptionStatus.ACTIVE.value
    )
    provider_customer_id: Mapped[str | None] = mapped_column(unique=True)
    provider_subscription_id: Mapped[str | None] = mapped_column(unique=True)
    current_period_end: Mapped[datetime | None]
    cancel_at_period_end: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    # Creation time of the newest provider event applied; older events arriving late are ignored.
    last_event_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = now_default()


class BillingEvent(Base):
    __tablename__ = "billing_events"

    provider_event_id: Mapped[str] = mapped_column(primary_key=True)
    type: Mapped[str]
    payload: Mapped[JsonDict]
    received_at: Mapped[datetime] = now_default()
    processed_at: Mapped[datetime | None]
    error: Mapped[str | None]


class Usage(Base):
    __tablename__ = "usage"
    __table_args__ = (
        PrimaryKeyConstraint("org_id", "period", "metric"),
        enum_check("metric", UsageMetric),
        CheckConstraint("value >= 0", name="value_non_negative"),
        CheckConstraint("extract(day FROM period) = 1", name="period_is_month_start"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    period: Mapped[date]
    metric: Mapped[str]
    value: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class Job(Base):
    """Durable job queue row (ARCHITECTURE §6).

    ``org_id`` is NULL for jobs that belong to no tenant (account e-mails, and ``delete_org``, whose target
    organisation is in the payload so the job row survives the cascade it triggers).
    """

    __tablename__ = "jobs"
    __table_args__ = (
        enum_check("status", JobStatus),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
        UniqueConstraint("org_id", "idempotency_key"),
        Index("ix_jobs_queued_run_after", "run_after", postgresql_where=text("status = 'queued'")),
        Index("ix_jobs_running_heartbeat", "heartbeat_at", postgresql_where=text("status = 'running'")),
        Index(
            "uq_jobs_one_running_heavy_per_org",
            "org_id",
            unique=True,
            postgresql_where=text("status = 'running' AND heavy"),
        ),
        Index("ix_jobs_org_id_created_at", "org_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    kind: Mapped[str]
    status: Mapped[str] = mapped_column(default=JobStatus.QUEUED.value, server_default=JobStatus.QUEUED.value)
    heavy: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    payload: Mapped[JsonDict] = mapped_column(default=dict, server_default=text("'{}'::jsonb"))
    result: Mapped[JsonDict | None]
    error: Mapped[str | None]
    attempts: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(default=3, server_default=text("3"))
    run_after: Mapped[datetime] = mapped_column(server_default=text("now()"))
    locked_by: Mapped[str | None]
    heartbeat_at: Mapped[datetime | None]
    idempotency_key: Mapped[str | None]
    created_by: Mapped[uuid.UUID | None] = user_ref()
    created_at: Mapped[datetime] = now_default()
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = now_default()


class RateLimitBucket(Base):
    __tablename__ = "rate_limits"

    key: Mapped[str] = mapped_column(primary_key=True)
    tokens: Mapped[float]
    updated_at: Mapped[datetime] = now_default()


class AuditLog(Base):
    """Append-only: the application role holds INSERT and SELECT only.

    Actor and organisation ids are deliberately not foreign keys so entries outlive the rows they describe.
    """

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_org_id_id", "org_id", "id"),
        Index("ix_audit_log_actor_user_id", "actor_user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    org_id: Mapped[uuid.UUID | None]
    actor_user_id: Mapped[uuid.UUID | None]
    actor_api_key_id: Mapped[uuid.UUID | None]
    action: Mapped[str]
    target_type: Mapped[str | None]
    target_id: Mapped[str | None]
    ip: Mapped[str | None] = mapped_column(INET)
    details: Mapped[JsonDict] = mapped_column(default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = now_default()
