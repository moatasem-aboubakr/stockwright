"""SQLAlchemy ORM models for every table in ARCHITECTURE §4 (one metadata, one migration lineage)."""

from stockwright.app.models.base import Base, JsonDict, TenantMixin
from stockwright.app.models.enums import (
    ApiKeyScope,
    BacktestStatus,
    GateOutcome,
    JobStatus,
    ModelStage,
    Plan,
    ProposalStatus,
    QuarantineReason,
    Role,
    SubscriptionStatus,
    TokenPurpose,
    UploadKind,
    UploadStatus,
    UsageMetric,
)
from stockwright.app.models.platform import (
    ApiKey,
    AuditLog,
    BillingEvent,
    Job,
    Membership,
    MfaRecoveryCode,
    OneTimeToken,
    Organization,
    RateLimitBucket,
    Subscription,
    Usage,
    User,
    UserSession,
)
from stockwright.app.models.tenant import (
    Backtest,
    DemandWeekly,
    ForecastRun,
    ForecastValue,
    GateDecision,
    InventorySnapshot,
    ModelVersion,
    MonitorPoint,
    OrderLine,
    OrderProposal,
    Product,
    ProposedOrderLine,
    QuarantineRow,
    SupplySettings,
    Upload,
)

_TENANT_BY_TABLE: dict[str, type[Base]] = {
    mapper.class_.__tablename__: mapper.class_
    for mapper in Base.registry.mappers
    if getattr(mapper.class_, "__tenant__", False)
}
# Tables protected by the tenant_isolation RLS policy, in foreign-key dependency order (parents first).
TENANT_MODELS: tuple[type[Base], ...] = tuple(
    _TENANT_BY_TABLE[table.name] for table in Base.metadata.sorted_tables if table.name in _TENANT_BY_TABLE
)
TENANT_TABLE_NAMES: frozenset[str] = frozenset(_TENANT_BY_TABLE)

__all__ = [
    "TENANT_MODELS",
    "TENANT_TABLE_NAMES",
    "ApiKey",
    "ApiKeyScope",
    "AuditLog",
    "Backtest",
    "BacktestStatus",
    "Base",
    "BillingEvent",
    "DemandWeekly",
    "ForecastRun",
    "ForecastValue",
    "GateDecision",
    "GateOutcome",
    "InventorySnapshot",
    "Job",
    "JobStatus",
    "JsonDict",
    "Membership",
    "MfaRecoveryCode",
    "ModelStage",
    "ModelVersion",
    "MonitorPoint",
    "OneTimeToken",
    "OrderLine",
    "OrderProposal",
    "Organization",
    "Plan",
    "Product",
    "ProposalStatus",
    "ProposedOrderLine",
    "QuarantineReason",
    "QuarantineRow",
    "RateLimitBucket",
    "Role",
    "Subscription",
    "SubscriptionStatus",
    "SupplySettings",
    "TenantMixin",
    "TokenPurpose",
    "Upload",
    "UploadKind",
    "UploadStatus",
    "Usage",
    "UsageMetric",
    "User",
    "UserSession",
]
