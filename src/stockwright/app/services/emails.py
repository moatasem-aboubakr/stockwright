"""Compose transactional e-mails for ``send_email`` jobs, minting link tokens at send time.

Returning None means "nothing to send" (e.g. a password reset for an address with no account); that is the
normal outcome that keeps the API's answer independent of account existence.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from stockwright.app import email
from stockwright.app.config import Settings
from stockwright.app.email import EmailMessage
from stockwright.app.models import Membership, OneTimeToken, Organization, Role, TokenPurpose, User
from stockwright.app.security.tokens import new_token, sha256
from stockwright.app.services.auth import find_active_user
from stockwright.app.worker.registry import PermanentJobError

# Anything shaped like an e-mail address (SMTP replies and SQL parameters echo recipients).
# The lookbehind lets a match start only at the beginning of a run of address characters. Without it the
# engine retried every position of a long run that holds no "@" and rescanned to the run's end, which is
# quadratic in the run's length (SEC-09); the matches are the same, since the leftmost one starts there
# anyway.
_ADDRESS = re.compile(r"(?<![^\s@<>()\"',;])[^\s@<>()\"',;]+@[^\s@<>()\"',;]+")


class UnknownTemplateError(ValueError):
    pass


class EmailJobError(Exception):
    """A send_email failure whose message had recipient addresses removed (retried like any failure)."""


class PermanentEmailJobError(PermanentJobError):
    """A permanent send_email failure whose message had recipient addresses removed."""


def redact_addresses(text: str) -> str:
    return _ADDRESS.sub("[address]", text)


@contextmanager
def addresses_redacted_from_errors() -> Iterator[None]:
    """Re-raise failures without recipient addresses, so job errors and logs never carry them.

    The original exception is suppressed (``from None``) because tracebacks print the chained message too.
    Retryability is preserved: permanent failures stay permanent.
    """
    try:
        yield
    except Exception as exc:
        described = f"{type(exc).__name__}: {exc}"
        redacted = redact_addresses(described)
        if redacted == described:
            raise
        replacement = PermanentEmailJobError if isinstance(exc, PermanentJobError) else EmailJobError
        raise replacement(redacted) from None


def _issue_user_token(
    db: Session, user: User, purpose: TokenPurpose, lifetime: timedelta, now: datetime
) -> str:
    # Only the newest link of each kind works.
    db.execute(
        update(OneTimeToken)
        .where(
            OneTimeToken.user_id == user.id,
            OneTimeToken.purpose == purpose.value,
            OneTimeToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    token = new_token()
    db.add(
        OneTimeToken(
            user_id=user.id, purpose=purpose.value, token_hash=sha256(token), expires_at=now + lifetime
        )
    )
    db.flush()
    return token


def _active_user(db: Session, user_id: str) -> User | None:
    user = db.get(User, uuid.UUID(user_id))
    return user if user is not None and user.deleted_at is None else None


def _verification(db: Session, settings: Settings, user: User | None, now: datetime) -> EmailMessage | None:
    if user is None or user.email_verified_at is not None:
        return None
    token = _issue_user_token(
        db, user, TokenPurpose.VERIFY_EMAIL, timedelta(hours=settings.verify_email_token_hours), now
    )
    link = email.app_link(settings, "/verify-email", token=token)
    return email.verify_email_message(user.email, link, settings.verify_email_token_hours)


def _password_reset(db: Session, settings: Settings, user: User | None, now: datetime) -> EmailMessage | None:
    if user is None:
        return None
    token = _issue_user_token(
        db, user, TokenPurpose.RESET_PASSWORD, timedelta(minutes=settings.reset_password_token_minutes), now
    )
    link = email.app_link(settings, "/reset-password", token=token)
    return email.password_reset_message(user.email, link, settings.reset_password_token_minutes)


def _invitation(db: Session, settings: Settings, invitation_id: str, now: datetime) -> EmailMessage | None:
    invite = db.scalars(
        select(OneTimeToken)
        .where(
            OneTimeToken.id == uuid.UUID(invitation_id),
            OneTimeToken.purpose == TokenPurpose.INVITE.value,
            OneTimeToken.used_at.is_(None),
            OneTimeToken.expires_at > now,
        )
        .with_for_update()
    ).one_or_none()
    if invite is None or invite.org_id is None or invite.email is None or invite.role is None:
        return None
    org = db.get(Organization, invite.org_id)
    if org is None or org.deleted_at is not None:
        return None
    inviter = db.get(User, invite.created_by) if invite.created_by else None
    # The invitation row was created with an unusable digest; the real token exists only in this e-mail.
    token = new_token()
    invite.token_hash = sha256(token)
    db.flush()
    link = email.app_link(settings, "/invitations/accept", token=token)
    return email.invitation_message(
        invite.email,
        org_name=org.name,
        inviter=inviter.display_name if inviter and inviter.deleted_at is None else "A Stockwright user",
        role=invite.role,
        link=link,
        days=settings.invitation_token_days,
    )


def _verify_email(
    db: Session, settings: Settings, payload: dict[str, Any], now: datetime
) -> EmailMessage | None:
    return _verification(db, settings, _active_user(db, payload["user_id"]), now)


def _verify_email_resend(
    db: Session, settings: Settings, payload: dict[str, Any], now: datetime
) -> EmailMessage | None:
    return _verification(db, settings, find_active_user(db, payload["email"]), now)


def _reset(db: Session, settings: Settings, payload: dict[str, Any], now: datetime) -> EmailMessage | None:
    return _password_reset(db, settings, find_active_user(db, payload["email"]), now)


def _account_exists(
    db: Session, settings: Settings, payload: dict[str, Any], now: datetime
) -> EmailMessage | None:
    user = find_active_user(db, payload["email"])
    if user is None:
        return None
    return email.account_exists_message(
        user.email, email.app_link(settings, "/sign-in"), email.app_link(settings, "/forgot-password")
    )


def _invite(db: Session, settings: Settings, payload: dict[str, Any], now: datetime) -> EmailMessage | None:
    return _invitation(db, settings, payload["invitation_id"], now)


def _security_notice(
    db: Session, settings: Settings, payload: dict[str, Any], now: datetime
) -> EmailMessage | None:
    user = _active_user(db, payload["user_id"])
    if user is None:
        return None
    return email.security_notice_message(
        user.email, str(payload["event"]), email.app_link(settings, "/settings/security")
    )


def _model_rolled_back(
    db: Session, settings: Settings, payload: dict[str, Any], now: datetime
) -> EmailMessage | None:
    """Automatic rollback notice (queued by services/cycles.py in the rollback's transaction). Sent only if
    the recipient is still an active owner or admin of a live organisation."""
    user = _active_user(db, payload["user_id"])
    org = db.get(Organization, uuid.UUID(payload["org_id"]))
    if user is None or org is None or org.deleted_at is not None:
        return None
    role = db.scalars(
        select(Membership.role).where(Membership.org_id == org.id, Membership.user_id == user.id)
    ).one_or_none()
    if role not in (Role.OWNER.value, Role.ADMIN.value):
        return None
    link = email.app_link(settings, f"/orgs/{org.id}/models")
    body = (
        f"Stockwright rolled back the forecasting model of {org.name}.\n\n"
        f"Live 80 % interval coverage over the last {int(payload['weeks'])} weeks was "
        f"{float(payload['coverage']):.1%} ({int(payload['covered'])} of {int(payload['n'])} SKU-weeks); its "
        f"upper confidence bound {float(payload['upper_bound']):.1%} is below the 80 % target. The previous "
        "champion is forecasting again.\n\n"
        f"Review the evidence: {link}\n"
    )
    return EmailMessage(to=user.email, subject=f"Model rolled back for {org.name}", body=body)


_Composer = Callable[[Session, Settings, dict[str, Any], datetime], EmailMessage | None]
_TEMPLATES: dict[str, _Composer] = {
    "verify_email": _verify_email,
    "verify_email_resend": _verify_email_resend,
    "password_reset": _reset,
    "account_exists": _account_exists,
    "invitation": _invite,
    "security_notice": _security_notice,
    "model_rolled_back": _model_rolled_back,
}


def compose(
    db: Session, settings: Settings, payload: dict[str, Any], *, now: datetime
) -> EmailMessage | None:
    template = payload.get("template")
    composer = _TEMPLATES.get(template) if isinstance(template, str) else None
    if composer is None:
        raise UnknownTemplateError(f"unknown e-mail template {template!r}")
    return composer(db, settings, payload, now)
