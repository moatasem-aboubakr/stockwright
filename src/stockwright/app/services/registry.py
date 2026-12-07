"""Model registry: listing, gated promotion and rollback (ARCHITECTURE §3.9, §5 Models; ADR-0006; PRD FR-7).

Promotion rules
---------------
* Two steps (ADR-0006): ``gate_preview`` runs the gate on the stored evidence and returns what it would
  decide without writing anything (no decision row, no stage change, no alpha spent). ``promote`` is the
  human approval: an admin or owner asks for it, the gate is run again under the organisation lock on the
  same evidence and seed (so the same numbers unless the champion changed or another candidate's decision
  against the same champion used up the look in between, which lowers ``alpha_k``), the
  decision is recorded, and ``approved_by`` is set when the gate lets the promotion through. The gate can
  refuse a promotion an admin approves; an admin cannot promote a candidate the gate refuses.
* Only a ``candidate`` (or ``shadow``) version can be promoted or previewed.
* Evidence: the per-origin losses the backtest stored in the candidate's artifact, from the held-out
  evaluation origins only (the family was chosen on earlier selection origins; services/backtests.py). When
  the organisation has a champion, the backtest replayed the champion's family and parameters on the same
  origins and SKUs, and the gate pairs those losses with the candidate's. A candidate evaluated against a
  different champion (the champion changed since its backtest) is refused with ``stale_evidence``.
* First champion: with no champion, the candidate is compared with the seasonal-naive benchmark (naive when
  the candidate is itself seasonal naive) from the same backtest. A model becomes the first champion only if
  it beats the benchmark under the same gate.
* The gate is ``ml.gate.gate_test`` (studentised moving-block bootstrap, one-sided). Alpha spending: look k
  is the k-th tested challenger against the current champion (or the k-th first-champion attempt), tested at
  ``alpha * 2**-k``, so the false-promotion rate over one champion's tenure is at most alpha. A pair
  (champion, challenger) is tested once: the evidence is fixed, so a repeat returns ``gate_already_decided``.
* Outcomes: ``promote`` (the candidate becomes champion and the previous champion is archived), ``keep``
  (the candidate is rejected) and ``insufficient_data`` (too few origins; the candidate stays a candidate).

Rollback restores the champion's parent (the champion it replaced) and marks the rolled-back version
``rejected``; it is used manually by admins and automatically on a coverage breach.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.db import bind_tenant
from stockwright.app.errors import ConflictError, not_found
from stockwright.app.models import GateDecision, GateOutcome, ModelStage, ModelVersion
from stockwright.app.services import audit
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.audit import Actor
from stockwright.app.services.backtests import EVALUATION_FILE, current_champion
from stockwright.app.services.members import lock_org
from stockwright.app.storage import org_root
from stockwright.ml.artifacts import ArtifactError, ArtifactStore
from stockwright.ml.constants import SEED
from stockwright.ml.gate import GateResult, alpha_at_look, gate_test

PROMOTABLE = (ModelStage.CANDIDATE.value, ModelStage.SHADOW.value)


def list_models(db: Session, org_id: uuid.UUID, *, offset: int, limit: int) -> tuple[list[ModelVersion], int]:
    bind_tenant(db, org_id)
    total = (
        db.scalar(select(func.count()).select_from(ModelVersion).where(ModelVersion.org_id == org_id)) or 0
    )
    rows = db.scalars(
        select(ModelVersion)
        .where(ModelVersion.org_id == org_id)
        .order_by(ModelVersion.created_at.desc(), ModelVersion.id)
        .offset(offset)
        .limit(limit)
    )
    return list(rows), int(total)


def get_model(db: Session, org_id: uuid.UUID, model_id: uuid.UUID, *, lock: bool = False) -> ModelVersion:
    bind_tenant(db, org_id)
    query = select(ModelVersion).where(ModelVersion.org_id == org_id, ModelVersion.id == model_id)
    if lock:
        query = query.with_for_update()
    model = db.scalars(query).one_or_none()
    if model is None:
        raise not_found("model")
    return model


def load_evaluation(settings: Settings, org_id: uuid.UUID, model: ModelVersion) -> pd.DataFrame:
    if model.artifact_digest is None:
        raise ConflictError("no_evidence", "This model version has no stored backtest evidence.")
    try:
        directory = ArtifactStore(org_root(settings, org_id) / "models").get_dir(model.artifact_digest)
    except ArtifactError as exc:
        raise ConflictError(
            "artifact_corrupt", "The model artifact failed verification; it cannot be promoted."
        ) from exc
    return pd.read_parquet(directory / EVALUATION_FILE)


def loss_matrices(evaluation: pd.DataFrame, reference: str) -> tuple[np.ndarray, np.ndarray]:
    """``(T, n)`` reference and candidate loss matrices over the origins where both were scored."""
    pairs = evaluation.loc[:, ["origin", "sku", "candidate", reference]].dropna()
    reference_matrix = pairs.pivot(index="origin", columns="sku", values=reference).sort_index()
    candidate_matrix = pairs.pivot(index="origin", columns="sku", values="candidate").reindex_like(
        reference_matrix
    )
    return reference_matrix.to_numpy(dtype=np.float64), candidate_matrix.to_numpy(dtype=np.float64)


def _finite(value: float) -> float | None:
    return value if math.isfinite(value) else None


def _look(db: Session, org_id: uuid.UUID, champion_id: uuid.UUID | None) -> int:
    query = (
        select(func.count())
        .select_from(GateDecision)
        .where(
            GateDecision.org_id == org_id,
            GateDecision.outcome.in_([GateOutcome.PROMOTE.value, GateOutcome.KEEP.value]),
        )
    )
    query = query.where(
        GateDecision.champion_id == champion_id
        if champion_id is not None
        else GateDecision.champion_id.is_(None)
    )
    return int(db.scalar(query) or 0) + 1


@dataclass(frozen=True)
class GateEvaluation:
    """The gate's verdict on a candidate's stored evidence, before anything is recorded."""

    candidate: ModelVersion
    champion: ModelVersion | None
    reference: Literal["champion", "benchmark"]
    look: int
    result: GateResult

    @property
    def champion_id(self) -> uuid.UUID | None:
        return self.champion.id if self.champion is not None else None


def _evaluate(
    db: Session, settings: Settings, org_id: uuid.UUID, model_id: uuid.UUID, *, lock: bool
) -> GateEvaluation:
    """Check that the candidate may be tested against the current champion and run the gate (no writes)."""
    bind_tenant(db, org_id)
    champion = current_champion(db, org_id, lock=lock)
    candidate = get_model(db, org_id, model_id, lock=lock)
    if candidate.stage not in PROMOTABLE:
        raise ConflictError(
            "invalid_stage",
            f"Only candidate models can be promoted; this one is {candidate.stage}.",
            details={"stage": candidate.stage},
        )
    champion_id = champion.id if champion is not None else None
    if champion is not None and candidate.parent_id != champion.id:
        raise ConflictError(
            "stale_evidence",
            "This candidate was evaluated against a different champion; run a new backtest.",
            details={"evaluated_against": str(candidate.parent_id) if candidate.parent_id else None},
        )
    previous = db.scalars(
        select(GateDecision).where(
            GateDecision.org_id == org_id,
            GateDecision.challenger_id == candidate.id,
            GateDecision.champion_id == champion_id if champion_id else GateDecision.champion_id.is_(None),
        )
    ).first()
    if previous is not None:
        raise ConflictError(
            "gate_already_decided",
            "The gate has already decided on this candidate against the current champion.",
            details={"gate_decision_id": str(previous.id), "outcome": previous.outcome},
        )

    evaluation = load_evaluation(settings, org_id, candidate)
    reference: Literal["champion", "benchmark"] = "champion" if champion is not None else "benchmark"
    look = _look(db, org_id, champion_id)
    loss_reference, loss_candidate = loss_matrices(evaluation, reference)
    if loss_reference.shape[0] == 0:
        result = GateResult(
            statistic=float("nan"),
            p_value=float("nan"),
            alpha_k=alpha_at_look(settings.gate_alpha, look),
            ci=(float("nan"), float("nan")),
            decision="insufficient_data",
            n_origins=0,
        )
    else:
        result = gate_test(
            loss_reference,
            loss_candidate,
            look=look,
            alpha=settings.gate_alpha,
            block=settings.gate_block,
            n_boot=settings.gate_bootstrap_resamples,
            seed=SEED,
        )
    return GateEvaluation(
        candidate=candidate, champion=champion, reference=reference, look=look, result=result
    )


def gate_preview(db: Session, settings: Settings, org_id: uuid.UUID, model_id: uuid.UUID) -> GateEvaluation:
    """What the gate would decide if the candidate were promoted now. Read-only: nothing is locked, recorded
    or audited, and no alpha is spent (the look number is only consumed by a recorded decision)."""
    return _evaluate(db, settings, org_id, model_id, lock=False)


def promote(
    db: Session, settings: Settings, access: OrgAccess, model_id: uuid.UUID, *, now: datetime
) -> tuple[GateDecision, ModelVersion]:
    """The admin's approval: re-run the gate under the organisation lock and record its decision."""
    # Promotions and rollbacks of one organisation are serialised on its row, so each sees the champion
    # the previous one left behind.
    lock_org(db, access.org_id)
    gate = _evaluate(db, settings, access.org_id, model_id, lock=True)
    candidate, champion, result = gate.candidate, gate.champion, gate.result
    champion_id = gate.champion_id
    promoted = result.decision == GateOutcome.PROMOTE.value
    decision = GateDecision(
        org_id=access.org_id,
        champion_id=champion_id,
        challenger_id=candidate.id,
        look=gate.look,
        statistic=_finite(result.statistic),
        p_value=_finite(result.p_value),
        alpha_k=result.alpha_k,
        ci_low=_finite(result.ci[0]),
        ci_high=_finite(result.ci[1]),
        outcome=result.decision,
        approved_by=access.user_id if promoted else None,
    )
    db.add(decision)
    if promoted:
        if champion is not None:
            champion.stage = ModelStage.ARCHIVED.value
            db.flush()  # the one-champion partial unique index sees the archive before the promotion
        candidate.stage = ModelStage.CHAMPION.value
        candidate.promoted_at = now
    elif result.decision == GateOutcome.KEEP.value:
        candidate.stage = ModelStage.REJECTED.value
    db.flush()
    details: dict[str, Any] = {
        "outcome": result.decision,
        "champion_id": str(champion_id) if champion_id else None,
        "reference": gate.reference,
        "look": gate.look,
        "p_value": decision.p_value,
        "alpha_k": decision.alpha_k,
        "statistic": decision.statistic,
        "n_origins": result.n_origins,
        "gate_decision_id": str(decision.id),
    }
    audit.record(
        db,
        "model.promoted" if promoted else "model.promotion_refused",
        actor=access.actor,
        org_id=access.org_id,
        target_type="model_version",
        target_id=candidate.id,
        details=details,
    )
    return decision, candidate


def rollback_champion(
    db: Session,
    org_id: uuid.UUID,
    *,
    actor: Actor,
    reason: str,
    now: datetime,
    details: dict[str, Any] | None = None,
) -> tuple[ModelVersion, ModelVersion] | None:
    """Restore the champion's parent; returns ``(restored, rolled_back)`` or None without a previous one."""
    lock_org(db, org_id)
    champion = current_champion(db, org_id, lock=True)
    if champion is None or champion.parent_id is None:
        return None
    previous = db.scalars(
        select(ModelVersion)
        .where(
            ModelVersion.org_id == org_id,
            ModelVersion.id == champion.parent_id,
            ModelVersion.stage == ModelStage.ARCHIVED.value,
        )
        .with_for_update()
    ).one_or_none()
    if previous is None:
        return None
    champion.stage = ModelStage.REJECTED.value
    db.flush()
    previous.stage = ModelStage.CHAMPION.value
    previous.promoted_at = now
    db.flush()
    audit.record(
        db,
        "model.rolled_back",
        actor=actor,
        org_id=org_id,
        target_type="model_version",
        target_id=champion.id,
        details={"from": str(champion.id), "to": str(previous.id), "reason": reason, **(details or {})},
    )
    return previous, champion


def rollback(
    db: Session, access: OrgAccess, model_id: uuid.UUID, *, now: datetime
) -> tuple[ModelVersion, ModelVersion]:
    # Lock before reading the stage: otherwise a promotion committing between this check and the lock taken
    # in rollback_champion would make this request roll back the newly promoted model instead of the one
    # the admin asked for.
    lock_org(db, access.org_id)
    model = get_model(db, access.org_id, model_id)
    if model.stage != ModelStage.CHAMPION.value:
        raise ConflictError(
            "not_champion", "Only the current champion can be rolled back.", details={"stage": model.stage}
        )
    outcome = rollback_champion(db, access.org_id, actor=access.actor, reason="manual", now=now)
    if outcome is None:
        raise ConflictError("no_previous_champion", "There is no previous champion to roll back to.")
    return outcome


def list_gate_decisions(
    db: Session, org_id: uuid.UUID, *, offset: int, limit: int
) -> tuple[list[GateDecision], int]:
    bind_tenant(db, org_id)
    total = (
        db.scalar(select(func.count()).select_from(GateDecision).where(GateDecision.org_id == org_id)) or 0
    )
    rows = db.scalars(
        select(GateDecision)
        .where(GateDecision.org_id == org_id)
        .order_by(GateDecision.created_at.desc(), GateDecision.id)
        .offset(offset)
        .limit(limit)
    )
    return list(rows), int(total)
