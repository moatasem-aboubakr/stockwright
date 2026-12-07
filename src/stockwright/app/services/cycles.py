"""The weekly cycle (ARCHITECTURE §5 Monitoring, §6 ``weekly_cycle``, §11; PRD FR-10).

One run, in order:

1. demo organisations only: ingest the next week of the bundled history (the replay clock);
2. rebuild the weekly demand panel so newly arrived actuals are included;
3. score earlier forecasts against the new actuals (``monitor_points``);
4. apply the coverage breach rule to the champion; on a breach roll back to the previous champion, write an
   audit entry and queue one ``send_email`` job (template ``model_rolled_back``) per owner and admin, all in
   the rollback's transaction: the notices exist exactly when the rollback committed, and the queue retries
   a failed delivery with backoff instead of the cycle dropping it;
5. forecast with the (possibly restored) champion;
6. create a draft order proposal from that forecast.

Each step is idempotent, so a retried cycle does not duplicate work: the demo replay week is recorded on the
cycle's job and a retry finishes that week rather than advancing again, the forecast run is keyed by the
cycle's job id and at most one proposal is drafted per forecast run by the cycle.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.db import Database
from stockwright.app.errors import AppError
from stockwright.app.models import Job, Membership, OrderProposal, Role, User
from stockwright.app.services import audit, demo, monitoring, orders, registry, uploads
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.backtests import current_champion
from stockwright.app.services.forecasting import ForecastFailedError, run_forecast
from stockwright.app.services.jobs import active_job, enqueue
from stockwright.app.services.members import lock_org
from stockwright.app.services.panel import json_safe

ROLLBACK_TEMPLATE = "model_rolled_back"


def request_cycle(db: Session, access: OrgAccess) -> Job:
    # Serialised on the organisation row (as backtest and forecast requests are): two simultaneous requests
    # must not both pass the "no active cycle" check and queue two cycles.
    lock_org(db, access.org_id)
    existing = active_job(db, access.org_id, "weekly_cycle")
    if existing is not None:
        return existing
    job = enqueue(db, "weekly_cycle", org_id=access.org_id, payload={}, created_by=access.user_id)
    audit.record(
        db,
        "cycle.requested",
        actor=access.actor,
        org_id=access.org_id,
        target_type="job",
        target_id=job.id,
    )
    return job


def _recipient_ids(db: Session, org_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(User.id)
            .join(Membership, Membership.user_id == User.id)
            .where(
                Membership.org_id == org_id,
                Membership.role.in_([Role.OWNER.value, Role.ADMIN.value]),
                User.deleted_at.is_(None),
            )
            .order_by(User.id)
        )
    )


def queue_rollback_notices(
    db: Session, org_id: uuid.UUID, *, rolled_back_id: uuid.UUID, check: dict[str, Any]
) -> int:
    """Queue one ``send_email`` job per owner and admin in the caller's (the rollback's) transaction.

    The worker composes each message at send time (services/emails.py) and re-checks that the recipient is
    still an owner or admin. Keys are per rolled-back version and user, so a retried cycle queues nothing
    twice. Returns how many notices were queued."""
    recipients = _recipient_ids(db, org_id)
    for user_id in recipients:
        enqueue(
            db,
            "send_email",
            org_id=org_id,
            payload={
                "template": ROLLBACK_TEMPLATE,
                "user_id": str(user_id),
                "org_id": str(org_id),
                "weeks": int(check["weeks"]),
                "covered": int(check["covered"]),
                "n": int(check["n"]),
                "coverage": float(check["coverage"]),
                "upper_bound": float(check["upper_bound"]),
            },
            idempotency_key=f"{ROLLBACK_TEMPLATE}:{rolled_back_id}:{user_id}",
        )
    return len(recipients)


def _check_and_rollback(
    database: Database, settings: Settings, org_id: uuid.UUID, now: datetime
) -> dict[str, Any]:
    with database.tenant_tx(org_id) as db:
        lock_org(db, org_id)  # same lock order as promotion and manual rollback: organisation, then champion
        champion = current_champion(db, org_id, lock=True)
        if champion is None:
            return {"checked": False, "reason": "no_champion"}
        check = monitoring.check_version(db, settings, org_id, champion.id)
        if check is None:
            return {
                "checked": False,
                "reason": "insufficient_observations",
                "model_version_id": str(champion.id),
            }
        outcome: dict[str, Any] = {
            "checked": True,
            "model_version_id": str(champion.id),
            **json_safe(asdict(check)),
        }
        if not check.breach:
            return outcome
        details = json_safe(asdict(check))
        audit.record(
            db,
            "monitoring.breach",
            actor=audit.SYSTEM,
            org_id=org_id,
            target_type="model_version",
            target_id=champion.id,
            details=details,
        )
        rolled = registry.rollback_champion(
            db, org_id, actor=audit.SYSTEM, reason="coverage_breach", now=now, details={"check": details}
        )
        outcome["rolled_back"] = rolled is not None
        if rolled is not None:
            outcome["restored_model_version_id"] = str(rolled[0].id)
            outcome["notified"] = queue_rollback_notices(
                db, org_id, rolled_back_id=rolled[1].id, check=details
            )
    return outcome


def run_cycle(
    database: Database, settings: Settings, org_id: uuid.UUID, *, job_id: uuid.UUID | None, now: datetime
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if settings.demo_allowed:
        with database.transaction() as db:
            dataset = demo.demo_dataset(db, org_id)
        if dataset is not None:
            result["demo"] = demo.advance_week(database, settings, org_id, now=now, job_id=job_id)
    result["demand"] = uploads.rebuild_demand(database, org_id, now=now)
    with database.tenant_tx(org_id) as db:
        result["scored_points"] = monitoring.score_forecasts(db, org_id)
    result["monitoring"] = _check_and_rollback(database, settings, org_id, now)

    with database.tenant_tx(org_id) as db:
        has_champion = current_champion(db, org_id) is not None
    if not has_champion:
        result["forecast"] = {"skipped": "no_champion"}
        return result
    try:
        forecast = run_forecast(database, settings, org_id, job_id=job_id)
    except ForecastFailedError as exc:
        result["forecast"] = {"error": str(exc)}
        return result
    result["forecast"] = forecast
    run_id = uuid.UUID(forecast["forecast_run_id"])
    with database.tenant_tx(org_id) as db:
        drafted = db.scalars(
            select(OrderProposal.id).where(
                OrderProposal.org_id == org_id,
                OrderProposal.forecast_run_id == run_id,
                OrderProposal.created_by.is_(None),
            )
        ).first()
        if drafted is not None:
            result["proposal_id"] = str(drafted)
            return result
        try:
            with db.begin_nested():
                proposal = orders.build_proposal(
                    db, settings, org_id, run_id=run_id, created_by=None, actor=audit.SYSTEM, now=now
                )
            result["proposal_id"] = str(proposal.id)
        except AppError as exc:
            result["proposal"] = {"error": exc.code}
    return result
