"""Shared pieces of the security suite: the route table of ARCHITECTURE §5/§5.1 written down independently
of the code, the principals the matrix exercises, and request builders."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from enum import StrEnum

import httpx
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from platform_support import CLIENT_IP, ORIGIN, PASSWORD, Browser, unique_email

from stockwright.app.api.router import PLATFORM_ROUTERS, PRODUCT_ROUTERS
from stockwright.app.context import Platform
from stockwright.app.db import utcnow
from stockwright.app.models import Role, User

API = "/api/v1"


class Access(StrEnum):
    PUBLIC = "public"  # anyone (Origin-checked and rate-limited where it matters)
    SIGNED_IN = "signed_in"  # a fully signed-in browser session of any user; never an API key
    SIGN_IN_FLOW = "sign_in_flow"  # also accepts a session still waiting for its MFA step
    ORG = "org"  # require_role(minimum, api_key_scope): members of the organisation in the path
    INGEST_KEY = "ingest_key"  # API keys with the ingest:write scope only
    WEBHOOK = "webhook"  # Stripe signature only
    METRICS = "metrics"  # internal bearer token only


@dataclass(frozen=True)
class Rule:
    access: Access
    role: Role | None = None
    read_key: bool = False


def org(role: Role, *, read_key: bool = False) -> Rule:
    return Rule(Access.ORG, role, read_key)


VIEWER_OR_READ_KEY = org(Role.VIEWER, read_key=True)

# ARCHITECTURE §5 (endpoint tables) and §5.1 (matrix). Written from the documents, not from the code: the
# matrix test compares the running app against this table, and fails on any route missing from it.
EXPECTED: dict[tuple[str, str], Rule] = {
    ("GET", "/healthz"): Rule(Access.PUBLIC),
    ("GET", "/readyz"): Rule(Access.PUBLIC),
    ("GET", "/metrics"): Rule(Access.METRICS),
    ("POST", "/auth/register"): Rule(Access.PUBLIC),
    ("POST", "/auth/login"): Rule(Access.PUBLIC),
    ("POST", "/auth/login/mfa"): Rule(Access.SIGN_IN_FLOW),
    ("POST", "/auth/logout"): Rule(Access.SIGN_IN_FLOW),
    ("GET", "/auth/me"): Rule(Access.SIGNED_IN),
    ("POST", "/auth/verify-email"): Rule(Access.PUBLIC),
    ("POST", "/auth/verify-email/resend"): Rule(Access.PUBLIC),
    ("POST", "/auth/password/forgot"): Rule(Access.PUBLIC),
    ("POST", "/auth/password/reset"): Rule(Access.PUBLIC),
    ("POST", "/auth/password/change"): Rule(Access.SIGNED_IN),
    ("GET", "/auth/sessions"): Rule(Access.SIGNED_IN),
    ("DELETE", "/auth/sessions/{session_id}"): Rule(Access.SIGNED_IN),
    ("POST", "/auth/mfa/setup"): Rule(Access.SIGNED_IN),
    ("POST", "/auth/mfa/enable"): Rule(Access.SIGNED_IN),
    ("POST", "/auth/mfa/disable"): Rule(Access.SIGNED_IN),
    ("POST", "/auth/mfa/recovery-codes"): Rule(Access.SIGNED_IN),
    ("DELETE", "/auth/account"): Rule(Access.SIGNED_IN),
    ("GET", "/orgs"): Rule(Access.SIGNED_IN),
    ("POST", "/orgs"): Rule(Access.SIGNED_IN),
    ("GET", "/orgs/{org_id}"): org(Role.VIEWER),
    ("PATCH", "/orgs/{org_id}"): org(Role.ADMIN),
    ("DELETE", "/orgs/{org_id}"): org(Role.OWNER),
    ("GET", "/orgs/{org_id}/members"): org(Role.VIEWER),
    ("PATCH", "/orgs/{org_id}/members/{user_id}"): org(Role.ADMIN),
    # Any member may remove themselves; removing someone else needs admin (checked in the service).
    ("DELETE", "/orgs/{org_id}/members/{user_id}"): org(Role.VIEWER),
    ("POST", "/orgs/{org_id}/invitations"): org(Role.ADMIN),
    ("GET", "/orgs/{org_id}/invitations"): org(Role.ADMIN),
    ("DELETE", "/orgs/{org_id}/invitations/{invitation_id}"): org(Role.ADMIN),
    ("POST", "/invitations/accept"): Rule(Access.SIGNED_IN),
    ("GET", "/orgs/{org_id}/audit"): org(Role.ADMIN),
    ("POST", "/orgs/{org_id}/export"): org(Role.OWNER),
    ("GET", "/orgs/{org_id}/exports/{job_id}"): org(Role.OWNER),
    ("GET", "/orgs/{org_id}/api-keys"): org(Role.ADMIN),
    ("POST", "/orgs/{org_id}/api-keys"): org(Role.ADMIN),
    ("DELETE", "/orgs/{org_id}/api-keys/{key_id}"): org(Role.ADMIN),
    ("GET", "/orgs/{org_id}/billing"): org(Role.ADMIN),
    ("POST", "/orgs/{org_id}/billing/checkout"): org(Role.OWNER),
    ("POST", "/orgs/{org_id}/billing/portal"): org(Role.OWNER),
    ("POST", "/billing/webhook"): Rule(Access.WEBHOOK),
    ("GET", "/orgs/{org_id}/jobs/{job_id}"): VIEWER_OR_READ_KEY,
    ("POST", "/orgs/{org_id}/uploads"): org(Role.ANALYST),
    ("GET", "/orgs/{org_id}/uploads"): VIEWER_OR_READ_KEY,
    ("GET", "/orgs/{org_id}/uploads/{upload_id}"): VIEWER_OR_READ_KEY,
    ("GET", "/orgs/{org_id}/uploads/{upload_id}/quarantine"): VIEWER_OR_READ_KEY,
    ("GET", "/orgs/{org_id}/catalog"): VIEWER_OR_READ_KEY,
    ("GET", "/orgs/{org_id}/catalog/{sku:path}"): VIEWER_OR_READ_KEY,
    ("PATCH", "/orgs/{org_id}/products/{sku:path}"): org(Role.ANALYST),
    ("GET", "/orgs/{org_id}/settings/supply"): VIEWER_OR_READ_KEY,
    ("PUT", "/orgs/{org_id}/settings/supply"): org(Role.ADMIN),
    ("POST", "/ingest/orders"): Rule(Access.INGEST_KEY),
    ("POST", "/orgs/{org_id}/backtests"): org(Role.ANALYST),
    ("GET", "/orgs/{org_id}/backtests"): VIEWER_OR_READ_KEY,
    ("GET", "/orgs/{org_id}/backtests/{backtest_id}"): VIEWER_OR_READ_KEY,
    ("GET", "/orgs/{org_id}/backtests/{backtest_id}/skus/{sku:path}"): VIEWER_OR_READ_KEY,
    ("GET", "/orgs/{org_id}/models"): VIEWER_OR_READ_KEY,
    ("GET", "/orgs/{org_id}/models/{model_id}/gate-preview"): VIEWER_OR_READ_KEY,
    ("POST", "/orgs/{org_id}/models/{model_id}/promote"): org(Role.ADMIN),
    ("POST", "/orgs/{org_id}/models/{model_id}/rollback"): org(Role.ADMIN),
    ("GET", "/orgs/{org_id}/gate-decisions"): VIEWER_OR_READ_KEY,
    ("POST", "/orgs/{org_id}/forecasts"): org(Role.ANALYST),
    ("GET", "/orgs/{org_id}/forecasts/latest"): VIEWER_OR_READ_KEY,
    ("GET", "/orgs/{org_id}/forecasts/{run_id}/skus/{sku:path}"): VIEWER_OR_READ_KEY,
    ("POST", "/orgs/{org_id}/order-proposals"): org(Role.ANALYST),
    ("GET", "/orgs/{org_id}/order-proposals"): VIEWER_OR_READ_KEY,
    ("GET", "/orgs/{org_id}/order-proposals/{proposal_id}"): VIEWER_OR_READ_KEY,
    ("POST", "/orgs/{org_id}/order-proposals/{proposal_id}/approve"): org(Role.ADMIN),
    ("POST", "/orgs/{org_id}/order-proposals/{proposal_id}/reject"): org(Role.ADMIN),
    ("GET", "/orgs/{org_id}/order-proposals/{proposal_id}/export.csv"): VIEWER_OR_READ_KEY,
    ("GET", "/orgs/{org_id}/monitoring"): VIEWER_OR_READ_KEY,
    ("POST", "/orgs/{org_id}/cycles"): org(Role.ANALYST),
}


def mounted_routes() -> list[tuple[str, str]]:
    """Every (method, path template) the API router mounts, without the ``/api/v1`` prefix."""
    routes: list[tuple[str, str]] = []
    for router in (*PLATFORM_ROUTERS, *PRODUCT_ROUTERS):
        for route in router.routes:
            assert isinstance(route, APIRoute), route
            routes.extend((method, route.path) for method in sorted(route.methods - {"HEAD", "OPTIONS"}))
    return routes


def path_params(template: str) -> list[str]:
    return [name.split(":")[0] for name in re.findall(r"{([^}]+)}", template)]


def fill(template: str, values: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1).split(":")[0]
        return httpx.URL("/" + values[name]).raw_path.decode()[1:].replace("/", "%2F")

    return API + re.sub(r"{([^}]+)}", replace, template)


class Principal(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    ANALYST = "analyst"
    VIEWER = "viewer"
    OUTSIDER = "outsider"  # signed in, owner of another organisation
    ANONYMOUS = "anonymous"
    READ_KEY = "read_key"
    INGEST_KEY = "ingest_key"
    FOREIGN_READ_KEY = "foreign_read_key"  # a read key of the other organisation


SESSION_PRINCIPALS = (
    Principal.OWNER,
    Principal.ADMIN,
    Principal.ANALYST,
    Principal.VIEWER,
    Principal.OUTSIDER,
)
KEY_PRINCIPALS = (Principal.READ_KEY, Principal.INGEST_KEY, Principal.FOREIGN_READ_KEY)
ROLE_OF = {
    Principal.OWNER: Role.OWNER,
    Principal.ADMIN: Role.ADMIN,
    Principal.ANALYST: Role.ANALYST,
    Principal.VIEWER: Role.VIEWER,
}
# Error codes meaning "the caller was refused" (as opposed to the action failing for another reason).
DENIAL_CODES = frozenset(
    {
        "not_authenticated",
        "mfa_required",
        "session_required",
        "forbidden",
        "insufficient_scope",
        "org_not_found",
        "api_key_required",
        "invalid_api_key",
        "csrf_failed",
        "origin_rejected",
        "invalid_signature",
        "not_found",
    }
)


_INGEST_ONLY_REFUSALS: dict[Principal, set[str] | None] = {
    Principal.INGEST_KEY: None,
    Principal.READ_KEY: {"insufficient_scope"},
    Principal.FOREIGN_READ_KEY: {"insufficient_scope"},
}


def _org_expectation(rule: Rule, principal: Principal) -> set[str] | None:
    assert rule.role is not None
    if principal in ROLE_OF:
        return None if ROLE_OF[principal].at_least(rule.role) else {"forbidden"}
    key_refusals: dict[Principal, set[str] | None] = (
        {
            Principal.READ_KEY: None,
            Principal.INGEST_KEY: {"insufficient_scope"},
            Principal.FOREIGN_READ_KEY: {"org_not_found"},
        }
        if rule.read_key
        else {key: {"session_required"} for key in KEY_PRINCIPALS}
    )
    refusals = {
        Principal.OUTSIDER: {"org_not_found"},
        Principal.ANONYMOUS: {"not_authenticated"},
    } | key_refusals
    return refusals[principal]


def expectation(rule: Rule, principal: Principal) -> set[str] | None:
    """None when ``principal`` may use the route, otherwise the acceptable refusal codes."""
    if rule.access is Access.ORG:
        return _org_expectation(rule, principal)
    if rule.access is Access.PUBLIC:
        return None
    if rule.access in (Access.SIGNED_IN, Access.SIGN_IN_FLOW):
        return None if principal in SESSION_PRINCIPALS else {"not_authenticated", "session_required"}
    if rule.access is Access.INGEST_KEY:
        return _INGEST_ONLY_REFUSALS.get(principal, {"api_key_required"})
    # Webhook without a signature: refused, or unavailable when no webhook secret is configured. Metrics
    # without the internal token: not found.
    return {"invalid_signature", "billing_unavailable"} if rule.access is Access.WEBHOOK else {"not_found"}


def error_code_or_none(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        code = body["error"].get("code")
        return code if isinstance(code, str) else None
    return None


def refused(response: httpx.Response) -> bool:
    return response.status_code == 401 or error_code_or_none(response) in DENIAL_CODES


@dataclass
class Member:
    user_id: uuid.UUID
    email: str


@dataclass
class World:
    """One organisation with a member of every role, an outsider with an organisation of their own, and API
    keys; sessions are opened per test so a logout or revocation never leaks into the next test."""

    app: object
    platform: Platform
    org_id: uuid.UUID
    other_org_id: uuid.UUID
    members: dict[Principal, Member]
    keys: dict[Principal, str]
    clients: list[TestClient] = field(default_factory=list)

    def browser(self) -> Browser:
        client = TestClient(self.app, base_url=ORIGIN, client=(CLIENT_IP, 50000))  # type: ignore[arg-type]
        self.clients.append(client)
        return Browser(client)

    def caller(self, principal: Principal) -> Browser:
        browser = self.browser()
        if principal in self.members:
            response = browser.login(self.members[principal].email)
            assert response.status_code == 200, response.text
        elif principal in self.keys:
            browser.extra_headers["Authorization"] = f"Bearer {self.keys[principal]}"
        return browser

    def close(self) -> None:
        for client in self.clients:
            client.close()
        self.clients.clear()


def create_user(platform: Platform, label: str) -> Member:
    address = unique_email(label)
    with platform.database.transaction() as db:
        user = User(
            email=address,
            password_hash=platform.passwords.hash(PASSWORD),
            display_name=label.capitalize(),
            email_verified_at=utcnow(),
        )
        db.add(user)
        db.flush()
        return Member(user_id=user.id, email=address)


def send(browser: Browser, method: str, path: str, body: object = None) -> httpx.Response:
    """Like the SPA: Origin always, the CSRF header once signed in, JSON bodies."""
    return browser.client.request(method, path, json=body, headers=browser._headers(None))
