"""Model registry endpoints (ARCHITECTURE §5 Models): list versions, the read-only gate preview, gated
promotion (the admin's approval), rollback and gate decisions.

Authorisation: the gate preview is a read (viewer or higher, or an API key with the ``read`` scope). It writes
nothing, is a deterministic function of evidence those readers can already see (backtest summaries, models,
gate decisions), and costs one bootstrap over at most (evaluation origins x SKUs) losses, bounded by
GATE_BOOTSTRAP_RESAMPLES. Promotion and rollback stay admin or owner only.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from stockwright.app.api.deps import AdminAccess, DbDep, NowDep, SettingsDep
from stockwright.app.api.product_deps import Limit, Offset, Page, ReadAccess
from stockwright.app.models import GateDecision, GateOutcome, ModelStage, ModelVersion
from stockwright.app.services import registry

router = APIRouter(tags=["models"])


class ModelView(BaseModel):
    id: uuid.UUID
    family: str
    stage: ModelStage
    params: dict[str, Any]
    calibration_variant: str | None
    metrics: dict[str, Any] | None
    data_hash: str
    code_version: str
    artifact_digest: str | None
    parent_id: uuid.UUID | None
    created_at: datetime
    promoted_at: datetime | None

    @classmethod
    def of(cls, model: ModelVersion) -> ModelView:
        variant = model.calibration.get("variant") if model.calibration else None
        return cls(
            id=model.id,
            family=model.family,
            stage=ModelStage(model.stage),
            params=model.params,
            calibration_variant=str(variant) if variant is not None else None,
            metrics=model.metrics,
            data_hash=model.data_hash,
            code_version=model.code_version,
            artifact_digest=model.artifact_digest,
            parent_id=model.parent_id,
            created_at=model.created_at,
            promoted_at=model.promoted_at,
        )


class GateDecisionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    champion_id: uuid.UUID | None
    challenger_id: uuid.UUID
    look: int
    statistic: float | None
    p_value: float | None
    alpha_k: float
    ci_low: float | None
    ci_high: float | None
    outcome: GateOutcome
    approved_by: uuid.UUID | None
    created_at: datetime


class GatePreviewView(BaseModel):
    """What the gate would decide if an admin promoted the candidate now; nothing is recorded."""

    model_id: uuid.UUID
    champion_id: uuid.UUID | None
    reference: Literal["champion", "benchmark"]
    look: int
    statistic: float | None
    p_value: float | None
    alpha_k: float
    ci_low: float | None
    ci_high: float | None
    n_origins: int
    outcome: GateOutcome
    would_promote: bool
    recorded: Literal[False] = False


def _finite(value: float) -> float | None:
    return value if math.isfinite(value) else None


class PromotionResult(BaseModel):
    decision: GateDecisionView
    model: ModelView


class RollbackResult(BaseModel):
    restored: ModelView
    rolled_back: ModelView


def _decision(db: DbDep, decision: GateDecision) -> GateDecisionView:
    db.flush()
    db.refresh(decision)
    return GateDecisionView.model_validate(decision)


@router.get("/orgs/{org_id}/models", response_model=Page[ModelView])
def list_models(access: ReadAccess, db: DbDep, offset: Offset = 0, limit: Limit = 50) -> Page[ModelView]:
    rows, total = registry.list_models(db, access.org_id, offset=offset, limit=limit)
    return Page[ModelView](items=[ModelView.of(m) for m in rows], total=total, offset=offset, limit=limit)


@router.get("/orgs/{org_id}/models/{model_id}/gate-preview", response_model=GatePreviewView)
def gate_preview(
    model_id: uuid.UUID, access: ReadAccess, db: DbDep, settings: SettingsDep
) -> GatePreviewView:
    gate = registry.gate_preview(db, settings, access.org_id, model_id)
    result = gate.result
    return GatePreviewView(
        model_id=gate.candidate.id,
        champion_id=gate.champion_id,
        reference=gate.reference,
        look=gate.look,
        statistic=_finite(result.statistic),
        p_value=_finite(result.p_value),
        alpha_k=result.alpha_k,
        ci_low=_finite(result.ci[0]),
        ci_high=_finite(result.ci[1]),
        n_origins=result.n_origins,
        outcome=GateOutcome(result.decision),
        would_promote=result.decision == GateOutcome.PROMOTE.value,
    )


@router.post("/orgs/{org_id}/models/{model_id}/promote", response_model=PromotionResult)
def promote(
    model_id: uuid.UUID, access: AdminAccess, db: DbDep, settings: SettingsDep, now: NowDep
) -> PromotionResult:
    decision, model = registry.promote(db, settings, access, model_id, now=now)
    return PromotionResult(decision=_decision(db, decision), model=ModelView.of(model))


@router.post("/orgs/{org_id}/models/{model_id}/rollback", response_model=RollbackResult)
def rollback(model_id: uuid.UUID, access: AdminAccess, db: DbDep, now: NowDep) -> RollbackResult:
    restored, rolled_back = registry.rollback(db, access, model_id, now=now)
    return RollbackResult(restored=ModelView.of(restored), rolled_back=ModelView.of(rolled_back))


@router.get("/orgs/{org_id}/gate-decisions", response_model=Page[GateDecisionView])
def gate_decisions(
    access: ReadAccess, db: DbDep, offset: Offset = 0, limit: Limit = 50
) -> Page[GateDecisionView]:
    rows, total = registry.list_gate_decisions(db, access.org_id, offset=offset, limit=limit)
    return Page[GateDecisionView](
        items=[GateDecisionView.model_validate(r) for r in rows], total=total, offset=offset, limit=limit
    )
