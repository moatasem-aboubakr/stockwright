"""Opaque server-side sessions (ARCHITECTURE §7).

The browser holds a 256-bit random token in an HttpOnly cookie; the database holds its SHA-256. Sessions have
an idle expiry (sliding) and an absolute expiry (fixed at creation). A session created by a password-only
login for an MFA-enabled account is *pending*: it lives a few minutes and authorises only the MFA step.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session
from starlette.responses import Response

from stockwright.app.config import Settings
from stockwright.app.models import UserSession
from stockwright.app.security.csrf import csrf_digest, derive_csrf_token
from stockwright.app.security.tokens import new_token, sha256

# Sliding-expiry writes are throttled: a session row is touched at most once per minute.
_TOUCH_INTERVAL = timedelta(seconds=60)


@dataclass(frozen=True, slots=True)
class IssuedSession:
    row: UserSession
    token: str

    @property
    def csrf_token(self) -> str:
        return derive_csrf_token(self.token)


def _lifetimes(settings: Settings, now: datetime, *, mfa_satisfied: bool) -> tuple[datetime, datetime]:
    if not mfa_satisfied:
        pending = now + timedelta(minutes=settings.mfa_pending_minutes)
        return pending, pending
    absolute = now + timedelta(days=settings.session_absolute_days)
    idle = min(now + timedelta(hours=settings.session_idle_hours), absolute)
    return absolute, idle


def create_session(
    db: Session,
    settings: Settings,
    *,
    user_id: uuid.UUID,
    mfa_satisfied: bool,
    ip: str | None,
    user_agent: str | None,
    now: datetime,
) -> IssuedSession:
    token = new_token()
    expires_at, idle_expires_at = _lifetimes(settings, now, mfa_satisfied=mfa_satisfied)
    row = UserSession(
        user_id=user_id,
        token_hash=sha256(token),
        csrf_hash=csrf_digest(token),
        mfa_satisfied=mfa_satisfied,
        created_at=now,
        last_seen_at=now,
        expires_at=expires_at,
        idle_expires_at=idle_expires_at,
        ip=ip,
        user_agent=user_agent[:512] if user_agent else None,
    )
    db.add(row)
    db.flush()
    return IssuedSession(row=row, token=token)


def rotate_session(
    db: Session, settings: Settings, row: UserSession, *, now: datetime, mfa_satisfied: bool | None = None
) -> IssuedSession:
    """Replace the token (and so the CSRF token) of an existing session, defeating session fixation.

    Completing MFA upgrades a pending session: its lifetimes restart as a full session.
    """
    token = new_token()
    row.token_hash = sha256(token)
    row.csrf_hash = csrf_digest(token)
    if mfa_satisfied is not None and mfa_satisfied != row.mfa_satisfied:
        row.mfa_satisfied = mfa_satisfied
        row.expires_at, row.idle_expires_at = _lifetimes(settings, now, mfa_satisfied=mfa_satisfied)
    row.last_seen_at = now
    db.flush()
    return IssuedSession(row=row, token=token)


def resolve_session(db: Session, settings: Settings, token: str, *, now: datetime) -> UserSession | None:
    """Return the live session for ``token`` and extend its idle expiry, or None."""
    row = db.scalars(
        select(UserSession).where(
            UserSession.token_hash == sha256(token),
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
            UserSession.idle_expires_at > now,
        )
    ).one_or_none()
    if row is None:
        return None
    if row.mfa_satisfied and now - row.last_seen_at >= _TOUCH_INTERVAL:
        row.last_seen_at = now
        row.idle_expires_at = min(now + timedelta(hours=settings.session_idle_hours), row.expires_at)
        db.flush()
    return row


def revoke_session(db: Session, session_id: uuid.UUID, *, now: datetime) -> None:
    db.execute(
        update(UserSession)
        .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def revoke_user_sessions(
    db: Session, user_id: uuid.UUID, *, now: datetime, except_session_id: uuid.UUID | None = None
) -> int:
    statement = update(UserSession).where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
    if except_session_id is not None:
        statement = statement.where(UserSession.id != except_session_id)
    return len(db.execute(statement.values(revoked_at=now).returning(UserSession.id)).all())


def set_session_cookie(
    response: Response, settings: Settings, issued: IssuedSession, *, now: datetime
) -> None:
    max_age = max(1, int((issued.row.expires_at - now).total_seconds()))
    response.set_cookie(
        settings.session_cookie_name,
        issued.token,
        max_age=max_age,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        settings.session_cookie_name, path="/", secure=settings.cookie_secure, httponly=True, samesite="lax"
    )
