"""Invitations: one-time ``invite`` tokens bound to an e-mail address and a role."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.errors import ConflictError, ForbiddenError, not_found
from stockwright.app.models import Membership, OneTimeToken, Organization, Role, TokenPurpose, User
from stockwright.app.security.tokens import new_token, sha256
from stockwright.app.services import audit, notifications
from stockwright.app.services.access import OrgAccess, Principal
from stockwright.app.services.audit import AuditAction
from stockwright.app.services.auth import invalid_token
from stockwright.app.services.billing import Entitlement, check_entitlement
from stockwright.app.services.members import lock_org


def create_invitation(
    db: Session, settings: Settings, access: OrgAccess, *, email: str, role: Role, now: datetime
) -> OneTimeToken:
    if role == Role.OWNER and access.role != Role.OWNER:
        raise ForbiddenError("forbidden", "Only an owner can invite another owner.")
    lock_org(db, access.org_id)
    address = email.strip()
    already_member = db.scalars(
        select(Membership.user_id)
        .join(User, User.id == Membership.user_id)
        .where(Membership.org_id == access.org_id, User.email == address)
    ).one_or_none()
    if already_member is not None:
        raise ConflictError("already_member", "This person is already a member.")
    # A new invitation for the same address replaces the pending one.
    db.execute(
        delete(OneTimeToken).where(
            OneTimeToken.org_id == access.org_id,
            OneTimeToken.purpose == TokenPurpose.INVITE.value,
            OneTimeToken.email == address,
            OneTimeToken.used_at.is_(None),
        )
    )
    check_entitlement(db, access.org_id, Entitlement.MEMBERS, now=now)
    invitation = OneTimeToken(
        purpose=TokenPurpose.INVITE.value,
        # Unusable placeholder digest: the deliverable token is minted when the e-mail is composed.
        token_hash=sha256(new_token()),
        expires_at=now + timedelta(days=settings.invitation_token_days),
        org_id=access.org_id,
        role=role.value,
        email=address,
        created_by=access.user_id,
    )
    db.add(invitation)
    db.flush()
    notifications.queue_email(db, "invitation", invitation_id=str(invitation.id))
    audit.record(
        db,
        AuditAction.INVITATION_CREATED,
        actor=access.actor,
        org_id=access.org_id,
        target_type="invitation",
        target_id=invitation.id,
        details={"role": role.value},
    )
    return invitation


def list_pending(db: Session, org_id: uuid.UUID, *, now: datetime) -> list[OneTimeToken]:
    return list(
        db.scalars(
            select(OneTimeToken)
            .where(
                OneTimeToken.org_id == org_id,
                OneTimeToken.purpose == TokenPurpose.INVITE.value,
                OneTimeToken.used_at.is_(None),
                OneTimeToken.expires_at > now,
            )
            .order_by(OneTimeToken.created_at.desc())
        )
    )


def revoke_invitation(db: Session, access: OrgAccess, invitation_id: uuid.UUID) -> None:
    deleted = db.execute(
        delete(OneTimeToken)
        .where(
            OneTimeToken.id == invitation_id,
            OneTimeToken.org_id == access.org_id,
            OneTimeToken.purpose == TokenPurpose.INVITE.value,
            OneTimeToken.used_at.is_(None),
        )
        .returning(OneTimeToken.id)
    ).first()
    if deleted is None:
        raise not_found("invitation")
    audit.record(
        db,
        AuditAction.INVITATION_REVOKED,
        actor=access.actor,
        org_id=access.org_id,
        target_type="invitation",
        target_id=invitation_id,
    )


def _creator_may_still_grant(
    db: Session, org_id: uuid.UUID, created_by: uuid.UUID | None, role: Role
) -> bool:
    if created_by is None:
        return False
    membership = db.get(Membership, (org_id, created_by))
    if membership is None:
        return False
    return Role(membership.role).at_least(Role.OWNER if role == Role.OWNER else Role.ADMIN)


def accept_invitation(db: Session, principal: Principal, *, token: str, now: datetime) -> Organization:
    user = principal.user
    if user is None:
        raise ForbiddenError("session_required", "Sign in to accept an invitation.")
    invitation = db.scalars(
        select(OneTimeToken)
        .where(
            OneTimeToken.token_hash == sha256(token),
            OneTimeToken.purpose == TokenPurpose.INVITE.value,
            OneTimeToken.used_at.is_(None),
            OneTimeToken.expires_at > now,
        )
        .with_for_update()
    ).one_or_none()
    if invitation is None or invitation.org_id is None or invitation.role is None or invitation.email is None:
        raise invalid_token()
    org = db.get(Organization, invitation.org_id)
    if org is None or org.deleted_at is not None:
        raise invalid_token()
    if invitation.email.casefold() != user.email.casefold():
        raise ForbiddenError(
            "invitation_email_mismatch", "This invitation was sent to a different e-mail address."
        )
    lock_org(db, org.id)
    # The creator's authority is re-checked under the org lock: an invitation must not outlive the
    # inviter's right to grant its role (removal, demotion or account deletion revokes it).
    if not _creator_may_still_grant(db, org.id, invitation.created_by, Role(invitation.role)):
        raise invalid_token()
    invitation.used_at = now
    if db.get(Membership, (org.id, user.id)) is None:
        db.add(Membership(org_id=org.id, user_id=user.id, role=invitation.role))
        audit.record(
            db,
            AuditAction.MEMBER_JOINED,
            actor=principal.actor,
            org_id=org.id,
            target_type="user",
            target_id=user.id,
            details={"role": invitation.role, "invitation_id": str(invitation.id)},
        )
    return org
