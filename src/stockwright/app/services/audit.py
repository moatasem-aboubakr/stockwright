"""Append-only audit trail of security-relevant actions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from stockwright.app.models import AuditLog


class AuditAction(StrEnum):
    USER_REGISTERED = "user.registered"
    EMAIL_VERIFIED = "user.email_verified"
    LOGIN_SUCCEEDED = "auth.login_succeeded"
    LOGIN_MFA_PENDING = "auth.login_mfa_pending"
    LOGIN_FAILED = "auth.login_failed"
    ACCOUNT_LOCKED = "auth.account_locked"
    MFA_FAILED = "auth.mfa_failed"
    LOGOUT = "auth.logout"
    SESSION_REVOKED = "auth.session_revoked"
    PASSWORD_CHANGED = "auth.password_changed"  # noqa: S105 - an audit action name, not a secret
    PASSWORD_RESET = "auth.password_reset"  # noqa: S105 - an audit action name, not a secret
    MFA_ENABLED = "auth.mfa_enabled"
    MFA_DISABLED = "auth.mfa_disabled"
    RECOVERY_CODES_REGENERATED = "auth.recovery_codes_regenerated"
    RECOVERY_CODE_USED = "auth.recovery_code_used"
    ACCOUNT_DELETED = "user.account_deleted"
    ORG_CREATED = "org.created"
    ORG_UPDATED = "org.updated"
    ORG_DELETION_REQUESTED = "org.deletion_requested"
    ORG_DELETED = "org.deleted"
    MEMBER_JOINED = "member.joined"
    MEMBER_ROLE_CHANGED = "member.role_changed"
    MEMBER_REMOVED = "member.removed"
    INVITATION_CREATED = "invitation.created"
    INVITATION_REVOKED = "invitation.revoked"
    API_KEY_CREATED = "api_key.created"
    API_KEY_REVOKED = "api_key.revoked"
    EXPORT_REQUESTED = "export.requested"
    EXPORT_DOWNLOADED = "export.downloaded"
    BILLING_CHECKOUT_STARTED = "billing.checkout_started"
    BILLING_PORTAL_OPENED = "billing.portal_opened"
    SUBSCRIPTION_CHANGED = "billing.subscription_changed"


@dataclass(frozen=True, slots=True)
class Actor:
    """Who performed an action: a user, an API key, or the system (both None)."""

    user_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None
    ip: str | None = None


SYSTEM = Actor()


def record(
    db: Session,
    action: str,
    *,
    actor: Actor,
    org_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: object | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditLog(
            org_id=org_id,
            actor_user_id=actor.user_id,
            actor_api_key_id=actor.api_key_id,
            action=str(action),
            target_type=target_type,
            target_id=None if target_id is None else str(target_id),
            ip=actor.ip,
            details=details or {},
        )
    )


def list_for_org(db: Session, org_id: uuid.UUID, *, before_id: int | None, limit: int) -> list[AuditLog]:
    """Newest first; ``before_id`` is the keyset cursor from the previous page."""
    query = select(AuditLog).where(AuditLog.org_id == org_id)
    if before_id is not None:
        query = query.where(AuditLog.id < before_id)
    return list(db.scalars(query.order_by(AuditLog.id.desc()).limit(limit)))
