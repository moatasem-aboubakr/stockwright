"""Who is calling, and with what rights on an organisation (ARCHITECTURE §5.1)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from stockwright.app.models import ApiKey, Membership, Organization, Role, User, UserSession
from stockwright.app.services.audit import Actor


@dataclass(frozen=True, slots=True)
class Principal:
    """An authenticated caller: a signed-in user (session) or an API key."""

    user: User | None
    session: UserSession | None
    api_key: ApiKey | None
    ip: str | None

    @property
    def actor(self) -> Actor:
        return Actor(
            user_id=self.user.id if self.user else None,
            api_key_id=self.api_key.id if self.api_key else None,
            ip=self.ip,
        )


@dataclass(frozen=True, slots=True)
class OrgAccess:
    """A principal's access to one organisation. ``role`` is None for API keys, which act through scopes."""

    org_id: uuid.UUID
    role: Role | None
    principal: Principal

    @property
    def actor(self) -> Actor:
        return self.principal.actor

    @property
    def user_id(self) -> uuid.UUID | None:
        return self.principal.user.id if self.principal.user else None

    def has_role(self, minimum: Role) -> bool:
        return self.role is not None and self.role.at_least(minimum)


def membership_role(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> Role | None:
    """The user's role in a live (not deletion-pending) organisation, or None."""
    role = db.scalars(
        select(Membership.role)
        .join(Organization, Organization.id == Membership.org_id)
        .where(Membership.org_id == org_id, Membership.user_id == user_id, Organization.deleted_at.is_(None))
    ).one_or_none()
    return Role(role) if role is not None else None
