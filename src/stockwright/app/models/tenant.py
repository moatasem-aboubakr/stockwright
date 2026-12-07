"""Tenant tables, ARCHITECTURE §4.2. Every table here is protected by the ``tenant_isolation`` RLS policy.

References between tenant tables are composite ``(org_id, <id>)`` foreign keys. Foreign-key checks bypass
row-level security, so a single-column reference would let a tenant attach rows to another tenant's parent;
the composite key makes that impossible at the schema level.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    PrimaryKeyConstraint,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, DOUBLE_PRECISION
from sqlalchemy.orm import Mapped, mapped_column

from stockwright.app.models.base import (
    Base,
    JsonDict,
    TenantMixin,
    enum_check,
    now_default,
    sha256_hex_check,
    user_ref,
    uuid_pk,
)
from stockwright.app.models.enums import (
    BacktestStatus,
    GateOutcome,
    ModelStage,
    ProposalStatus,
    QuarantineReason,
    UploadKind,
    UploadStatus,
)
from stockwright.ml.constants import LEVELS
from stockwright.ml.data.contracts import MAX_LINE_VALUE


def _tenant_fk(column: str, target: str, *, ondelete: str | None = "CASCADE") -> ForeignKeyConstraint:
    return ForeignKeyConstraint(["org_id", column], [f"{target}.org_id", f"{target}.id"], ondelete=ondelete)


class Upload(TenantMixin, Base):
    __tablename__ = "uploads"
    __table_args__ = (
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "sha256", "kind"),
        enum_check("kind", UploadKind),
        enum_check("status", UploadStatus),
        sha256_hex_check("sha256"),
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
        CheckConstraint(
            "rows_total IS NULL OR (rows_accepted + rows_quarantined <= rows_total)",
            name="row_counts_consistent",
        ),
        Index("ix_uploads_org_id_created_at", "org_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    kind: Mapped[str]
    filename: Mapped[str]
    sha256: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    rows_total: Mapped[int | None]
    rows_accepted: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    rows_quarantined: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    status: Mapped[str] = mapped_column(
        default=UploadStatus.PENDING.value, server_default=UploadStatus.PENDING.value
    )
    report: Mapped[JsonDict | None]
    created_by: Mapped[uuid.UUID | None] = user_ref()
    created_at: Mapped[datetime] = now_default()
    updated_at: Mapped[datetime] = now_default()


class QuarantineRow(TenantMixin, Base):
    __tablename__ = "quarantine_rows"
    __table_args__ = (
        _tenant_fk("upload_id", "uploads"),
        enum_check("reason_code", QuarantineReason),
        CheckConstraint("row_number >= 1", name="row_number_positive"),
        Index("ix_quarantine_rows_org_id_upload_id_row_number", "org_id", "upload_id", "row_number"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    upload_id: Mapped[uuid.UUID]
    row_number: Mapped[int]
    reason_code: Mapped[str]
    raw: Mapped[JsonDict]


class OrderLine(TenantMixin, Base):
    __tablename__ = "order_lines"
    __table_args__ = (
        _tenant_fk("upload_id", "uploads"),
        CheckConstraint("unit_price > 0", name="unit_price_positive"),
        # The ingest contract's bound (migration 0004): weekly sums of bounded lines cannot overflow.
        CheckConstraint(f"quantity > 0 AND quantity <= {MAX_LINE_VALUE}", name="quantity_in_range"),
        CheckConstraint(f"unit_price <= {MAX_LINE_VALUE}", name="unit_price_bounded"),
        Index("ix_order_lines_org_id_sku_ordered_at", "org_id", "sku", "ordered_at"),
        Index("ix_order_lines_org_id_upload_id", "org_id", "upload_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    upload_id: Mapped[uuid.UUID]
    order_id: Mapped[str]
    sku: Mapped[str]
    ordered_at: Mapped[datetime]
    quantity: Mapped[float]
    unit_price: Mapped[float]
    customer_ref: Mapped[str | None]


class Product(TenantMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        PrimaryKeyConstraint("org_id", "sku"),
        CheckConstraint("unit_cost IS NULL OR unit_cost >= 0", name="unit_cost_non_negative"),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("moq >= 1", name="moq_positive"),
        CheckConstraint("case_pack >= 1", name="case_pack_positive"),
        CheckConstraint(
            "lead_time_mean_weeks IS NULL OR lead_time_mean_weeks > 0", name="lead_time_mean_positive"
        ),
        CheckConstraint("lead_time_cv IS NULL OR lead_time_cv >= 0", name="lead_time_cv_non_negative"),
    )

    sku: Mapped[str]
    description: Mapped[str | None]
    unit_cost: Mapped[float | None]
    unit_price: Mapped[float | None]
    moq: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    case_pack: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    lead_time_mean_weeks: Mapped[float | None]
    lead_time_cv: Mapped[float | None]
    active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    updated_at: Mapped[datetime] = now_default()


class DemandWeekly(TenantMixin, Base):
    __tablename__ = "demand_weekly"
    __table_args__ = (
        PrimaryKeyConstraint("org_id", "sku", "week"),
        CheckConstraint("quantity >= 0", name="quantity_non_negative"),
        CheckConstraint("extract(isodow FROM week) = 1", name="week_is_monday"),
    )

    sku: Mapped[str]
    week: Mapped[date]
    quantity: Mapped[float]
    mean_price: Mapped[float | None]
    closed: Mapped[bool] = mapped_column(default=False, server_default=text("false"))


class InventorySnapshot(TenantMixin, Base):
    __tablename__ = "inventory_snapshots"
    __table_args__ = (
        PrimaryKeyConstraint("org_id", "sku", "as_of"),
        CheckConstraint("on_order >= 0", name="on_order_non_negative"),
    )

    sku: Mapped[str]
    as_of: Mapped[date]
    # Negative on-hand (back-orders recorded by a POS) is real data and therefore allowed.
    on_hand: Mapped[float]
    on_order: Mapped[float] = mapped_column(default=0.0, server_default=text("0"))


class SupplySettings(TenantMixin, Base):
    __tablename__ = "supply_settings"
    __table_args__ = (
        PrimaryKeyConstraint("org_id"),
        CheckConstraint("review_period_weeks BETWEEN 1 AND 52", name="review_period_range"),
        CheckConstraint("service_level > 0 AND service_level < 1", name="service_level_range"),
        CheckConstraint("holding_cost_rate >= 0", name="holding_cost_non_negative"),
        CheckConstraint("default_lead_time_mean_weeks > 0", name="lead_time_mean_positive"),
        CheckConstraint("default_lead_time_cv >= 0", name="lead_time_cv_non_negative"),
        CheckConstraint("budget_cap IS NULL OR budget_cap > 0", name="budget_cap_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        CheckConstraint("rule_cover_weeks >= 1", name="rule_cover_positive"),
        CheckConstraint("rule_lookback_weeks >= 1", name="rule_lookback_positive"),
    )

    review_period_weeks: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    service_level: Mapped[float] = mapped_column(default=0.95, server_default=text("0.95"))
    holding_cost_rate: Mapped[float] = mapped_column(default=0.25, server_default=text("0.25"))
    default_lead_time_mean_weeks: Mapped[float] = mapped_column(default=2.0, server_default=text("2"))
    default_lead_time_cv: Mapped[float] = mapped_column(default=0.4, server_default=text("0.4"))
    budget_cap: Mapped[float | None]
    currency: Mapped[str] = mapped_column(default="GBP", server_default="GBP")
    rule_cover_weeks: Mapped[int] = mapped_column(default=4, server_default=text("4"))
    rule_lookback_weeks: Mapped[int] = mapped_column(default=8, server_default=text("8"))
    updated_by: Mapped[uuid.UUID | None] = user_ref()
    updated_at: Mapped[datetime] = now_default()


class ModelVersion(TenantMixin, Base):
    __tablename__ = "model_versions"
    __table_args__ = (
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(["org_id", "parent_id"], ["model_versions.org_id", "model_versions.id"]),
        enum_check("stage", ModelStage),
        sha256_hex_check("artifact_digest"),
        Index(
            "uq_model_versions_one_champion_per_org",
            "org_id",
            unique=True,
            postgresql_where=text("stage = 'champion'"),
        ),
        Index("ix_model_versions_org_id_created_at", "org_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    family: Mapped[str]
    params: Mapped[JsonDict] = mapped_column(default=dict, server_default=text("'{}'::jsonb"))
    calibration: Mapped[JsonDict | None]
    stage: Mapped[str] = mapped_column(
        default=ModelStage.CANDIDATE.value, server_default=ModelStage.CANDIDATE.value
    )
    data_hash: Mapped[str]
    code_version: Mapped[str]
    artifact_digest: Mapped[str | None]
    metrics: Mapped[JsonDict | None]
    parent_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = now_default()
    promoted_at: Mapped[datetime | None]


class Backtest(TenantMixin, Base):
    __tablename__ = "backtests"
    __table_args__ = (
        UniqueConstraint("org_id", "id"),
        enum_check("status", BacktestStatus),
        sha256_hex_check("artifact_digest"),
        Index("uq_backtests_job_id", "job_id", unique=True, postgresql_where=text("job_id IS NOT NULL")),
        Index("ix_backtests_org_id_created_at", "org_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(
        default=BacktestStatus.QUEUED.value, server_default=BacktestStatus.QUEUED.value
    )
    config: Mapped[JsonDict]
    summary: Mapped[JsonDict | None]
    artifact_digest: Mapped[str | None]
    created_by: Mapped[uuid.UUID | None] = user_ref()
    created_at: Mapped[datetime] = now_default()
    finished_at: Mapped[datetime | None]


class ForecastRun(TenantMixin, Base):
    __tablename__ = "forecast_runs"
    __table_args__ = (
        UniqueConstraint("org_id", "id"),
        _tenant_fk("model_version_id", "model_versions", ondelete=None),
        Index("uq_forecast_runs_job_id", "job_id", unique=True, postgresql_where=text("job_id IS NOT NULL")),
        Index("ix_forecast_runs_org_id_created_at", "org_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    model_version_id: Mapped[uuid.UUID]
    origin: Mapped[date]
    created_at: Mapped[datetime] = now_default()
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))


class ForecastValue(TenantMixin, Base):
    __tablename__ = "forecast_values"
    __table_args__ = (
        PrimaryKeyConstraint("run_id", "sku", "h"),
        _tenant_fk("run_id", "forecast_runs"),
        CheckConstraint("h >= 1", name="h_positive"),
        # Quantiles are stored in ml.constants.LEVELS order.
        CheckConstraint(f"cardinality(quantiles) = {len(LEVELS)}", name="quantiles_match_levels"),
    )

    run_id: Mapped[uuid.UUID]
    sku: Mapped[str]
    h: Mapped[int]
    week: Mapped[date]
    quantiles: Mapped[list[float]] = mapped_column(ARRAY(DOUBLE_PRECISION))


class OrderProposal(TenantMixin, Base):
    """Approval by someone other than the creator (unless the org has one member) is a service rule."""

    __tablename__ = "order_proposals"
    __table_args__ = (
        UniqueConstraint("org_id", "id"),
        _tenant_fk("forecast_run_id", "forecast_runs", ondelete=None),
        enum_check("status", ProposalStatus),
        CheckConstraint("status = 'draft' OR decided_at IS NOT NULL", name="decision_recorded"),
        Index("ix_order_proposals_org_id_created_at", "org_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    forecast_run_id: Mapped[uuid.UUID]
    status: Mapped[str] = mapped_column(
        default=ProposalStatus.DRAFT.value, server_default=ProposalStatus.DRAFT.value
    )
    created_by: Mapped[uuid.UUID | None] = user_ref()
    decided_by: Mapped[uuid.UUID | None] = user_ref()
    decided_at: Mapped[datetime | None]
    totals: Mapped[JsonDict | None]
    created_at: Mapped[datetime] = now_default()


class ProposedOrderLine(TenantMixin, Base):
    __tablename__ = "order_lines_proposed"
    __table_args__ = (
        PrimaryKeyConstraint("proposal_id", "sku"),
        _tenant_fk("proposal_id", "order_proposals"),
        CheckConstraint("quantity >= 0", name="quantity_non_negative"),
        CheckConstraint(
            "expected_fill_rate IS NULL OR (expected_fill_rate >= 0 AND expected_fill_rate <= 1)",
            name="fill_rate_range",
        ),
    )

    proposal_id: Mapped[uuid.UUID]
    sku: Mapped[str]
    quantity: Mapped[float]
    order_week: Mapped[date]
    order_up_to: Mapped[float]
    inventory_position: Mapped[float]
    expected_fill_rate: Mapped[float | None]
    expected_cost: Mapped[float | None]
    details: Mapped[JsonDict | None]


class GateDecision(TenantMixin, Base):
    __tablename__ = "gate_decisions"
    __table_args__ = (
        ForeignKeyConstraint(["org_id", "champion_id"], ["model_versions.org_id", "model_versions.id"]),
        ForeignKeyConstraint(["org_id", "challenger_id"], ["model_versions.org_id", "model_versions.id"]),
        enum_check("outcome", GateOutcome),
        CheckConstraint("look >= 0", name="look_non_negative"),
        CheckConstraint("p_value IS NULL OR (p_value >= 0 AND p_value <= 1)", name="p_value_range"),
        Index("ix_gate_decisions_org_id_created_at", "org_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    champion_id: Mapped[uuid.UUID | None]
    challenger_id: Mapped[uuid.UUID]
    look: Mapped[int]
    statistic: Mapped[float | None]
    p_value: Mapped[float | None]
    alpha_k: Mapped[float]
    ci_low: Mapped[float | None]
    ci_high: Mapped[float | None]
    outcome: Mapped[str]
    approved_by: Mapped[uuid.UUID | None] = user_ref()
    created_at: Mapped[datetime] = now_default()


class MonitorPoint(TenantMixin, Base):
    __tablename__ = "monitor_points"
    __table_args__ = (
        PrimaryKeyConstraint("org_id", "model_version_id", "week"),
        ForeignKeyConstraint(
            ["org_id", "model_version_id"], ["model_versions.org_id", "model_versions.id"], ondelete="CASCADE"
        ),
        CheckConstraint(
            "coverage80 IS NULL OR (coverage80 >= 0 AND coverage80 <= 1)", name="coverage80_range"
        ),
        CheckConstraint(
            "coverage95 IS NULL OR (coverage95 >= 0 AND coverage95 <= 1)", name="coverage95_range"
        ),
        CheckConstraint("n >= 0", name="n_non_negative"),
    )

    model_version_id: Mapped[uuid.UUID]
    week: Mapped[date]
    coverage80: Mapped[float | None]
    coverage95: Mapped[float | None]
    sql: Mapped[float | None]
    n: Mapped[int]
