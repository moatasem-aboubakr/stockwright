"""TOTP multi-factor authentication: enrolment, verification with replay protection, recovery codes."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import delete, or_, update
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.errors import BadRequestError, ConflictError
from stockwright.app.models import MfaRecoveryCode, User, UserSession
from stockwright.app.security import crypto, sessions, totp
from stockwright.app.security.sessions import IssuedSession
from stockwright.app.security.tokens import sha256
from stockwright.app.services import audit, notifications
from stockwright.app.services.audit import Actor, AuditAction

SecondFactor = Literal["totp", "recovery_code"]

logger = logging.getLogger(__name__)


def _associated_data(user: User) -> bytes:
    return b"stockwright/mfa-secret/v1:" + user.id.bytes


def _secret(settings: Settings, user: User) -> bytes:
    if user.mfa_secret_enc is None:
        raise ConflictError("mfa_not_set_up", "Start MFA setup first.")
    return crypto.decrypt(settings.encryption_key, user.mfa_secret_enc, _associated_data(user))


@dataclass(frozen=True, slots=True)
class Enrolment:
    secret: str
    otpauth_uri: str


def begin_setup(db: Session, settings: Settings, user: User) -> Enrolment:
    if user.mfa_enabled_at is not None:
        raise ConflictError("mfa_already_enabled", "MFA is already enabled.")
    secret = totp.generate_secret()
    user.mfa_secret_enc = crypto.encrypt(settings.encryption_key, secret, _associated_data(user))
    user.mfa_last_step = None
    db.flush()
    return Enrolment(secret=totp.secret_base32(secret), otpauth_uri=totp.provisioning_uri(secret, user.email))


def verify_totp(db: Session, settings: Settings, user: User, code: str, *, now: datetime) -> bool:
    try:
        secret = _secret(settings, user)
    except crypto.DecryptionError:
        # Typically SECRET_ENCRYPTION_KEY changed (there is no dual-key decryption). No code can match, so the
        # attempt is refused like a wrong code; the user signs in with a recovery code (RUNBOOK §4).
        logger.warning("mfa secret could not be decrypted", extra={"user_id": str(user.id)})
        return False
    step = totp.matching_step(secret, code, now.timestamp(), user.mfa_last_step)
    if step is None:
        return False
    # Conditional update: of two concurrent requests presenting the same code, only one advances the step.
    claimed = db.execute(
        update(User)
        .where(User.id == user.id, or_(User.mfa_last_step.is_(None), User.mfa_last_step < step))
        .values(mfa_last_step=step)
        .returning(User.id)
    ).first()
    if claimed is None:
        return False
    user.mfa_last_step = step
    return True


def use_recovery_code(db: Session, user: User, code: str, *, now: datetime) -> bool:
    used = db.execute(
        update(MfaRecoveryCode)
        .where(
            MfaRecoveryCode.user_id == user.id,
            MfaRecoveryCode.code_hash == sha256(totp.normalise_recovery_code(code)),
            MfaRecoveryCode.used_at.is_(None),
        )
        .values(used_at=now)
        .returning(MfaRecoveryCode.id)
    ).first()
    return used is not None


def verify_second_factor(
    db: Session, settings: Settings, user: User, *, code: str | None, recovery_code: str | None, now: datetime
) -> SecondFactor | None:
    if user.mfa_enabled_at is None:
        return None
    if code:
        return "totp" if verify_totp(db, settings, user, code, now=now) else None
    if recovery_code:
        return "recovery_code" if use_recovery_code(db, user, recovery_code, now=now) else None
    return None


def _replace_recovery_codes(db: Session, user: User) -> list[str]:
    db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id))
    codes = totp.generate_recovery_codes()
    db.add_all(
        MfaRecoveryCode(user_id=user.id, code_hash=sha256(totp.normalise_recovery_code(c))) for c in codes
    )
    db.flush()
    return codes


def invalid_code() -> BadRequestError:
    return BadRequestError("invalid_mfa_code", "The authentication code is not valid.")


def limit_reauthentication(platform: Platform, user: User, *, password: bool, second_factor: bool) -> None:
    """Spend from the sign-in buckets before a signed-in user's password or second factor is checked again.

    Without this, a stolen session could brute-force a 6-digit code (and so regenerate recovery codes or
    disable MFA) or guess the password through these endpoints at request speed.
    """
    settings = platform.settings
    if second_factor:
        platform.limiter.enforce("mfa_user", str(user.id), settings.rate_limit_mfa_session)
    if password:
        platform.limiter.enforce("login_account", user.email, settings.rate_limit_login_account)


def reauthenticate(
    db: Session,
    platform: Platform,
    user: User,
    *,
    password: str,
    code: str | None,
    recovery_code: str | None,
    now: datetime,
) -> None:
    """Re-check the signed-in user's password, and second factor when MFA is on, before a destructive action.

    A session cookie alone is not enough for actions that cannot be undone (deleting the account or an
    organisation): whoever holds a stolen session must still know the password and, with MFA, a fresh code.
    """
    mfa_on = user.mfa_enabled_at is not None
    limit_reauthentication(platform, user, password=True, second_factor=mfa_on)
    if not platform.passwords.verify(user.password_hash, password):
        raise BadRequestError("invalid_password", "The password is incorrect.")
    if (
        mfa_on
        and verify_second_factor(db, platform.settings, user, code=code, recovery_code=recovery_code, now=now)
        is None
    ):
        raise invalid_code()


@dataclass(frozen=True, slots=True)
class Enabled:
    recovery_codes: list[str]
    session: IssuedSession


def enable(
    db: Session,
    platform: Platform,
    user: User,
    session_row: UserSession,
    *,
    password: str,
    code: str,
    actor: Actor,
    now: datetime,
) -> Enabled:
    """Confirm enrolment with the current password and a first code; returns the recovery codes (shown once).

    The password check stops the holder of a stolen session from enrolling their own authenticator and so
    locking the owner out. Every other session of the user is revoked and the current one rotated, as for a
    password change, so a session taken before MFA was turned on does not outlive it.
    """
    if user.mfa_enabled_at is not None:
        raise ConflictError("mfa_already_enabled", "MFA is already enabled.")
    limit_reauthentication(platform, user, password=True, second_factor=True)
    if not platform.passwords.verify(user.password_hash, password):
        raise BadRequestError("invalid_password", "The password is incorrect.")
    if not verify_totp(db, platform.settings, user, code, now=now):
        raise invalid_code()
    user.mfa_enabled_at = now
    codes = _replace_recovery_codes(db, user)
    revoked = sessions.revoke_user_sessions(db, user.id, now=now, except_session_id=session_row.id)
    issued = sessions.rotate_session(db, platform.settings, session_row, now=now)
    audit.record(
        db,
        AuditAction.MFA_ENABLED,
        actor=actor,
        target_type="user",
        target_id=user.id,
        details={"other_sessions_revoked": revoked},
    )
    notifications.security_notice(db, user.id, "two-factor authentication enabled")
    return Enabled(recovery_codes=codes, session=issued)


def disable(
    db: Session,
    platform: Platform,
    user: User,
    *,
    password: str,
    code: str | None,
    recovery_code: str | None,
    actor: Actor,
    now: datetime,
) -> None:
    if user.mfa_enabled_at is None:
        raise ConflictError("mfa_not_enabled", "MFA is not enabled.")
    limit_reauthentication(platform, user, password=True, second_factor=True)
    if not platform.passwords.verify(user.password_hash, password):
        raise BadRequestError("invalid_password", "The password is incorrect.")
    if (
        verify_second_factor(db, platform.settings, user, code=code, recovery_code=recovery_code, now=now)
        is None
    ):
        raise invalid_code()
    user.mfa_enabled_at = None
    user.mfa_secret_enc = None
    user.mfa_last_step = None
    db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id))
    audit.record(db, AuditAction.MFA_DISABLED, actor=actor, target_type="user", target_id=user.id)
    notifications.security_notice(db, user.id, "two-factor authentication disabled")


def regenerate_recovery_codes(
    db: Session, platform: Platform, user: User, code: str, *, actor: Actor, now: datetime
) -> list[str]:
    if user.mfa_enabled_at is None:
        raise ConflictError("mfa_not_enabled", "MFA is not enabled.")
    limit_reauthentication(platform, user, password=False, second_factor=True)
    if not verify_totp(db, platform.settings, user, code, now=now):
        raise invalid_code()
    codes = _replace_recovery_codes(db, user)
    audit.record(
        db, AuditAction.RECOVERY_CODES_REGENERATED, actor=actor, target_type="user", target_id=user.id
    )
    return codes
