"""End-to-end authentication journeys through the HTTP API."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path

import psycopg
import pyotp
import pytest
from platform_support import (
    PASSWORD,
    Account,
    Browser,
    error_code,
    message_body,
    outbox_messages,
    run_jobs,
    token_from,
    unique_email,
)

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.security import crypto

NEW_PASSWORD = "a brand new passphrase"


@pytest.fixture
def outbox(settings: Settings) -> Path:
    return settings.email_outbox_dir


def register(browser: Browser, address: str, password: str = PASSWORD) -> None:
    response = browser.post(
        "/api/v1/auth/register", {"email": address, "password": password, "display_name": "Ada"}
    )
    assert response.status_code == 202, response.text


def test_full_journey_register_verify_login_mfa_logout(
    browser: Browser,
    new_browser: Callable[[], Browser],
    platform: Platform,
    outbox: Path,
    owner_conn: psycopg.Connection,
) -> None:
    address = unique_email("journey")
    register(browser, address)
    assert error_code(browser.login(address)) == "email_not_verified"

    run_jobs(platform)
    [verification] = outbox_messages(outbox, address)
    token = token_from(verification, "/verify-email")
    assert browser.post("/api/v1/auth/verify-email", {"token": token}).status_code == 200
    assert error_code(browser.post("/api/v1/auth/verify-email", {"token": token})) == "invalid_token"

    login = browser.login(address)
    assert login.status_code == 200
    assert login.json()["mfa_required"] is False
    me = browser.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == address
    assert me.json()["csrf_token"] == browser.csrf

    setup = browser.post("/api/v1/auth/mfa/setup").json()
    authenticator = pyotp.TOTP(setup["secret"])
    enabled = browser.post("/api/v1/auth/mfa/enable", {"password": PASSWORD, "code": authenticator.now()})
    assert enabled.status_code == 200
    assert enabled.json()["csrf_token"] != browser.csrf  # the session was rotated
    browser.csrf = enabled.json()["csrf_token"]
    recovery_codes = enabled.json()["recovery_codes"]
    assert len(recovery_codes) == 10
    stored = owner_conn.execute("SELECT mfa_secret_enc FROM users WHERE email = %s", (address,)).fetchone()
    assert stored is not None
    assert setup["secret"].encode() not in bytes(stored[0])

    assert browser.post("/api/v1/auth/logout").status_code == 204
    assert error_code(browser.get("/api/v1/auth/me")) == "not_authenticated"

    pending = browser.login(address)
    assert pending.json()["mfa_required"] is True
    assert error_code(browser.get("/api/v1/auth/me")) == "mfa_required"
    assert error_code(browser.post("/api/v1/orgs", {"name": "Nope"})) == "mfa_required"
    pending_csrf = browser.csrf

    # The code used to enable MFA belongs to an already-used time step: replay is refused.
    replay = browser.post("/api/v1/auth/login/mfa", {"code": authenticator.now()})
    assert error_code(replay) == "invalid_mfa_code"
    next_step = authenticator.at(time.time() + 30)
    completed = browser.post("/api/v1/auth/login/mfa", {"code": next_step})
    assert completed.status_code == 200
    browser.csrf = completed.json()["csrf_token"]
    assert browser.csrf != pending_csrf
    assert browser.get("/api/v1/auth/me").status_code == 200
    assert browser.post("/api/v1/auth/logout").status_code == 204

    # A recovery code works exactly once.
    browser.login(address)
    assert (
        browser.post("/api/v1/auth/login/mfa", {"recovery_code": recovery_codes[0].upper()}).status_code
        == 200
    )
    second = new_browser()
    second.login(address)
    assert error_code(second.post("/api/v1/auth/login/mfa", {"recovery_code": recovery_codes[0]})) == (
        "invalid_mfa_code"
    )
    actions = [
        row[0]
        for row in owner_conn.execute(
            "SELECT action FROM audit_log a JOIN users u ON u.id = a.actor_user_id "
            "WHERE u.email = %s ORDER BY a.id",
            (address,),
        )
    ]
    for expected in (
        "user.registered",
        "user.email_verified",
        "auth.mfa_enabled",
        "auth.mfa_failed",
        "auth.recovery_code_used",
        "auth.logout",
    ):
        assert expected in actions


def test_mfa_can_be_disabled_with_password_and_code(make_account: Callable[..., Account]) -> None:
    account = make_account()
    browser = account.browser
    authenticator = pyotp.TOTP(browser.post("/api/v1/auth/mfa/setup").json()["secret"])
    enabled = browser.post("/api/v1/auth/mfa/enable", {"password": PASSWORD, "code": authenticator.now()})
    browser.csrf = enabled.json()["csrf_token"]
    codes = enabled.json()["recovery_codes"]
    wrong_password = browser.post(
        "/api/v1/auth/mfa/disable", {"password": "not my password at all", "recovery_code": codes[0]}
    )
    assert error_code(wrong_password) == "invalid_password"
    assert (
        browser.post(
            "/api/v1/auth/mfa/disable", {"password": PASSWORD, "recovery_code": codes[0]}
        ).status_code
        == 204
    )
    assert browser.get("/api/v1/auth/me").json()["user"]["mfa_enabled"] is False
    assert browser.login(account.email).json()["mfa_required"] is False


def test_totp_after_an_encryption_key_change_is_refused_like_a_wrong_code(
    make_account: Callable[..., Account], owner_conn: psycopg.Connection
) -> None:
    """RUNBOOK §4: after SECRET_ENCRYPTION_KEY changes, TOTP codes are refused (4xx, not 500) and recovery
    codes still let the user in to disable MFA."""
    account = make_account()
    browser = account.browser
    authenticator = pyotp.TOTP(browser.post("/api/v1/auth/mfa/setup").json()["secret"])
    enabled = browser.post("/api/v1/auth/mfa/enable", {"password": PASSWORD, "code": authenticator.now()})
    browser.csrf = enabled.json()["csrf_token"]
    codes = enabled.json()["recovery_codes"]
    # What the application sees once the key has changed: a secret encrypted under a key it does not hold.
    owner_conn.execute(
        "UPDATE users SET mfa_secret_enc = %s WHERE email = %s",
        (crypto.encrypt(os.urandom(32), b"old secret", b"other key"), account.email),
    )
    browser.post("/api/v1/auth/logout")

    browser.login(account.email)
    refused = browser.post("/api/v1/auth/login/mfa", {"code": authenticator.at(time.time() + 30)})
    assert refused.status_code == 401, refused.text
    assert error_code(refused) == "invalid_mfa_code"
    completed = browser.post("/api/v1/auth/login/mfa", {"recovery_code": codes[0]})
    assert completed.status_code == 200
    browser.csrf = completed.json()["csrf_token"]
    disable = browser.post("/api/v1/auth/mfa/disable", {"password": PASSWORD, "code": authenticator.now()})
    assert error_code(disable) == "invalid_mfa_code"
    assert (
        browser.post(
            "/api/v1/auth/mfa/disable", {"password": PASSWORD, "recovery_code": codes[1]}
        ).status_code
        == 204
    )


def test_registration_and_login_do_not_reveal_whether_an_account_exists(
    browser: Browser,
    make_account: Callable[..., Account],
    platform: Platform,
    outbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = make_account()
    fresh = unique_email("fresh")
    responses = [
        browser.post("/api/v1/auth/register", {"email": a, "password": PASSWORD, "display_name": "X"})
        for a in (existing.email, fresh)
    ]
    assert responses[0].status_code == responses[1].status_code == 202
    assert responses[0].json() == responses[1].json()
    run_jobs(platform)
    [notice] = outbox_messages(outbox, existing.email)
    assert "already exists" in message_body(notice)
    assert "/verify-email#token=" in message_body(outbox_messages(outbox, fresh)[0])

    burned: list[str] = []
    monkeypatch.setattr(platform.passwords, "burn_time", burned.append)
    unknown = browser.login(unique_email("ghost"), "whatever passphrase")
    wrong = browser.login(existing.email, "whatever passphrase")
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()
    assert burned == ["whatever passphrase"]  # the unknown account still paid for one argon2 verification


def test_forgot_password_and_resend_respond_identically(
    browser: Browser, make_account: Callable[..., Account], platform: Platform, outbox: Path
) -> None:
    existing = make_account()
    ghost = unique_email("ghost")
    for path in ("/api/v1/auth/password/forgot", "/api/v1/auth/verify-email/resend"):
        a = browser.post(path, {"email": existing.email})
        b = browser.post(path, {"email": ghost})
        assert a.status_code == b.status_code == 202
        assert a.json() == b.json()
    run_jobs(platform)
    assert outbox_messages(outbox, ghost) == []
    # Reset mail for the real account; no verification mail because it is already verified.
    [reset] = outbox_messages(outbox, existing.email)
    assert "/reset-password#token=" in message_body(reset)


def test_password_reset_revokes_every_session(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser], platform: Platform, outbox: Path
) -> None:
    account = make_account()
    other_device = new_browser()
    other_device.login(account.email)
    anonymous = new_browser()
    anonymous.post("/api/v1/auth/password/forgot", {"email": account.email})
    run_jobs(platform)
    token = token_from(outbox_messages(outbox, account.email)[0], "/reset-password")

    weak = anonymous.post("/api/v1/auth/password/reset", {"token": token, "new_password": "password1234"})
    assert error_code(weak) == "weak_password"
    reset = anonymous.post("/api/v1/auth/password/reset", {"token": token, "new_password": NEW_PASSWORD})
    assert reset.status_code == 200
    for device in (account.browser, other_device):
        assert error_code(device.get("/api/v1/auth/me")) == "not_authenticated"
    assert anonymous.login(account.email, PASSWORD).status_code == 401
    assert anonymous.login(account.email, NEW_PASSWORD).status_code == 200
    reuse = new_browser().post(
        "/api/v1/auth/password/reset", {"token": token, "new_password": "yet another phrase"}
    )
    assert error_code(reuse) == "invalid_token"


def test_progressive_lockout_blocks_even_the_right_password(
    make_account: Callable[..., Account],
    new_browser: Callable[[], Browser],
    owner_conn: psycopg.Connection,
    settings: Settings,
) -> None:
    account = make_account()
    attacker = new_browser()
    for _ in range(settings.lockout_threshold):
        assert attacker.login(account.email, "guess guess guess").status_code == 401
    locked = attacker.login(account.email, PASSWORD)
    assert locked.status_code == 401
    assert error_code(locked) == "invalid_credentials"
    row = owner_conn.execute(
        "SELECT failed_logins, locked_until > now() FROM users WHERE email = %s", (account.email,)
    ).fetchone()
    assert row == (settings.lockout_threshold, True)

    # Failures while locked are not counted; the first failure after the window expires doubles it.
    attacker.login(account.email, "guess guess guess")
    owner_conn.execute(
        "UPDATE users SET locked_until = now() - interval '1 second' WHERE email = %s", (account.email,)
    )
    attacker.login(account.email, "guess guess guess")
    windows = owner_conn.execute(
        "SELECT (details->>'seconds')::float FROM audit_log WHERE action = 'auth.account_locked' "
        "AND target_id = %s ORDER BY id",
        (str(account.user_id),),
    ).fetchall()
    assert [w[0] for w in windows][-2:] == [settings.lockout_base_seconds, settings.lockout_base_seconds * 2]

    owner_conn.execute(
        "UPDATE users SET locked_until = now() - interval '1 second' WHERE email = %s", (account.email,)
    )
    assert attacker.login(account.email, PASSWORD).status_code == 200
    assert owner_conn.execute(
        "SELECT failed_logins, locked_until FROM users WHERE email = %s", (account.email,)
    ).fetchone() == (0, None)


def test_change_password_rotates_current_session_and_revokes_others(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser]
) -> None:
    account = make_account()
    other = new_browser()
    other.login(account.email)
    browser = account.browser
    old_csrf = browser.csrf
    bad = browser.post(
        "/api/v1/auth/password/change", {"current_password": "not the password", "new_password": NEW_PASSWORD}
    )
    assert error_code(bad) == "invalid_password"
    changed = browser.post(
        "/api/v1/auth/password/change", {"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    )
    assert changed.status_code == 200
    new_csrf = changed.json()["csrf_token"]
    assert new_csrf != old_csrf
    assert error_code(browser.post("/api/v1/orgs", {"name": "Old token"})) == "csrf_failed"
    browser.csrf = new_csrf
    assert browser.post("/api/v1/orgs", {"name": "New token"}).status_code == 201
    assert error_code(other.get("/api/v1/auth/me")) == "not_authenticated"


def test_sessions_can_be_listed_and_revoked(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser]
) -> None:
    account = make_account()
    laptop = new_browser()
    laptop.login(account.email)
    sessions = account.browser.get("/api/v1/auth/sessions").json()
    assert len(sessions) == 2
    [current] = [s for s in sessions if s["current"]]
    [other] = [s for s in sessions if not s["current"]]
    assert current["ip"] == "203.0.113.10"
    assert account.browser.delete(f"/api/v1/auth/sessions/{other['id']}").status_code == 204
    assert error_code(laptop.get("/api/v1/auth/me")) == "not_authenticated"
    # Another user's session id is indistinguishable from a missing one.
    stranger = make_account("stranger")
    assert stranger.browser.delete(f"/api/v1/auth/sessions/{current['id']}").status_code == 404


def test_logging_in_again_replaces_the_previous_session(make_account: Callable[..., Account]) -> None:
    account = make_account()
    first_cookie = account.browser.client.cookies.get("sw_session")
    assert account.browser.login(account.email).status_code == 200
    assert account.browser.client.cookies.get("sw_session") != first_cookie
    assert len(account.browser.get("/api/v1/auth/sessions").json()) == 1


def _invalid_code(authenticator: pyotp.TOTP) -> str:
    """A 6-digit code that is not accepted in any step of the drift window."""
    now = time.time()
    valid = {authenticator.at(now + offset) for offset in (-30, 0, 30)}
    return next(code for code in (f"{n:06d}" for n in range(1000)) if code not in valid)


def test_second_factor_checks_of_a_signed_in_user_are_rate_limited(
    make_account: Callable[..., Account], settings: Settings
) -> None:
    browser = make_account().browser
    authenticator = pyotp.TOTP(browser.post("/api/v1/auth/mfa/setup").json()["secret"])
    enabled = browser.post("/api/v1/auth/mfa/enable", {"password": PASSWORD, "code": authenticator.now()})
    assert enabled.status_code == 200
    browser.csrf = enabled.json()["csrf_token"]
    # Enabling spent one attempt from the same bucket as the sign-in MFA step.
    for _ in range(int(settings.rate_limit_mfa_session.capacity) - 1):
        wrong = browser.post("/api/v1/auth/mfa/recovery-codes", {"code": _invalid_code(authenticator)})
        assert error_code(wrong) == "invalid_mfa_code"
    # Once the bucket is empty even the right code is refused, so a stolen session cannot enumerate codes.
    blocked = browser.post("/api/v1/auth/mfa/recovery-codes", {"code": authenticator.at(time.time() + 30)})
    assert blocked.status_code == 429
    assert error_code(blocked) == "rate_limited"
    disable = browser.post("/api/v1/auth/mfa/disable", {"password": PASSWORD, "code": authenticator.now()})
    assert error_code(disable) == "rate_limited"
    assert browser.get("/api/v1/auth/me").json()["user"]["mfa_enabled"] is True


def test_password_checks_of_a_signed_in_user_are_rate_limited(
    make_account: Callable[..., Account], settings: Settings, owner_conn: psycopg.Connection
) -> None:
    account = make_account()
    # Signing in spent one attempt from the account's password bucket.
    for _ in range(int(settings.rate_limit_login_account.capacity) - 1):
        wrong = account.browser.delete("/api/v1/auth/account", {"password": "not my password at all"})
        assert error_code(wrong) == "invalid_password"
    blocked = account.browser.delete("/api/v1/auth/account", {"password": PASSWORD})
    assert error_code(blocked) == "rate_limited"
    row = owner_conn.execute("SELECT deleted_at FROM users WHERE id = %s", (account.user_id,)).fetchone()
    assert row == (None,)


def test_registration_is_rate_limited_per_ip(browser: Browser, settings: Settings) -> None:
    capacity = int(settings.rate_limit_register_ip.capacity)
    for _ in range(capacity):
        register(browser, unique_email("burst"))
    limited = browser.post(
        "/api/v1/auth/register", {"email": unique_email("burst"), "password": PASSWORD, "display_name": "X"}
    )
    assert limited.status_code == 429
    assert error_code(limited) == "rate_limited"
    assert int(limited.headers["Retry-After"]) >= 1


def test_weak_and_malformed_registrations_are_rejected(browser: Browser) -> None:
    weak = browser.post(
        "/api/v1/auth/register",
        {
            "email": unique_email(),
            "password": "qwertyuiop123",  # gitleaks:allow - weak on purpose
            "display_name": "X",
        },
    )
    assert error_code(weak) == "weak_password"
    malformed = browser.post("/api/v1/auth/register", {"email": "not-an-email", "password": PASSWORD})
    assert malformed.status_code == 422
    body = malformed.json()["error"]
    assert body["code"] == "validation_error"
    assert PASSWORD not in malformed.text  # inputs are not echoed back
    assert {tuple(e["loc"]) for e in body["details"]["errors"]} >= {
        ("body", "email"),
        ("body", "display_name"),
    }
