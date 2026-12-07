"""Authentication and account endpoints (``/auth``)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, EmailStr, StringConstraints

from stockwright.app.api.deps import (
    AnySessionDep,
    ClientIpDep,
    DbDep,
    NowDep,
    PlatformDep,
    UserDep,
)
from stockwright.app.models import Role, User
from stockwright.app.security import sessions
from stockwright.app.services import account, auth, mfa, orgs

router = APIRouter(prefix="/auth", tags=["auth"])

# Bound inputs before hashing: argon2 cost is per byte only at the margin, but unbounded input is still a DoS.
Password = Annotated[str, StringConstraints(min_length=1, max_length=1024)]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Token = Annotated[str, StringConstraints(min_length=16, max_length=256)]
TotpCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=6, max_length=10)]
RecoveryCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=32)]


class Accepted(BaseModel):
    status: str = "accepted"
    message: str


class RegisterRequest(BaseModel):
    email: EmailStr
    password: Password
    display_name: DisplayName


class LoginRequest(BaseModel):
    email: EmailStr
    password: Password


class LoginResponse(BaseModel):
    mfa_required: bool
    csrf_token: str


class MfaLoginRequest(BaseModel):
    code: TotpCode | None = None
    recovery_code: RecoveryCode | None = None


class CsrfResponse(BaseModel):
    csrf_token: str


class TokenRequest(BaseModel):
    token: Token


class EmailRequest(BaseModel):
    email: EmailStr


class ResetRequest(BaseModel):
    token: Token
    new_password: Password


class ChangePasswordRequest(BaseModel):
    current_password: Password
    new_password: Password


class OrgMembership(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    plan: str
    role: Role


class UserView(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    email_verified: bool
    mfa_enabled: bool
    created_at: datetime


class MeResponse(BaseModel):
    user: UserView
    csrf_token: str
    orgs: list[OrgMembership]


class SessionView(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    ip: str | None
    user_agent: str | None
    current: bool


class MfaSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class CodeRequest(BaseModel):
    code: TotpCode


class MfaEnableRequest(BaseModel):
    password: Password
    code: TotpCode


class MfaEnableResponse(BaseModel):
    recovery_codes: list[str]
    csrf_token: str


class MfaDisableRequest(BaseModel):
    password: Password
    code: TotpCode | None = None
    recovery_code: RecoveryCode | None = None


class RecoveryCodesResponse(BaseModel):
    recovery_codes: list[str]


class DeleteAccountRequest(BaseModel):
    password: Password
    code: TotpCode | None = None
    recovery_code: RecoveryCode | None = None


class DeleteAccountResponse(BaseModel):
    scheduled_org_deletions: list[uuid.UUID]


_GENERIC_EMAIL_MESSAGE = "If the address can receive mail from us, a message is on its way."


@router.post("/register", status_code=status.HTTP_202_ACCEPTED, response_model=Accepted)
def register(body: RegisterRequest, db: DbDep, platform: PlatformDep, ip: ClientIpDep) -> Accepted:
    auth.register(
        db, platform, email=body.email, password=body.password, display_name=body.display_name, ip=ip
    )
    return Accepted(message="Check your inbox to confirm your e-mail address.")


@router.post("/login", response_model=LoginResponse)
def login(
    *,
    body: LoginRequest,
    request: Request,
    response: Response,
    db: DbDep,
    platform: PlatformDep,
    ip: ClientIpDep,
    now: NowDep,
) -> LoginResponse:
    settings = platform.settings
    result = auth.login(
        db,
        platform,
        email=body.email,
        password=body.password,
        ip=ip,
        user_agent=request.headers.get("user-agent"),
        previous_token=request.cookies.get(settings.session_cookie_name),
        now=now,
    )
    sessions.set_session_cookie(response, settings, result.issued, now=now)
    return LoginResponse(mfa_required=result.mfa_required, csrf_token=result.issued.csrf_token)


@router.post("/login/mfa", response_model=CsrfResponse)
def login_mfa(
    *,
    body: MfaLoginRequest,
    session: AnySessionDep,
    response: Response,
    db: DbDep,
    platform: PlatformDep,
    ip: ClientIpDep,
    now: NowDep,
) -> CsrfResponse:
    issued = auth.complete_mfa_login(
        db, platform, session.session, code=body.code, recovery_code=body.recovery_code, ip=ip, now=now
    )
    sessions.set_session_cookie(response, platform.settings, issued, now=now)
    return CsrfResponse(csrf_token=issued.csrf_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    session: AnySessionDep, db: DbDep, platform: PlatformDep, ip: ClientIpDep, now: NowDep
) -> Response:
    auth.logout(db, session.session, ip=ip, now=now)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    sessions.clear_session_cookie(response, platform.settings)
    return response


@router.get("/me", response_model=MeResponse)
def me(signed_in: UserDep, db: DbDep) -> MeResponse:
    return MeResponse(
        user=_user_view(signed_in.user),
        csrf_token=signed_in.csrf_token,
        orgs=[
            OrgMembership(id=org.id, name=org.name, slug=org.slug, plan=org.plan, role=role)
            for org, role in orgs.list_user_orgs(db, signed_in.user.id)
        ],
    )


@router.post("/verify-email", response_model=Accepted)
def verify_email(body: TokenRequest, db: DbDep, ip: ClientIpDep, now: NowDep) -> Accepted:
    auth.verify_email(db, token=body.token, ip=ip, now=now)
    return Accepted(status="verified", message="Your e-mail address is confirmed.")


@router.post("/verify-email/resend", status_code=status.HTTP_202_ACCEPTED, response_model=Accepted)
def resend_verification(body: EmailRequest, db: DbDep, platform: PlatformDep) -> Accepted:
    auth.resend_verification(db, platform, email=body.email)
    return Accepted(message=_GENERIC_EMAIL_MESSAGE)


@router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED, response_model=Accepted)
def forgot_password(body: EmailRequest, db: DbDep, platform: PlatformDep) -> Accepted:
    auth.request_password_reset(db, platform, email=body.email)
    return Accepted(message=_GENERIC_EMAIL_MESSAGE)


@router.post("/password/reset", response_model=Accepted)
def reset_password(
    *, body: ResetRequest, response: Response, db: DbDep, platform: PlatformDep, ip: ClientIpDep, now: NowDep
) -> Accepted:
    auth.reset_password(db, platform, token=body.token, new_password=body.new_password, ip=ip, now=now)
    sessions.clear_session_cookie(response, platform.settings)
    return Accepted(status="password_reset", message="Your password was changed. Sign in again.")


@router.post("/password/change", response_model=CsrfResponse)
def change_password(
    *,
    body: ChangePasswordRequest,
    signed_in: UserDep,
    response: Response,
    db: DbDep,
    platform: PlatformDep,
    now: NowDep,
) -> CsrfResponse:
    issued = auth.change_password(
        db,
        platform,
        signed_in.user,
        signed_in.session,
        current_password=body.current_password,
        new_password=body.new_password,
        ip=signed_in.ip,
        now=now,
    )
    sessions.set_session_cookie(response, platform.settings, issued, now=now)
    return CsrfResponse(csrf_token=issued.csrf_token)


@router.get("/sessions", response_model=list[SessionView])
def list_sessions(signed_in: UserDep, db: DbDep, now: NowDep) -> list[SessionView]:
    current = signed_in.session
    return [
        SessionView(
            id=row.id,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            expires_at=row.expires_at,
            ip=str(row.ip) if row.ip is not None else None,
            user_agent=row.user_agent,
            current=row.id == current.id,
        )
        for row in account.list_sessions(db, signed_in.user.id, now=now)
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_session(
    session_id: uuid.UUID, signed_in: UserDep, db: DbDep, platform: PlatformDep, now: NowDep
) -> Response:
    account.revoke_own_session(db, signed_in.user.id, session_id, actor=signed_in.actor, now=now)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    if session_id == signed_in.session.id:
        sessions.clear_session_cookie(response, platform.settings)
    return response


@router.post("/mfa/setup", response_model=MfaSetupResponse)
def mfa_setup(signed_in: UserDep, db: DbDep, platform: PlatformDep) -> MfaSetupResponse:
    enrolment = mfa.begin_setup(db, platform.settings, signed_in.user)
    return MfaSetupResponse(secret=enrolment.secret, otpauth_uri=enrolment.otpauth_uri)


@router.post("/mfa/enable", response_model=MfaEnableResponse)
def mfa_enable(
    *,
    body: MfaEnableRequest,
    signed_in: UserDep,
    response: Response,
    db: DbDep,
    platform: PlatformDep,
    now: NowDep,
) -> MfaEnableResponse:
    enabled = mfa.enable(
        db,
        platform,
        signed_in.user,
        signed_in.session,
        password=body.password,
        code=body.code,
        actor=signed_in.actor,
        now=now,
    )
    sessions.set_session_cookie(response, platform.settings, enabled.session, now=now)
    return MfaEnableResponse(recovery_codes=enabled.recovery_codes, csrf_token=enabled.session.csrf_token)


@router.post("/mfa/disable", status_code=status.HTTP_204_NO_CONTENT)
def mfa_disable(
    body: MfaDisableRequest, signed_in: UserDep, db: DbDep, platform: PlatformDep, now: NowDep
) -> None:
    mfa.disable(
        db,
        platform,
        signed_in.user,
        password=body.password,
        code=body.code,
        recovery_code=body.recovery_code,
        actor=signed_in.actor,
        now=now,
    )


@router.post("/mfa/recovery-codes", response_model=RecoveryCodesResponse)
def mfa_recovery_codes(
    body: CodeRequest, signed_in: UserDep, db: DbDep, platform: PlatformDep, now: NowDep
) -> RecoveryCodesResponse:
    codes = mfa.regenerate_recovery_codes(
        db, platform, signed_in.user, body.code, actor=signed_in.actor, now=now
    )
    return RecoveryCodesResponse(recovery_codes=codes)


@router.delete("/account", status_code=status.HTTP_202_ACCEPTED, response_model=DeleteAccountResponse)
def delete_account(
    *,
    body: DeleteAccountRequest,
    signed_in: UserDep,
    response: Response,
    db: DbDep,
    platform: PlatformDep,
    now: NowDep,
) -> DeleteAccountResponse:
    scheduled = account.delete_account(
        db,
        platform,
        signed_in.user,
        password=body.password,
        code=body.code,
        recovery_code=body.recovery_code,
        actor=signed_in.actor,
        now=now,
    )
    sessions.clear_session_cookie(response, platform.settings)
    return DeleteAccountResponse(scheduled_org_deletions=scheduled)


def _user_view(user: User) -> UserView:
    return UserView(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        email_verified=user.email_verified_at is not None,
        mfa_enabled=user.mfa_enabled_at is not None,
        created_at=user.created_at,
    )
