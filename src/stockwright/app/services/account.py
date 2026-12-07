"""Self-service account management: active sessions and account deletion."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from stockwright.app.context import Platform
from stockwright.app.errors import BadRequestError, ConflictError, not_found
from stockwright.app.models import (
    Membership,
    MfaRecoveryCode,
    OneTimeToken,
    Organization,
    Role,
    User,
    UserSession,
)
from stockwright.app.security import sessions
from stockwright.app.security.tokens import new_token
from stockwright.app.services import audit, mfa, retention
from stockwright.app.services.audit import Actor, AuditAction
from stockwright.app.services.members import lock_org, owner_count
from stockwright.app.services.orgs import schedule_deletion


def list_sessions(db: Session, user_id: uuid.UUID, *, now: datetime) -> list[UserSession]:
    return list(
        db.scalars(
            select(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > now,
                UserSession.idle_expires_at > now,
            )
            .order_by(UserSession.last_seen_at.desc())
        )
    )


def revoke_own_session(
    db: Session, user_id: uuid.UUID, session_id: uuid.UUID, *, actor: Actor, now: datetime
) -> None:
    row = db.scalars(
        select(UserSession).where(
            UserSession.id == session_id, UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
        )
    ).one_or_none()
    if row is None:
        raise not_found("session")
    sessions.revoke_session(db, row.id, now=now)
    audit.record(db, AuditAction.SESSION_REVOKED, actor=actor, target_type="session", target_id=row.id)


def delete_account(
    db: Session,
    platform: Platform,
    user: User,
    *,
    password: str,
    code: str | None,
    recovery_code: str | None,
    actor: Actor,
    now: datetime,
) -> list[uuid.UUID]:
    """Erase the user's personal data and leave a tombstone row (``deleted_at``) so references stay valid.

    Organisations where the user is the only member are scheduled for deletion; organisations where the user
    is the sole owner alongside other members block the deletion until ownership is transferred. Returns the
    ids of organisations scheduled for deletion.
    """
    mfa.limit_reauthentication(platform, user, password=True, second_factor=user.mfa_enabled_at is not None)
    if not platform.passwords.verify(user.password_hash, password):
        raise BadRequestError("invalid_password", "The password is incorrect.")
    if (
        user.mfa_enabled_at is not None
        and mfa.verify_second_factor(
            db, platform.settings, user, code=code, recovery_code=recovery_code, now=now
        )
        is None
    ):
        raise mfa.invalid_code()

    memberships = list(db.scalars(select(Membership).where(Membership.user_id == user.id)))
    blocking: list[str] = []
    solo_orgs: list[Organization] = []
    for membership in sorted(memberships, key=lambda m: m.org_id):
        lock_org(db, membership.org_id)
        org = db.get_one(Organization, membership.org_id)
        if org.deleted_at is not None:
            continue
        member_count = db.scalar(
            select(func.count()).select_from(Membership).where(Membership.org_id == org.id)
        )
        if member_count == 1:
            solo_orgs.append(org)
        elif membership.role == Role.OWNER.value and owner_count(db, org.id) == 1:
            blocking.append(str(org.id))
    if blocking:
        raise ConflictError(
            "ownership_transfer_required",
            "Transfer ownership of your organisations before deleting your account.",
            details={"org_ids": blocking},
        )

    scheduled = [
        schedule_deletion(db, org, actor=actor, now=now, reason="account_deleted") for org in solo_orgs
    ]
    db.execute(delete(Membership).where(Membership.user_id == user.id))
    db.execute(delete(OneTimeToken).where(OneTimeToken.user_id == user.id))
    db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id))
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    retention.forget_user_email_jobs(db, user_id=user.id, email=user.email, now=now)
    user.email = f"deleted-{user.id}@deleted.invalid"
    user.display_name = "Deleted user"
    user.password_hash = platform.passwords.hash(new_token())
    user.mfa_secret_enc = None
    user.mfa_enabled_at = None
    user.mfa_last_step = None
    user.deleted_at = now
    audit.record(
        db,
        AuditAction.ACCOUNT_DELETED,
        actor=actor,
        target_type="user",
        target_id=user.id,
        details={"orgs_scheduled_for_deletion": [str(o.id) for o in solo_orgs]},
    )
    return [uuid.UUID(job.payload["org_id"]) for job in scheduled]
