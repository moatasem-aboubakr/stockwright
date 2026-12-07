"""Model registry endpoints (ARCHITECTURE §5 Models): list versions, gated promotion, rollback and gate
decisions."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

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
