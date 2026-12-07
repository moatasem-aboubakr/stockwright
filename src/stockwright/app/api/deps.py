"""Request-scoped dependencies: database session, client identity, authentication and authorisation."""

from __future__ import annotations

import ipaddress
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import Depends, Path, Request
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import utcnow
from stockwright.app.errors import ForbiddenError, UnauthorizedError, not_found
from stockwright.app.models import ApiKeyScope, Role, User, UserSession
from stockwright.app.security import sessions
from stockwright.app.security.csrf import CSRF_HEADER, SAFE_METHODS, csrf_token_valid, derive_csrf_token
from stockwright.app.services import api_keys
from stockwright.app.services.access import OrgAccess, Principal, membership_role
from stockwright.app.services.audit import Actor


def get_platform(request: Request) -> Platform:
    platform: Platform = request.app.state.platform
    return platform


def get_settings(platform: Annotated[Platform, Depends(get_platform)]) -> Settings:
    return platform.settings


def get_db(platform: Annotated[Platform, Depends(get_platform)]) -> Iterator[Session]:
    """One transaction per request: committed after the endpoint returns, rolled back if it raises.

    Services that must persist state while failing (e.g. a failed-login counter) commit explicitly first.
    """
    with platform.database.sessions() as session:
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise


PlatformDep = Annotated[Platform, Depends(get_platform)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
DbDep = Annotated[Session, Depends(get_db, scope="function")]


def client_ip(request: Request, settings: SettingsDep) -> str | None:
    """The client address: the socket peer, or with ``TRUSTED_PROXY_COUNT`` = n the n-th address from the
    right of ``X-Forwarded-For`` (entries further left are client-controlled and ignored)."""
    candidate: str | None = request.client.host if request.client else None
    if settings.trusted_proxy_count > 0:
        forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(forwarded) >= settings.trusted_proxy_count:
            candidate = forwarded[-settings.trusted_proxy_count]
    if candidate is None:
        return None
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


ClientIpDep = Annotated[str | None, Depends(client_ip)]


def request_time() -> datetime:
    return utcnow()


NowDep = Annotated[datetime, Depends(request_time)]


def not_authenticated() -> UnauthorizedError:
    return UnauthorizedError("not_authenticated", "Sign in to continue.")


@dataclass(frozen=True, slots=True)
class SessionAuth:
    session: UserSession
    user: User
    token: str


def _bearer_api_key(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header is None:
        return None
    scheme, _, credentials = header.partition(" ")
    if scheme.lower() != "bearer" or not credentials.strip():
        raise UnauthorizedError("invalid_api_key", "Malformed Authorization header.")
    return credentials.strip()


def _session_auth(request: Request, db: Session, settings: Settings, now: datetime) -> SessionAuth | None:
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        return None
    row = sessions.resolve_session(db, settings, token, now=now)
    if row is None:
        return None
    user = db.get(User, row.user_id)
    if user is None or user.deleted_at is not None:
        return None
    if request.method not in SAFE_METHODS and not csrf_token_valid(
        request.headers.get(CSRF_HEADER), row.csrf_hash
    ):
        raise ForbiddenError("csrf_failed", "Missing or invalid CSRF token.")
    return SessionAuth(session=row, user=user, token=token)


def any_session(request: Request, db: DbDep, settings: SettingsDep, now: NowDep) -> SessionAuth:
    """A live session, including one still waiting for its MFA step (sign-in flow endpoints only)."""
    auth = _session_auth(request, db, settings, now)
    if auth is None:
        raise not_authenticated()
    return auth


AnySessionDep = Annotated[SessionAuth, Depends(any_session)]


def full_session(auth: AnySessionDep) -> SessionAuth:
    if not auth.session.mfa_satisfied:
        raise UnauthorizedError("mfa_required", "Complete two-factor authentication first.")
    return auth


FullSessionDep = Annotated[SessionAuth, Depends(full_session)]


@dataclass(frozen=True, slots=True)
class SignedIn:
    """A fully authenticated browser session (password and, if enabled, MFA)."""

    user: User
    session: UserSession
    token: str
    ip: str | None

    @property
    def principal(self) -> Principal:
        return Principal(user=self.user, session=self.session, api_key=None, ip=self.ip)

    @property
    def actor(self) -> Actor:
        return self.principal.actor

    @property
    def csrf_token(self) -> str:
        return derive_csrf_token(self.token)


def current_user(request: Request, auth: FullSessionDep, ip: ClientIpDep) -> SignedIn:
    if request.headers.get("authorization"):
        raise UnauthorizedError("session_required", "This endpoint is not available to API keys.")
    return SignedIn(user=auth.user, session=auth.session, token=auth.token, ip=ip)


UserDep = Annotated[SignedIn, Depends(current_user)]


def _principal(request: Request, db: Session, settings: Settings, ip: str | None, now: datetime) -> Principal:
    raw_key = _bearer_api_key(request)
    if raw_key is not None:
        key = api_keys.authenticate(db, raw_key, now=now)
        if key is None:
            raise UnauthorizedError("invalid_api_key", "The API key is invalid or revoked.")
        return Principal(user=None, session=None, api_key=key, ip=ip)
    auth = _session_auth(request, db, settings, now)
    if auth is None:
        raise not_authenticated()
    if not auth.session.mfa_satisfied:
        raise UnauthorizedError("mfa_required", "Complete two-factor authentication first.")
    return Principal(user=auth.user, session=auth.session, api_key=None, ip=ip)


def require_role(minimum: Role, *, api_key_scope: ApiKeyScope | None = None) -> Callable[..., OrgAccess]:
    """``require_role`` of ARCHITECTURE §5.1. Non-members get 404 (existence is not revealed); members below
    ``minimum`` get 403. With ``api_key_scope``, API keys of the same organisation holding that scope pass."""

    def dependency(
        *,
        request: Request,
        org_id: Annotated[uuid.UUID, Path()],
        db: DbDep,
        settings: SettingsDep,
        ip: ClientIpDep,
        now: NowDep,
    ) -> OrgAccess:
        principal = _principal(request, db, settings, ip, now)
        if principal.api_key is not None:
            if api_key_scope is None:
                raise UnauthorizedError("session_required", "This endpoint is not available to API keys.")
            if principal.api_key.org_id != org_id:
                raise not_found("org")
            if api_key_scope.value not in principal.api_key.scopes:
                raise ForbiddenError(
                    "insufficient_scope", f"This API key lacks the {api_key_scope.value!r} scope."
                )
            return OrgAccess(org_id=org_id, role=None, principal=principal)
        user = principal.user
        if user is None:
            raise not_authenticated()
        role = membership_role(db, org_id, user.id)
        if role is None:
            raise not_found("org")
        if not role.at_least(minimum):
            raise ForbiddenError("forbidden", f"This action requires the {minimum.value} role or higher.")
        return OrgAccess(org_id=org_id, role=role, principal=principal)

    return dependency


ViewerAccess = Annotated[OrgAccess, Depends(require_role(Role.VIEWER))]
AnalystAccess = Annotated[OrgAccess, Depends(require_role(Role.ANALYST))]
AdminAccess = Annotated[OrgAccess, Depends(require_role(Role.ADMIN))]
OwnerAccess = Annotated[OrgAccess, Depends(require_role(Role.OWNER))]
