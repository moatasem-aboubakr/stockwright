"""Organisations: creation, listing, renaming and deletion requests."""

from __future__ import annotations

import re
import secrets
import unicodedata
import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from stockwright.app.context import Platform
from stockwright.app.errors import BadRequestError, ForbiddenError, not_found
from stockwright.app.models import ApiKey, Job, Membership, Organization, Plan, Role, Subscription, User
from stockwright.app.services import audit, mfa
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.audit import Actor, AuditAction
from stockwright.app.services.jobs import enqueue

_SLUG_MAX = 40


def slugify(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:_SLUG_MAX].strip("-")
    return slug or "org"


def create_org(db: Session, user: User, name: str, *, actor: Actor) -> Organization:
    if user.email_verified_at is None:
        raise ForbiddenError("email_not_verified", "Confirm your e-mail address first.")
    base = slugify(name)
    org_id: uuid.UUID | None = None
    candidate = base
    for _ in range(5):
        org_id = db.execute(
            insert(Organization)
            .values(name=name.strip(), slug=candidate, plan=Plan.FREE.value)
            .on_conflict_do_nothing(index_elements=["slug"])
            .returning(Organization.id)
        ).scalar_one_or_none()
        if org_id is not None:
            break
        candidate = f"{base}-{secrets.token_hex(3)}"
    if org_id is None:
        raise BadRequestError(
            "slug_unavailable", "Could not allocate a unique address for this organisation name."
        )
    db.add(Membership(org_id=org_id, user_id=user.id, role=Role.OWNER.value))
    db.add(Subscription(org_id=org_id, plan=Plan.FREE.value))
    audit.record(
        db,
        AuditAction.ORG_CREATED,
        actor=actor,
        org_id=org_id,
        target_type="organization",
        target_id=org_id,
        details={"slug": candidate},
    )
    db.flush()
    return db.get_one(Organization, org_id)


def list_user_orgs(db: Session, user_id: uuid.UUID) -> list[tuple[Organization, Role]]:
    rows = db.execute(
        select(Organization, Membership.role)
        .join(Membership, Membership.org_id == Organization.id)
        .where(Membership.user_id == user_id, Organization.deleted_at.is_(None))
        .order_by(Organization.name)
    ).all()
    return [(org, Role(role)) for org, role in rows]


def get_live_org(db: Session, org_id: uuid.UUID) -> Organization:
    org = db.get(Organization, org_id)
    if org is None or org.deleted_at is not None:
        raise not_found("org")
    return org


def rename_org(db: Session, access: OrgAccess, name: str) -> Organization:
    org = get_live_org(db, access.org_id)
    previous = org.name
    org.name = name.strip()
    audit.record(
        db,
        AuditAction.ORG_UPDATED,
        actor=access.actor,
        org_id=org.id,
        target_type="organization",
        target_id=org.id,
        details={"name": {"from": previous, "to": org.name}},
    )
    return org


def request_deletion(
    db: Session,
    platform: Platform,
    access: OrgAccess,
    *,
    confirm_slug: str,
    password: str,
    code: str | None,
    recovery_code: str | None,
    now: datetime,
) -> Job:
    """Hide the organisation immediately and enqueue the cascade (``delete_org`` job).

    The slug only guards against mistakes (any member can read it), so the owner must also re-enter the
    password and, with MFA on, a second factor: a stolen session alone cannot wipe the tenant.
    """
    org = db.get(Organization, access.org_id, with_for_update=True)
    if org is None or org.deleted_at is not None:
        raise not_found("org")
    if confirm_slug != org.slug:
        raise BadRequestError("confirmation_mismatch", "Type the organisation's address to confirm deletion.")
    user = access.principal.user
    if user is None:
        raise ForbiddenError("session_required", "Only a signed-in owner can delete the organisation.")
    mfa.reauthenticate(db, platform, user, password=password, code=code, recovery_code=recovery_code, now=now)
    return schedule_deletion(db, org, actor=access.actor, now=now, reason="owner_request")


def schedule_deletion(db: Session, org: Organization, *, actor: Actor, now: datetime, reason: str) -> Job:
    org.deleted_at = now
    db.execute(
        update(ApiKey).where(ApiKey.org_id == org.id, ApiKey.revoked_at.is_(None)).values(revoked_at=now)
    )
    # The job row is not tied to the organisation (org_id NULL) so it survives the cascade it performs.
    job = enqueue(db, "delete_org", org_id=None, payload={"org_id": str(org.id)}, created_by=actor.user_id)
    audit.record(
        db,
        AuditAction.ORG_DELETION_REQUESTED,
        actor=actor,
        org_id=org.id,
        target_type="organization",
        target_id=org.id,
        details={"job_id": str(job.id), "reason": reason},
    )
    return job
