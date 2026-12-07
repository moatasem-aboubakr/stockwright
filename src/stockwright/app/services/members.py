"""Memberships and the role rules of ARCHITECTURE §5.1, including last-owner protection.

Every mutation first locks the organisation row, so concurrent demotions/removals are serialised and the
"at least one owner" invariant cannot be broken by a race between two owners.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from stockwright.app.errors import ConflictError, ForbiddenError, not_found
from stockwright.app.models import Membership, Organization, Role, User
from stockwright.app.services import audit
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.audit import AuditAction


def last_owner() -> ConflictError:
    return ConflictError(
        "last_owner", "An organisation must keep at least one owner; transfer ownership first."
    )


def owners_only() -> ForbiddenError:
    return ForbiddenError("forbidden", "Only an owner can grant, revoke or remove ownership.")


def lock_org(db: Session, org_id: uuid.UUID) -> None:
    db.execute(select(Organization.id).where(Organization.id == org_id).with_for_update())


def owner_count(db: Session, org_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(Membership)
            .where(Membership.org_id == org_id, Membership.role == Role.OWNER.value)
        )
        or 0
    )


def list_members(db: Session, org_id: uuid.UUID) -> list[tuple[Membership, User]]:
    return [
        (membership, user)
        for membership, user in db.execute(
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.org_id == org_id)
            .order_by(Membership.created_at)
        ).all()
    ]


def _membership(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> Membership:
    membership = db.get(Membership, (org_id, user_id))
    if membership is None:
        raise not_found("member")
    return membership


def change_role(db: Session, access: OrgAccess, target_user_id: uuid.UUID, new_role: Role) -> Membership:
    lock_org(db, access.org_id)
    membership = _membership(db, access.org_id, target_user_id)
    current = Role(membership.role)
    if current == new_role:
        return membership
    if Role.OWNER in (current, new_role) and access.role != Role.OWNER:
        raise owners_only()
    if current == Role.OWNER and owner_count(db, access.org_id) <= 1:
        raise last_owner()
    membership.role = new_role.value
    audit.record(
        db,
        AuditAction.MEMBER_ROLE_CHANGED,
        actor=access.actor,
        org_id=access.org_id,
        target_type="user",
        target_id=target_user_id,
        details={"from": current.value, "to": new_role.value},
    )
    return membership


def remove_member(db: Session, access: OrgAccess, target_user_id: uuid.UUID) -> None:
    lock_org(db, access.org_id)
    membership = _membership(db, access.org_id, target_user_id)
    role = Role(membership.role)
    leaving = target_user_id == access.user_id
    if not leaving and not access.has_role(Role.ADMIN):
        raise ForbiddenError("forbidden", "You do not have permission to remove members.")
    if role == Role.OWNER and not leaving and access.role != Role.OWNER:
        raise owners_only()
    if role == Role.OWNER and owner_count(db, access.org_id) <= 1:
        raise last_owner()
    db.delete(membership)
    audit.record(
        db,
        AuditAction.MEMBER_REMOVED,
        actor=access.actor,
        org_id=access.org_id,
        target_type="user",
        target_id=target_user_id,
        details={"role": role.value, "self": leaving},
    )
