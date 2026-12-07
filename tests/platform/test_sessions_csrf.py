"""Session cookies, idle/absolute expiry, CSRF tokens and the Origin check."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from platform_support import Account, Browser, error_code
from starlette.responses import Response

from stockwright.app.config import Settings
from stockwright.app.security import sessions


def test_session_cookie_attributes(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser]
) -> None:
    account = make_account()
    browser = new_browser()
    response = browser.login(account.email)
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("sw_session=")
    for attribute in ("HttpOnly", "Path=/", "SameSite=lax", "Max-Age="):
        assert attribute.lower() in cookie.lower()
    assert "domain=" not in cookie.lower()


def test_production_cookie_uses_host_prefix_and_secure(settings: Settings) -> None:
    secure = settings.model_copy(update={"cookie_secure": True})
    now = datetime.now(UTC)
    row = sessions.UserSession(expires_at=now + timedelta(days=7))
    response = Response()
    sessions.set_session_cookie(response, secure, sessions.IssuedSession(row=row, token="t" * 43), now=now)
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("__Host-sw_session=")
    assert "secure" in cookie.lower()
    assert "max-age=604800" in cookie.lower()


def test_unsafe_requests_need_the_csrf_header(make_account: Callable[..., Account]) -> None:
    browser = make_account().browser
    token = browser.csrf
    browser.csrf = None
    assert error_code(browser.post("/api/v1/orgs", {"name": "No token"})) == "csrf_failed"
    browser.csrf = "forged-" + (token or "")
    assert error_code(browser.post("/api/v1/orgs", {"name": "Bad token"})) == "csrf_failed"
    browser.csrf = token
    assert browser.post("/api/v1/orgs", {"name": "Good token"}).status_code == 201
    # Safe methods never need it.
    browser.csrf = None
    assert browser.get("/api/v1/orgs").status_code == 200


def test_csrf_token_of_another_session_is_rejected(make_account: Callable[..., Account]) -> None:
    alice, bob = make_account("alice"), make_account("bob")
    alice.browser.csrf = bob.browser.csrf
    assert error_code(alice.browser.post("/api/v1/orgs", {"name": "Cross"})) == "csrf_failed"


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": ""},
        {"Origin": "", "Referer": "https://evil.example/page"},
        {"Origin": "http://testserver.evil.example"},
    ],
)
def test_unsafe_requests_from_foreign_or_unknown_origins_are_rejected(
    make_account: Callable[..., Account], headers: dict[str, str]
) -> None:
    browser = make_account().browser
    response = browser.post("/api/v1/orgs", {"name": "Cross"}, headers=headers)
    assert response.status_code == 403
    assert error_code(response) == "origin_rejected"


def test_referer_is_accepted_when_origin_is_absent(make_account: Callable[..., Account]) -> None:
    browser = make_account().browser
    response = browser.post(
        "/api/v1/orgs",
        {"name": "Via referer"},
        headers={"Origin": "", "Referer": "http://testserver/settings"},
    )
    assert response.status_code == 201


def test_login_itself_is_origin_checked(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser]
) -> None:
    account = make_account()
    response = new_browser().post(
        "/api/v1/auth/login",
        {"email": account.email, "password": "x"},
        headers={"Origin": "https://evil.example"},
    )
    assert error_code(response) == "origin_rejected"


def test_idle_expiry(make_account: Callable[..., Account], owner_conn: psycopg.Connection) -> None:
    account = make_account()
    owner_conn.execute(
        "UPDATE sessions SET idle_expires_at = now() - interval '1 second' WHERE user_id = %s",
        (account.user_id,),
    )
    assert error_code(account.browser.get("/api/v1/auth/me")) == "not_authenticated"


def test_absolute_expiry_even_when_recently_active(
    make_account: Callable[..., Account], owner_conn: psycopg.Connection
) -> None:
    account = make_account()
    owner_conn.execute(
        "UPDATE sessions SET expires_at = now() - interval '1 second', "
        "idle_expires_at = now() - interval '1 second', last_seen_at = now() WHERE user_id = %s",
        (account.user_id,),
    )
    assert error_code(account.browser.get("/api/v1/auth/me")) == "not_authenticated"


def test_activity_slides_idle_expiry_but_never_past_absolute(
    make_account: Callable[..., Account], owner_conn: psycopg.Connection, settings: Settings
) -> None:
    account = make_account()
    owner_conn.execute(
        "UPDATE sessions SET last_seen_at = now() - interval '2 hours', "
        "idle_expires_at = now() + interval '1 hour',"
        " expires_at = now() + interval '3 hours' WHERE user_id = %s",
        (account.user_id,),
    )
    assert account.browser.get("/api/v1/auth/me").status_code == 200
    idle, absolute = owner_conn.execute(
        "SELECT idle_expires_at, expires_at FROM sessions WHERE user_id = %s AND revoked_at IS NULL",
        (account.user_id,),
    ).fetchone() or (None, None)
    assert idle == absolute  # min(now + 12 h idle, absolute)

    owner_conn.execute(
        "UPDATE sessions SET last_seen_at = now() - interval '2 hours', "
        "idle_expires_at = now() + interval '1 hour',"
        " expires_at = now() + interval '7 days' WHERE user_id = %s",
        (account.user_id,),
    )
    account.browser.get("/api/v1/auth/me")
    slid = owner_conn.execute(
        "SELECT idle_expires_at - now() FROM sessions WHERE user_id = %s AND revoked_at IS NULL",
        (account.user_id,),
    ).fetchone()
    assert slid is not None
    assert (
        timedelta(hours=settings.session_idle_hours - 0.1)
        < slid[0]
        <= timedelta(hours=settings.session_idle_hours)
    )


def test_tampered_cookie_is_not_a_session(make_account: Callable[..., Account]) -> None:
    browser = make_account().browser
    cookie = browser.client.cookies.get("sw_session")
    assert cookie is not None
    browser.client.cookies.clear()
    browser.client.cookies.set("sw_session", cookie[:-2] + "xx")
    assert error_code(browser.get("/api/v1/auth/me")) == "not_authenticated"


def test_only_token_digests_are_stored(
    make_account: Callable[..., Account], owner_conn: psycopg.Connection
) -> None:
    account = make_account()
    cookie = account.browser.client.cookies.get("sw_session")
    assert cookie is not None
    rows = owner_conn.execute(
        "SELECT token_hash, csrf_hash FROM sessions WHERE user_id = %s", (account.user_id,)
    ).fetchall()
    assert len(rows) == 1
    token_hash, csrf_hash = (bytes(v) for v in rows[0])
    assert cookie.encode() not in token_hash
    assert len(token_hash) == 32
    assert account.browser.csrf is not None
    assert account.browser.csrf.encode() not in csrf_hash
