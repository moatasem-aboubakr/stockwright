"""Initial schema: platform and tenant tables, row-level security and grants (ARCHITECTURE §4).

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-07

Runs as stockwright_owner. Roles are created by deploy/postgres/init.sql before the first migration.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


APP_ROLE = "stockwright_app"

# Frozen copy of the tenant table list at this revision (stockwright.app.models.TENANT_TABLE_NAMES may grow).
TENANT_TABLES = (
    "uploads",
    "quarantine_rows",
    "order_lines",
    "products",
    "demand_weekly",
    "inventory_snapshots",
    "supply_settings",
    "model_versions",
    "backtests",
    "forecast_runs",
    "forecast_values",
    "order_proposals",
    "order_lines_proposed",
    "gate_decisions",
    "monitor_points",
)


def upgrade() -> None:
    # citext is a trusted extension: the database owner may create it without superuser rights.
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    _create_platform_tables()
    _create_tenant_tables()
    _enable_row_level_security()
    _grant_application_privileges()


def _create_platform_tables() -> None:
    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("actor_api_key_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target_type", sa.Text(), nullable=True),
        sa.Column("target_id", sa.Text(), nullable=True),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_log")),
    )
    op.create_index("ix_audit_log_actor_user_id", "audit_log", ["actor_user_id"], unique=False)
    op.create_index("ix_audit_log_org_id_id", "audit_log", ["org_id", "id"], unique=False)
    op.create_table(
        "billing_events",
        sa.Column("provider_event_id", sa.Text(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("provider_event_id", name=op.f("pk_billing_events")),
    )
    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("plan", sa.Text(), server_default="free", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("plan IN ('free', 'team', 'business')", name=op.f("ck_organizations_plan_valid")),
        sa.CheckConstraint(
            "slug ~ '^[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?$'", name=op.f("ck_organizations_slug_format")
        ),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 100", name=op.f("ck_organizations_name_length")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_organizations")),
        sa.UniqueConstraint("slug", name=op.f("uq_organizations_slug")),
    )
    op.create_table(
        "rate_limits",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("tokens", sa.Double(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_rate_limits")),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("email", postgresql.CITEXT(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mfa_secret_enc", sa.LargeBinary(), nullable=True),
        sa.Column("mfa_enabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mfa_last_step", sa.BigInteger(), nullable=True),
        sa.Column("failed_logins", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_platform_admin", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "char_length(display_name) BETWEEN 1 AND 100", name=op.f("ck_users_display_name_length")
        ),
        sa.CheckConstraint("failed_logins >= 0", name=op.f("ck_users_failed_logins_non_negative")),
        sa.CheckConstraint(
            "mfa_enabled_at IS NULL OR mfa_secret_enc IS NOT NULL",
            name=op.f("ck_users_mfa_enabled_has_secret"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.create_table(
        "api_keys",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("prefix", sa.Text(), nullable=False),
        sa.Column("key_hash", sa.LargeBinary(), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "cardinality(scopes) >= 1 AND scopes <@ ARRAY['read', 'ingest:write']::text[]",
            name=op.f("ck_api_keys_scopes_valid"),
        ),
        sa.CheckConstraint("prefix ~ '^[a-z0-9]{8}$'", name=op.f("ck_api_keys_prefix_format")),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 100", name=op.f("ck_api_keys_name_length")),
        sa.CheckConstraint("octet_length(key_hash) = 32", name=op.f("ck_api_keys_key_hash_length")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_api_keys_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_api_keys_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_keys")),
        sa.UniqueConstraint("prefix", name=op.f("uq_api_keys_prefix")),
    )
    op.create_index("ix_api_keys_org_id", "api_keys", ["org_id"], unique=False)
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("heavy", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("run_after", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("locked_by", sa.Text(), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name=op.f("ck_jobs_status_valid"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_jobs_attempts_non_negative")),
        sa.CheckConstraint("max_attempts >= 1", name=op.f("ck_jobs_max_attempts_positive")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_jobs_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_jobs_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
        sa.UniqueConstraint("org_id", "idempotency_key", name=op.f("uq_jobs_org_id_idempotency_key")),
    )
    op.create_index("ix_jobs_org_id_created_at", "jobs", ["org_id", "created_at"], unique=False)
    op.create_index(
        "ix_jobs_queued_run_after",
        "jobs",
        ["run_after"],
        unique=False,
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index(
        "ix_jobs_running_heartbeat",
        "jobs",
        ["heartbeat_at"],
        unique=False,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "uq_jobs_one_running_heavy_per_org",
        "jobs",
        ["org_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running' AND heavy"),
    )
    op.create_table(
        "memberships",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'analyst', 'viewer')", name=op.f("ck_memberships_role_valid")
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_memberships_org_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_memberships_user_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("org_id", "user_id", name=op.f("pk_memberships")),
    )
    op.create_index("ix_memberships_user_id", "memberships", ["user_id"], unique=False)
    op.create_table(
        "mfa_recovery_codes",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("code_hash", sa.LargeBinary(), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "octet_length(code_hash) = 32", name=op.f("ck_mfa_recovery_codes_code_hash_length")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_mfa_recovery_codes_user_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mfa_recovery_codes")),
        sa.UniqueConstraint("user_id", "code_hash", name=op.f("uq_mfa_recovery_codes_user_id_code_hash")),
    )
    op.create_table(
        "one_time_tokens",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("org_id", sa.Uuid(), nullable=True),
        sa.Column("role", sa.Text(), nullable=True),
        sa.Column("email", postgresql.CITEXT(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "purpose <> 'invite' OR (org_id IS NOT NULL AND role IS NOT NULL AND email IS NOT NULL)",
            name=op.f("ck_one_time_tokens_invite_fields"),
        ),
        sa.CheckConstraint(
            "purpose = 'invite' OR user_id IS NOT NULL", name=op.f("ck_one_time_tokens_user_token_has_user")
        ),
        sa.CheckConstraint(
            "purpose IN ('verify_email', 'reset_password', 'invite')",
            name=op.f("ck_one_time_tokens_purpose_valid"),
        ),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'analyst', 'viewer')", name=op.f("ck_one_time_tokens_role_valid")
        ),
        sa.CheckConstraint(
            "octet_length(token_hash) = 32", name=op.f("ck_one_time_tokens_token_hash_length")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_one_time_tokens_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_one_time_tokens_org_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_one_time_tokens_user_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_one_time_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_one_time_tokens_token_hash")),
    )
    op.create_index("ix_one_time_tokens_user_id", "one_time_tokens", ["user_id"], unique=False)
    op.create_index(
        "uq_one_time_tokens_pending_invite",
        "one_time_tokens",
        ["org_id", "email"],
        unique=True,
        postgresql_where=sa.text("purpose = 'invite' AND used_at IS NULL"),
    )
    op.create_table(
        "sessions",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("csrf_hash", sa.LargeBinary(), nullable=False),
        sa.Column("mfa_satisfied", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("idle_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("idle_expires_at <= expires_at", name=op.f("ck_sessions_idle_within_absolute")),
        sa.CheckConstraint("octet_length(csrf_hash) = 32", name=op.f("ck_sessions_csrf_hash_length")),
        sa.CheckConstraint("octet_length(token_hash) = 32", name=op.f("ck_sessions_token_hash_length")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_sessions_user_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_sessions_token_hash")),
    )
    op.create_index("ix_sessions_expires_at", "sessions", ["expires_at"], unique=False)
    op.create_index(
        "ix_sessions_user_id_active",
        "sessions",
        ["user_id"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_table(
        "subscriptions",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("plan", sa.Text(), server_default="free", nullable=False),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("provider_customer_id", sa.Text(), nullable=True),
        sa.Column("provider_subscription_id", sa.Text(), nullable=True),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_at_period_end", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("plan IN ('free', 'team', 'business')", name=op.f("ck_subscriptions_plan_valid")),
        sa.CheckConstraint(
            "status IN ('active', 'trialing', 'past_due', 'canceled')",
            name=op.f("ck_subscriptions_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_subscriptions_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("org_id", name=op.f("pk_subscriptions")),
        sa.UniqueConstraint("provider_customer_id", name=op.f("uq_subscriptions_provider_customer_id")),
        sa.UniqueConstraint(
            "provider_subscription_id", name=op.f("uq_subscriptions_provider_subscription_id")
        ),
    )
    op.create_table(
        "usage",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("period", sa.Date(), nullable=False),
        sa.Column("metric", sa.Text(), nullable=False),
        sa.Column("value", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "metric IN ('backtest_runs', 'forecast_runs', 'rows_ingested')",
            name=op.f("ck_usage_metric_valid"),
        ),
        sa.CheckConstraint("extract(day FROM period) = 1", name=op.f("ck_usage_period_is_month_start")),
        sa.CheckConstraint("value >= 0", name=op.f("ck_usage_value_non_negative")),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_usage_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("org_id", "period", "metric", name=op.f("pk_usage")),
    )


def _create_tenant_tables() -> None:
    op.create_table(
        "demand_weekly",
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("week", sa.Date(), nullable=False),
        sa.Column("quantity", sa.Double(), nullable=False),
        sa.Column("mean_price", sa.Double(), nullable=True),
        sa.Column("closed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("extract(isodow FROM week) = 1", name=op.f("ck_demand_weekly_week_is_monday")),
        sa.CheckConstraint("quantity >= 0", name=op.f("ck_demand_weekly_quantity_non_negative")),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_demand_weekly_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("org_id", "sku", "week", name=op.f("pk_demand_weekly")),
    )
    op.create_table(
        "inventory_snapshots",
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("on_hand", sa.Double(), nullable=False),
        sa.Column("on_order", sa.Double(), server_default=sa.text("0"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("on_order >= 0", name=op.f("ck_inventory_snapshots_on_order_non_negative")),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_inventory_snapshots_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("org_id", "sku", "as_of", name=op.f("pk_inventory_snapshots")),
    )
    op.create_table(
        "model_versions",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("family", sa.Text(), nullable=False),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("calibration", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("stage", sa.Text(), server_default="candidate", nullable=False),
        sa.Column("data_hash", sa.Text(), nullable=False),
        sa.Column("code_version", sa.Text(), nullable=False),
        sa.Column("artifact_digest", sa.Text(), nullable=True),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("promoted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "artifact_digest ~ '^[0-9a-f]{64}$'", name=op.f("ck_model_versions_artifact_digest_sha256_hex")
        ),
        sa.CheckConstraint(
            "stage IN ('candidate', 'shadow', 'champion', 'archived', 'rejected')",
            name=op.f("ck_model_versions_stage_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "parent_id"],
            ["model_versions.org_id", "model_versions.id"],
            name=op.f("fk_model_versions_org_id_parent_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_model_versions_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_versions")),
        sa.UniqueConstraint("org_id", "id", name=op.f("uq_model_versions_org_id_id")),
    )
    op.create_index(
        "ix_model_versions_org_id_created_at", "model_versions", ["org_id", "created_at"], unique=False
    )
    op.create_index(
        "uq_model_versions_one_champion_per_org",
        "model_versions",
        ["org_id"],
        unique=True,
        postgresql_where=sa.text("stage = 'champion'"),
    )
    op.create_table(
        "products",
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("unit_cost", sa.Double(), nullable=True),
        sa.Column("unit_price", sa.Double(), nullable=True),
        sa.Column("moq", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("case_pack", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("lead_time_mean_weeks", sa.Double(), nullable=True),
        sa.Column("lead_time_cv", sa.Double(), nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("case_pack >= 1", name=op.f("ck_products_case_pack_positive")),
        sa.CheckConstraint(
            "lead_time_cv IS NULL OR lead_time_cv >= 0", name=op.f("ck_products_lead_time_cv_non_negative")
        ),
        sa.CheckConstraint(
            "lead_time_mean_weeks IS NULL OR lead_time_mean_weeks > 0",
            name=op.f("ck_products_lead_time_mean_positive"),
        ),
        sa.CheckConstraint("moq >= 1", name=op.f("ck_products_moq_positive")),
        sa.CheckConstraint(
            "unit_cost IS NULL OR unit_cost >= 0", name=op.f("ck_products_unit_cost_non_negative")
        ),
        sa.CheckConstraint(
            "unit_price IS NULL OR unit_price >= 0", name=op.f("ck_products_unit_price_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_products_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("org_id", "sku", name=op.f("pk_products")),
    )
    op.create_table(
        "supply_settings",
        sa.Column("review_period_weeks", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("service_level", sa.Double(), server_default=sa.text("0.95"), nullable=False),
        sa.Column("holding_cost_rate", sa.Double(), server_default=sa.text("0.25"), nullable=False),
        sa.Column("default_lead_time_mean_weeks", sa.Double(), server_default=sa.text("2"), nullable=False),
        sa.Column("default_lead_time_cv", sa.Double(), server_default=sa.text("0.4"), nullable=False),
        sa.Column("budget_cap", sa.Double(), nullable=True),
        sa.Column("currency", sa.Text(), server_default="GBP", nullable=False),
        sa.Column("rule_cover_weeks", sa.Integer(), server_default=sa.text("4"), nullable=False),
        sa.Column("rule_lookback_weeks", sa.Integer(), server_default=sa.text("8"), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_supply_settings_currency_iso4217")),
        sa.CheckConstraint(
            "budget_cap IS NULL OR budget_cap > 0", name=op.f("ck_supply_settings_budget_cap_positive")
        ),
        sa.CheckConstraint(
            "default_lead_time_cv >= 0", name=op.f("ck_supply_settings_lead_time_cv_non_negative")
        ),
        sa.CheckConstraint(
            "default_lead_time_mean_weeks > 0", name=op.f("ck_supply_settings_lead_time_mean_positive")
        ),
        sa.CheckConstraint(
            "holding_cost_rate >= 0", name=op.f("ck_supply_settings_holding_cost_non_negative")
        ),
        sa.CheckConstraint(
            "review_period_weeks BETWEEN 1 AND 52", name=op.f("ck_supply_settings_review_period_range")
        ),
        sa.CheckConstraint("rule_cover_weeks >= 1", name=op.f("ck_supply_settings_rule_cover_positive")),
        sa.CheckConstraint(
            "rule_lookback_weeks >= 1", name=op.f("ck_supply_settings_rule_lookback_positive")
        ),
        sa.CheckConstraint(
            "service_level > 0 AND service_level < 1", name=op.f("ck_supply_settings_service_level_range")
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_supply_settings_org_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_supply_settings_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("org_id", name=op.f("pk_supply_settings")),
    )
    op.create_table(
        "uploads",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("rows_total", sa.Integer(), nullable=True),
        sa.Column("rows_accepted", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rows_quarantined", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("kind IN ('orders', 'products', 'inventory')", name=op.f("ck_uploads_kind_valid")),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_uploads_sha256_sha256_hex")),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'accepted', 'rejected')",
            name=op.f("ck_uploads_status_valid"),
        ),
        sa.CheckConstraint(
            "rows_total IS NULL OR (rows_accepted + rows_quarantined <= rows_total)",
            name=op.f("ck_uploads_row_counts_consistent"),
        ),
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_uploads_size_non_negative")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_uploads_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_uploads_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_uploads")),
        sa.UniqueConstraint("org_id", "id", name=op.f("uq_uploads_org_id_id")),
        sa.UniqueConstraint("org_id", "sha256", "kind", name=op.f("uq_uploads_org_id_sha256_kind")),
    )
    op.create_index("ix_uploads_org_id_created_at", "uploads", ["org_id", "created_at"], unique=False)
    op.create_table(
        "backtests",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("artifact_digest", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "artifact_digest ~ '^[0-9a-f]{64}$'", name=op.f("ck_backtests_artifact_digest_sha256_hex")
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name=op.f("ck_backtests_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_backtests_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_backtests_job_id"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_backtests_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_backtests")),
        sa.UniqueConstraint("org_id", "id", name=op.f("uq_backtests_org_id_id")),
    )
    op.create_index("ix_backtests_org_id_created_at", "backtests", ["org_id", "created_at"], unique=False)
    op.create_index(
        "uq_backtests_job_id",
        "backtests",
        ["job_id"],
        unique=True,
        postgresql_where=sa.text("job_id IS NOT NULL"),
    )
    op.create_table(
        "forecast_runs",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("model_version_id", sa.Uuid(), nullable=False),
        sa.Column("origin", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_forecast_runs_job_id"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "model_version_id"],
            ["model_versions.org_id", "model_versions.id"],
            name=op.f("fk_forecast_runs_org_id_model_version_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_forecast_runs_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forecast_runs")),
        sa.UniqueConstraint("org_id", "id", name=op.f("uq_forecast_runs_org_id_id")),
    )
    op.create_index(
        "ix_forecast_runs_org_id_created_at", "forecast_runs", ["org_id", "created_at"], unique=False
    )
    op.create_index(
        "uq_forecast_runs_job_id",
        "forecast_runs",
        ["job_id"],
        unique=True,
        postgresql_where=sa.text("job_id IS NOT NULL"),
    )
    op.create_table(
        "gate_decisions",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("champion_id", sa.Uuid(), nullable=True),
        sa.Column("challenger_id", sa.Uuid(), nullable=False),
        sa.Column("look", sa.Integer(), nullable=False),
        sa.Column("statistic", sa.Double(), nullable=True),
        sa.Column("p_value", sa.Double(), nullable=True),
        sa.Column("alpha_k", sa.Double(), nullable=False),
        sa.Column("ci_low", sa.Double(), nullable=True),
        sa.Column("ci_high", sa.Double(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('promote', 'keep', 'insufficient_data')",
            name=op.f("ck_gate_decisions_outcome_valid"),
        ),
        sa.CheckConstraint("look >= 0", name=op.f("ck_gate_decisions_look_non_negative")),
        sa.CheckConstraint(
            "p_value IS NULL OR (p_value >= 0 AND p_value <= 1)", name=op.f("ck_gate_decisions_p_value_range")
        ),
        sa.ForeignKeyConstraint(
            ["approved_by"], ["users.id"], name=op.f("fk_gate_decisions_approved_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "challenger_id"],
            ["model_versions.org_id", "model_versions.id"],
            name=op.f("fk_gate_decisions_org_id_challenger_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "champion_id"],
            ["model_versions.org_id", "model_versions.id"],
            name=op.f("fk_gate_decisions_org_id_champion_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_gate_decisions_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gate_decisions")),
    )
    op.create_index(
        "ix_gate_decisions_org_id_created_at", "gate_decisions", ["org_id", "created_at"], unique=False
    )
    op.create_table(
        "monitor_points",
        sa.Column("model_version_id", sa.Uuid(), nullable=False),
        sa.Column("week", sa.Date(), nullable=False),
        sa.Column("coverage80", sa.Double(), nullable=True),
        sa.Column("coverage95", sa.Double(), nullable=True),
        sa.Column("sql", sa.Double(), nullable=True),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "coverage80 IS NULL OR (coverage80 >= 0 AND coverage80 <= 1)",
            name=op.f("ck_monitor_points_coverage80_range"),
        ),
        sa.CheckConstraint(
            "coverage95 IS NULL OR (coverage95 >= 0 AND coverage95 <= 1)",
            name=op.f("ck_monitor_points_coverage95_range"),
        ),
        sa.CheckConstraint("n >= 0", name=op.f("ck_monitor_points_n_non_negative")),
        sa.ForeignKeyConstraint(
            ["org_id", "model_version_id"],
            ["model_versions.org_id", "model_versions.id"],
            name=op.f("fk_monitor_points_org_id_model_version_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_monitor_points_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("org_id", "model_version_id", "week", name=op.f("pk_monitor_points")),
    )
    op.create_table(
        "order_lines",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("upload_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Text(), nullable=False),
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("ordered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("quantity", sa.Double(), nullable=False),
        sa.Column("unit_price", sa.Double(), nullable=False),
        sa.Column("customer_ref", sa.Text(), nullable=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("unit_price > 0", name=op.f("ck_order_lines_unit_price_positive")),
        sa.ForeignKeyConstraint(
            ["org_id", "upload_id"],
            ["uploads.org_id", "uploads.id"],
            name=op.f("fk_order_lines_org_id_upload_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_order_lines_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_lines")),
    )
    op.create_index(
        "ix_order_lines_org_id_sku_ordered_at", "order_lines", ["org_id", "sku", "ordered_at"], unique=False
    )
    op.create_index("ix_order_lines_org_id_upload_id", "order_lines", ["org_id", "upload_id"], unique=False)
    op.create_table(
        "quarantine_rows",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("upload_id", sa.Uuid(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("reason_code", sa.Text(), nullable=False),
        sa.Column("raw", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "reason_code IN ('missing_value', 'bad_date', 'bad_number', 'non_positive_price', "
            "'non_product_code', 'duplicate_line', 'future_date', 'quantity_outlier', 'cancellation', "
            "'unit_scale_jump', 'date_shift_suspected')",
            name=op.f("ck_quarantine_rows_reason_code_valid"),
        ),
        sa.CheckConstraint("row_number >= 1", name=op.f("ck_quarantine_rows_row_number_positive")),
        sa.ForeignKeyConstraint(
            ["org_id", "upload_id"],
            ["uploads.org_id", "uploads.id"],
            name=op.f("fk_quarantine_rows_org_id_upload_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_quarantine_rows_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quarantine_rows")),
    )
    op.create_index(
        "ix_quarantine_rows_org_id_upload_id_row_number",
        "quarantine_rows",
        ["org_id", "upload_id", "row_number"],
        unique=False,
    )
    op.create_table(
        "forecast_values",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("h", sa.Integer(), nullable=False),
        sa.Column("week", sa.Date(), nullable=False),
        sa.Column("quantiles", postgresql.ARRAY(sa.DOUBLE_PRECISION()), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "cardinality(quantiles) = 15", name=op.f("ck_forecast_values_quantiles_match_levels")
        ),
        sa.CheckConstraint("h >= 1", name=op.f("ck_forecast_values_h_positive")),
        sa.ForeignKeyConstraint(
            ["org_id", "run_id"],
            ["forecast_runs.org_id", "forecast_runs.id"],
            name=op.f("fk_forecast_values_org_id_run_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_forecast_values_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("run_id", "sku", "h", name=op.f("pk_forecast_values")),
    )
    op.create_table(
        "order_proposals",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("forecast_run_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), server_default="draft", nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("totals", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status = 'draft' OR decided_at IS NOT NULL", name=op.f("ck_order_proposals_decision_recorded")
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'approved', 'rejected', 'exported')",
            name=op.f("ck_order_proposals_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_order_proposals_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_order_proposals_decided_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "forecast_run_id"],
            ["forecast_runs.org_id", "forecast_runs.id"],
            name=op.f("fk_order_proposals_org_id_forecast_run_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_order_proposals_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_proposals")),
        sa.UniqueConstraint("org_id", "id", name=op.f("uq_order_proposals_org_id_id")),
    )
    op.create_index(
        "ix_order_proposals_org_id_created_at", "order_proposals", ["org_id", "created_at"], unique=False
    )
    op.create_table(
        "order_lines_proposed",
        sa.Column("proposal_id", sa.Uuid(), nullable=False),
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Double(), nullable=False),
        sa.Column("order_week", sa.Date(), nullable=False),
        sa.Column("order_up_to", sa.Double(), nullable=False),
        sa.Column("inventory_position", sa.Double(), nullable=False),
        sa.Column("expected_fill_rate", sa.Double(), nullable=True),
        sa.Column("expected_cost", sa.Double(), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "expected_fill_rate IS NULL OR (expected_fill_rate >= 0 AND expected_fill_rate <= 1)",
            name=op.f("ck_order_lines_proposed_fill_rate_range"),
        ),
        sa.CheckConstraint("quantity >= 0", name=op.f("ck_order_lines_proposed_quantity_non_negative")),
        sa.ForeignKeyConstraint(
            ["org_id", "proposal_id"],
            ["order_proposals.org_id", "order_proposals.id"],
            name=op.f("fk_order_lines_proposed_org_id_proposal_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_order_lines_proposed_org_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("proposal_id", "sku", name=op.f("pk_order_lines_proposed")),
    )


def _enable_row_level_security() -> None:
    # FORCE applies the policy to the table owner too. An unset app.org_id must mean "no rows" (fail closed).
    # current_setting(..., true) is NULL before the setting was ever used on a connection, but '' after a
    # transaction-local set_config has ended (pooled connections), and ''::uuid would raise; NULLIF maps
    # both to NULL, so the comparison is NULL and no row is visible or writable.
    tenant = "NULLIF(current_setting('app.org_id', true), '')::uuid"
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (org_id = {tenant}) WITH CHECK (org_id = {tenant})"
        )


def _grant_application_privileges() -> None:
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}")
    # The audit log is append-only for the application.
    op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM {APP_ROLE}")
    # /readyz compares the applied revision with the code's expected head.
    op.execute(f"REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")
    # Tables added by later migrations get the same DML grants automatically. Row-level security is never
    # implicit: each new tenant table must enable it (tests/platform/test_schema.py fails otherwise).
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE stockwright_owner IN SCHEMA public "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE stockwright_owner IN SCHEMA public "
        f"GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLE}"
    )


def downgrade() -> None:
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE stockwright_owner IN SCHEMA public "
        "REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM stockwright_app"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE stockwright_owner IN SCHEMA public "
        "REVOKE USAGE, SELECT ON SEQUENCES FROM stockwright_app"
    )
    # Indexes, constraints and policies are dropped with their tables.
    op.drop_table("order_lines_proposed")
    op.drop_table("order_proposals")
    op.drop_table("forecast_values")
    op.drop_table("quarantine_rows")
    op.drop_table("order_lines")
    op.drop_table("monitor_points")
    op.drop_table("gate_decisions")
    op.drop_table("forecast_runs")
    op.drop_table("backtests")
    op.drop_table("usage")
    op.drop_table("uploads")
    op.drop_table("supply_settings")
    op.drop_table("subscriptions")
    op.drop_table("sessions")
    op.drop_table("products")
    op.drop_table("one_time_tokens")
    op.drop_table("model_versions")
    op.drop_table("mfa_recovery_codes")
    op.drop_table("memberships")
    op.drop_table("jobs")
    op.drop_table("inventory_snapshots")
    op.drop_table("demand_weekly")
    op.drop_table("api_keys")
    op.drop_table("users")
    op.drop_table("rate_limits")
    op.drop_table("organizations")
    op.drop_table("billing_events")
    op.drop_table("audit_log")
