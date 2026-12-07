"""Organisation API keys: issue (secret shown once), list, revoke, authenticate."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from stockwright.app.errors import not_found
from stockwright.app.models import ApiKey, ApiKeyScope, Organization
from stockwright.app.security.api_keys import generate_api_key, parse_api_key
from stockwright.app.security.tokens import digest_matches
from stockwright.app.services import audit
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.audit import AuditAction
from stockwright.app.services.billing import Entitlement, check_entitlement
from stockwright.app.services.members import lock_org

_LAST_USED_RESOLUTION = timedelta(minutes=1)
_PREFIX_ATTEMPTS = 3


def create_key(
    db: Session, access: OrgAccess, *, name: str, scopes: list[ApiKeyScope], now: datetime
) -> tuple[ApiKey, str]:
    """Returns the row and the plaintext key, which is never retrievable again."""
    lock_org(db, access.org_id)
    check_entitlement(db, access.org_id, Entitlement.API_KEYS, now=now)
    attempts = 0
    while True:
        attempts += 1
        generated = generate_api_key()
        row = ApiKey(
            org_id=access.org_id,
            name=name.strip(),
            prefix=generated.prefix,
            key_hash=generated.secret_hash,
            scopes=sorted({scope.value for scope in scopes}),
            created_by=access.user_id,
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
            break
        except IntegrityError:
            # 36^8 prefixes make a collision vanishingly rare; retry with a fresh key.
            if attempts >= _PREFIX_ATTEMPTS:
                raise
    audit.record(
        db,
        AuditAction.API_KEY_CREATED,
        actor=access.actor,
        org_id=access.org_id,
        target_type="api_key",
        target_id=row.id,
        details={"prefix": row.prefix, "scopes": row.scopes},
    )
    return row, generated.plaintext


def list_keys(db: Session, org_id: uuid.UUID) -> list[ApiKey]:
    return list(db.scalars(select(ApiKey).where(ApiKey.org_id == org_id).order_by(ApiKey.created_at.desc())))


def revoke_key(db: Session, access: OrgAccess, key_id: uuid.UUID, *, now: datetime) -> None:
    key = db.scalars(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.org_id == access.org_id).with_for_update()
    ).one_or_none()
    if key is None:
        raise not_found("api_key")
    if key.revoked_at is None:
        key.revoked_at = now
        audit.record(
            db,
            AuditAction.API_KEY_REVOKED,
            actor=access.actor,
            org_id=access.org_id,
            target_type="api_key",
            target_id=key.id,
            details={"prefix": key.prefix},
        )


def authenticate(db: Session, raw_key: str, *, now: datetime) -> ApiKey | None:
    parsed = parse_api_key(raw_key)
    if parsed is None:
        return None
    key = db.scalars(
        select(ApiKey)
        .join(Organization, Organization.id == ApiKey.org_id)
        .where(ApiKey.prefix == parsed.prefix, ApiKey.revoked_at.is_(None), Organization.deleted_at.is_(None))
    ).one_or_none()
    if key is None or not digest_matches(parsed.secret, key.key_hash):
        return None
    if key.last_used_at is None or now - key.last_used_at >= _LAST_USED_RESOLUTION:
        key.last_used_at = now
    return key
