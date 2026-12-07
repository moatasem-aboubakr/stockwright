"""Registration, e-mail verification, login (with MFA step), logout and password flows (ARCHITECTURE §7).

Enumeration resistance: register, login, forgot-password and resend-verification answer identically whether
or not the account exists. Register and login spend one argon2 operation on every path; forgot/resend only
enqueue a job, and the worker decides whether a message is sent, so the request path is identical.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from stockwright.app.context import Platform
from stockwright.app.errors import BadRequestError, ConflictError, ForbiddenError, UnauthorizedError
from stockwright.app.models import OneTimeToken, TokenPurpose, User, UserSession
from stockwright.app.security import passwords, sessions
from stockwright.app.security.sessions import IssuedSession
from stockwright.app.security.tokens import sha256
from stockwright.app.services import audit, mfa, notifications
from stockwright.app.services.audit import Actor, AuditAction


def invalid_credentials() -> UnauthorizedError:
    return UnauthorizedError(
        "invalid_credentials", "Invalid e-mail or password, or the account is temporarily locked."
    )


def invalid_token() -> BadRequestError:
    return BadRequestError("invalid_token", "This link is invalid or has expired.")


def find_active_user(db: Session, email: str) -> User | None:
    return db.scalars(
        select(User).where(User.email == email.strip(), User.deleted_at.is_(None))
    ).one_or_none()


# --- registration and verification ---------------------------------------------------------------------


def register(
    db: Session, platform: Platform, *, email: str, password: str, display_name: str, ip: str | None
) -> None:
    settings = platform.settings
    platform.limiter.enforce("register_ip", ip or "unknown", settings.rate_limit_register_ip)
    normalised = passwords.check_policy(password, email=email)
    password_hash = platform.passwords.hash(normalised)
    user_id = db.execute(
        insert(User)
        .values(email=email.strip(), password_hash=password_hash, display_name=display_name.strip())
        .on_conflict_do_nothing(index_elements=["email"])
        .returning(User.id)
    ).scalar_one_or_none()
    if user_id is None:
        # Same cost as the new-account path (the hash above); the owner of the address is told instead.
        notifications.queue_email(db, "account_exists", email=email.strip())
        return
    audit.record(
        db,
        AuditAction.USER_REGISTERED,
        actor=Actor(user_id=user_id, ip=ip),
        target_type="user",
        target_id=user_id,
    )
    notifications.queue_email(db, "verify_email", user_id=str(user_id))


def _consume_token(db: Session, token: str, purpose: TokenPurpose, now: datetime) -> OneTimeToken:
    row = db.scalars(
        select(OneTimeToken)
        .where(
            OneTimeToken.token_hash == sha256(token),
            OneTimeToken.purpose == purpose.value,
            OneTimeToken.used_at.is_(None),
            OneTimeToken.expires_at > now,
        )
        .with_for_update()
    ).one_or_none()
    if row is None:
        raise invalid_token()
    row.used_at = now
    return row


def verify_email(db: Session, *, token: str, ip: str | None, now: datetime) -> None:
    row = _consume_token(db, token, TokenPurpose.VERIFY_EMAIL, now)
    user = db.get_one(User, row.user_id)
    if user.deleted_at is not None:
        raise invalid_token()
    if user.email_verified_at is None:
        user.email_verified_at = now
        audit.record(
            db,
            AuditAction.EMAIL_VERIFIED,
            actor=Actor(user_id=user.id, ip=ip),
            target_type="user",
            target_id=user.id,
        )


def resend_verification(db: Session, platform: Platform, *, email: str) -> None:
    platform.limiter.enforce("email_send", f"verify:{email}", platform.settings.rate_limit_email_send)
    notifications.queue_email(db, "verify_email_resend", email=email.strip())


def request_password_reset(db: Session, platform: Platform, *, email: str) -> None:
    platform.limiter.enforce("email_send", f"reset:{email}", platform.settings.rate_limit_email_send)
    notifications.queue_email(db, "password_reset", email=email.strip())


def reset_password(
    db: Session, platform: Platform, *, token: str, new_password: str, ip: str | None, now: datetime
) -> None:
    row = _consume_token(db, token, TokenPurpose.RESET_PASSWORD, now)
    user = db.get_one(User, row.user_id, with_for_update=True)
    if user.deleted_at is not None:
        raise invalid_token()
    normalised = passwords.check_policy(new_password, email=user.email)
    user.password_hash = platform.passwords.hash(normalised)
    user.failed_logins = 0
    user.locked_until = None
    # Following the link proves control of the inbox.
    user.email_verified_at = user.email_verified_at or now
    db.execute(
        update(OneTimeToken)
        .where(
            OneTimeToken.user_id == user.id,
            OneTimeToken.purpose == TokenPurpose.RESET_PASSWORD.value,
            OneTimeToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    revoked = sessions.revoke_user_sessions(db, user.id, now=now)
    audit.record(
        db,
        AuditAction.PASSWORD_RESET,
        actor=Actor(user_id=user.id, ip=ip),
        target_type="user",
        target_id=user.id,
        details={"sessions_revoked": revoked},
    )
    notifications.security_notice(db, user.id, "password reset")


# --- login ----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LoginResult:
    issued: IssuedSession
    user: User

    @property
    def mfa_required(self) -> bool:
        return not self.issued.row.mfa_satisfied


def _lockout_seconds(platform: Platform, failures: int) -> float:
    s = platform.settings
    exponent = failures - s.lockout_threshold
    return float(min(s.lockout_base_seconds * 2**exponent, s.lockout_max_seconds))


def login(
    db: Session,
    platform: Platform,
    *,
    email: str,
    password: str,
    ip: str | None,
    user_agent: str | None,
    previous_token: str | None,
    now: datetime,
) -> LoginResult:
    """Verify credentials and open a session (pending if MFA is enabled). ``previous_token`` is the session
    cookie the browser already carried; a successful login revokes it (no fixation, no orphaned sessions)."""
    settings = platform.settings
    platform.limiter.enforce("login_ip", ip or "unknown", settings.rate_limit_login_ip)
    platform.limiter.enforce("login_account", email, settings.rate_limit_login_account)
    actor_ip = Actor(ip=ip)
    user = find_active_user(db, email)
    if user is None:
        platform.passwords.burn_time(password)
        audit.record(db, AuditAction.LOGIN_FAILED, actor=actor_ip, details={"reason": "unknown_account"})
        db.commit()
        raise invalid_credentials()
    password_ok = platform.passwords.verify(user.password_hash, password)
    actor = Actor(user_id=user.id, ip=ip)
    if user.locked_until is not None and user.locked_until > now:
        audit.record(
            db,
            AuditAction.LOGIN_FAILED,
            actor=actor,
            target_type="user",
            target_id=user.id,
            details={"reason": "locked"},
        )
        db.commit()
        raise invalid_credentials()
    if not password_ok:
        _register_failure(db, platform, user, actor, now)
        db.commit()
        raise invalid_credentials()
    if user.email_verified_at is None:
        # Only reachable with the correct password, so it reveals nothing to a guesser.
        raise ForbiddenError("email_not_verified", "Confirm your e-mail address before signing in.")
    user.failed_logins = 0
    user.locked_until = None
    if platform.passwords.needs_rehash(user.password_hash):
        user.password_hash = platform.passwords.hash(password)
    if previous_token:
        previous = sessions.resolve_session(db, settings, previous_token, now=now)
        if previous is not None:
            sessions.revoke_session(db, previous.id, now=now)
    mfa_enabled = user.mfa_enabled_at is not None
    issued = sessions.create_session(
        db, settings, user_id=user.id, mfa_satisfied=not mfa_enabled, ip=ip, user_agent=user_agent, now=now
    )
    action = AuditAction.LOGIN_MFA_PENDING if mfa_enabled else AuditAction.LOGIN_SUCCEEDED
    audit.record(db, action, actor=actor, target_type="session", target_id=issued.row.id)
    return LoginResult(issued=issued, user=user)


def _register_failure(db: Session, platform: Platform, user: User, actor: Actor, now: datetime) -> None:
    failures = db.execute(
        update(User)
        .where(User.id == user.id)
        .values(failed_logins=User.failed_logins + 1)
        .returning(User.failed_logins)
    ).scalar_one()
    audit.record(
        db,
        AuditAction.LOGIN_FAILED,
        actor=actor,
        target_type="user",
        target_id=user.id,
        details={"reason": "bad_password", "consecutive_failures": failures},
    )
    if failures >= platform.settings.lockout_threshold:
        seconds = _lockout_seconds(platform, failures)
        db.execute(
            update(User).where(User.id == user.id).values(locked_until=now + timedelta(seconds=seconds))
        )
        audit.record(
            db,
            AuditAction.ACCOUNT_LOCKED,
            actor=actor,
            target_type="user",
            target_id=user.id,
            details={"seconds": seconds, "consecutive_failures": failures},
        )


def complete_mfa_login(
    db: Session,
    platform: Platform,
    session_row: UserSession,
    *,
    code: str | None,
    recovery_code: str | None,
    ip: str | None,
    now: datetime,
) -> IssuedSession:
    if session_row.mfa_satisfied:
        raise ConflictError("mfa_already_satisfied", "This session has already completed sign-in.")
    platform.limiter.enforce("mfa_user", str(session_row.user_id), platform.settings.rate_limit_mfa_session)
    user = db.get_one(User, session_row.user_id)
    actor = Actor(user_id=user.id, ip=ip)
    method = mfa.verify_second_factor(
        db, platform.settings, user, code=code, recovery_code=recovery_code, now=now
    )
    if method is None:
        audit.record(db, AuditAction.MFA_FAILED, actor=actor, target_type="session", target_id=session_row.id)
        db.commit()
        raise UnauthorizedError("invalid_mfa_code", "The authentication code is not valid.")
    if method == "recovery_code":
        audit.record(db, AuditAction.RECOVERY_CODE_USED, actor=actor, target_type="user", target_id=user.id)
    issued = sessions.rotate_session(db, platform.settings, session_row, now=now, mfa_satisfied=True)
    audit.record(
        db,
        AuditAction.LOGIN_SUCCEEDED,
        actor=actor,
        target_type="session",
        target_id=session_row.id,
        details={"mfa": method},
    )
    return issued


def logout(db: Session, session_row: UserSession, *, ip: str | None, now: datetime) -> None:
    sessions.revoke_session(db, session_row.id, now=now)
    audit.record(
        db,
        AuditAction.LOGOUT,
        actor=Actor(user_id=session_row.user_id, ip=ip),
        target_type="session",
        target_id=session_row.id,
    )


def change_password(
    db: Session,
    platform: Platform,
    user: User,
    session_row: UserSession,
    *,
    current_password: str,
    new_password: str,
    ip: str | None,
    now: datetime,
) -> IssuedSession:
    platform.limiter.enforce("login_account", user.email, platform.settings.rate_limit_login_account)
    if not platform.passwords.verify(user.password_hash, current_password):
        raise BadRequestError("invalid_password", "The current password is incorrect.")
    normalised = passwords.check_policy(new_password, email=user.email)
    user.password_hash = platform.passwords.hash(normalised)
    revoked = sessions.revoke_user_sessions(db, user.id, now=now, except_session_id=session_row.id)
    issued = sessions.rotate_session(db, platform.settings, session_row, now=now)
    audit.record(
        db,
        AuditAction.PASSWORD_CHANGED,
        actor=Actor(user_id=user.id, ip=ip),
        target_type="user",
        target_id=user.id,
        details={"other_sessions_revoked": revoked},
    )
    notifications.security_notice(db, user.id, "password changed")
    return issued
