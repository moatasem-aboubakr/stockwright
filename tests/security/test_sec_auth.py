"""Authentication abuse cases (SECURITY_TESTING.md AUTHN-*): enumeration, lockout, session fixation and
revocation, MFA bypass attempts, password-reset token reuse and expiry."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable

import psycopg
import pyotp
import pytest
from platform_support import (
    ORIGIN,
    PASSWORD,
    Account,
    Browser,
    error_code,
    outbox_messages,
    run_jobs,
    token_from,
    unique_email,
)
from security_support import API, EXPECTED, Access, error_code_or_none, fill, send

from stockwright.app.context import Platform
from stockwright.app.models import Role


def test_login_register_forgot_and_resend_do_not_reveal_accounts(
    browser: Browser, make_account: Callable[..., Account]
) -> None:
    known = make_account("known").email
    unknown = unique_email("nobody")
    pairs = {
        "login": [
            browser.post(f"{API}/auth/login", {"email": e, "password": "Wrong-password-123"})
            for e in (known, unknown)
        ],
        "register": [
            browser.post(f"{API}/auth/register", {"email": e, "password": PASSWORD, "display_name": "x"})
            for e in (known, unknown)
        ],
        "forgot": [browser.post(f"{API}/auth/password/forgot", {"email": e}) for e in (known, unknown)],
        "resend": [browser.post(f"{API}/auth/verify-email/resend", {"email": e}) for e in (known, unknown)],
    }
    for name, (a, b) in pairs.items():
        assert (a.status_code, a.content) == (b.status_code, b.content), name


def test_lockout_refuses_even_the_right_password_with_the_same_answer(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser]
) -> None:
    account = make_account("lockout")
    attacker = new_browser()
    wrong = [attacker.login(account.email, "Wrong-password-123") for _ in range(5)]
    right = attacker.login(account.email)
    assert {r.status_code for r in wrong} == {401}
    assert (right.status_code, right.content) == (wrong[0].status_code, wrong[0].content)


def test_per_account_bucket_is_shared_by_case_and_space_variants(new_browser: Callable[[], Browser]) -> None:
    address = unique_email("bucket")
    client = new_browser()
    variants = [address, address.upper(), f"  {address.title()} "]
    statuses = [
        client.post(
            f"{API}/auth/login", {"email": variants[i % 3], "password": "Wrong-password-123"}
        ).status_code
        for i in range(11)
    ]
    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429


def test_a_planted_session_cookie_is_replaced_and_dead(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser], settings: object
) -> None:
    account = make_account("fixation")
    victim = new_browser()
    # A cookie the attacker obtained earlier (their own live session), planted in the victim's browser.
    attacker = new_browser()
    assert attacker.login(account.email).status_code == 200
    planted = attacker.client.cookies.get("sw_session")
    response = victim.client.post(
        f"{API}/auth/login",
        json={"email": account.email, "password": PASSWORD},
        headers={"Origin": ORIGIN, "Cookie": f"sw_session={planted}"},
    )
    assert response.status_code == 200
    issued = response.cookies.get("sw_session")
    assert issued
    assert issued != planted
    # The session the browser carried at login was revoked, so the attacker's copy is now useless.
    assert attacker.get(f"{API}/auth/me").status_code == 401


def test_revocation_and_logout_are_server_side(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser]
) -> None:
    account = make_account("revoke")
    other = new_browser()
    assert other.login(account.email).status_code == 200
    other_id = next(s["id"] for s in other.get(f"{API}/auth/sessions").json() if s["current"])
    assert account.browser.delete(f"{API}/auth/sessions/{other_id}").status_code == 204
    assert other.get(f"{API}/auth/me").status_code == 401
    stranger = make_account("stranger")
    foreign_id = next(s["id"] for s in stranger.browser.get(f"{API}/auth/sessions").json() if s["current"])
    assert error_code(account.browser.delete(f"{API}/auth/sessions/{foreign_id}")) == "session_not_found"
    assert stranger.browser.get(f"{API}/auth/me").status_code == 200
    copy = new_browser()
    copy.client.cookies.set("sw_session", account.browser.client.cookies.get("sw_session"))
    assert account.browser.post(f"{API}/auth/logout").status_code == 204
    assert copy.get(f"{API}/auth/me").status_code == 401


def _enable_mfa(account: Account) -> tuple[pyotp.TOTP, list[str]]:
    secret = account.browser.post(f"{API}/auth/mfa/setup").json()["secret"]
    totp = pyotp.TOTP(secret)
    enabled = account.browser.post(f"{API}/auth/mfa/enable", {"password": PASSWORD, "code": totp.now()})
    assert enabled.status_code == 200, enabled.text
    account.browser.csrf = enabled.json()["csrf_token"]
    return totp, enabled.json()["recovery_codes"]


def test_a_stolen_session_cannot_enrol_its_own_authenticator_without_the_password(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser]
) -> None:
    """AUTHN-18: the holder of a session cookie and CSRF token, without the password, cannot turn on MFA
    with an authenticator of their own (and so receive the recovery codes and lock the owner out)."""
    account = make_account("enrol")
    stolen = account.browser
    totp = pyotp.TOTP(stolen.post(f"{API}/auth/mfa/setup").json()["secret"])
    assert stolen.post(f"{API}/auth/mfa/enable", {"code": totp.now()}).status_code == 422
    wrong = stolen.post(f"{API}/auth/mfa/enable", {"password": "not the password at all", "code": totp.now()})
    assert error_code(wrong) == "invalid_password"
    assert "recovery_codes" not in wrong.json()
    assert stolen.get(f"{API}/auth/me").json()["user"]["mfa_enabled"] is False
    owner = new_browser()
    assert owner.login(account.email).json()["mfa_required"] is False
    assert owner.get(f"{API}/auth/me").status_code == 200


def test_enabling_mfa_rotates_the_session_and_ends_every_other_one(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser]
) -> None:
    """AUTHN-19: sessions created before MFA was turned on (an attacker's, or a copy of the current cookie)
    do not outlive it, as after a password change."""
    account = make_account("enable-revokes")
    older = new_browser()
    assert older.login(account.email).status_code == 200
    copy = new_browser()
    copy.client.cookies.set("sw_session", account.browser.client.cookies.get("sw_session"))
    copy.csrf = account.browser.csrf
    browser = account.browser
    totp = pyotp.TOTP(browser.post(f"{API}/auth/mfa/setup").json()["secret"])
    enabled = browser.post(f"{API}/auth/mfa/enable", {"password": PASSWORD, "code": totp.now()})
    assert enabled.status_code == 200, enabled.text
    for stale in (older, copy):
        me = stale.get(f"{API}/auth/me")
        assert me.status_code == 401
        assert error_code(me) == "not_authenticated"
        assert stale.post(f"{API}/orgs", {"name": "Stale"}).status_code in (401, 403)
    new_csrf = enabled.json()["csrf_token"]
    assert new_csrf != browser.csrf
    assert error_code(browser.post(f"{API}/orgs", {"name": "Old token"})) == "csrf_failed"
    browser.csrf = new_csrf
    assert browser.get(f"{API}/auth/me").status_code == 200
    assert browser.post(f"{API}/orgs", {"name": "After enable"}).status_code == 201


def test_a_stolen_session_cannot_delete_an_organisation_without_reauthenticating(
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    platform: Platform,
    owner_conn: psycopg.Connection,
) -> None:
    """AUTHN-20: the slug any member can read is a typo guard, not authorisation. Deleting the organisation
    (irreversible: the cascade removes every tenant row) needs the owner's password and, with MFA on, a code,
    as account deletion does."""
    owner = make_account("org-delete")
    totp, _ = _enable_mfa(owner)
    org_id = make_org(owner, name="Victim Shop")
    stolen = owner.browser
    slug = stolen.get(f"{API}/orgs/{org_id}").json()["slug"]
    url = f"{API}/orgs/{org_id}"
    assert stolen.delete(url, {"confirm_slug": slug}).status_code == 422
    assert error_code(stolen.delete(url, {"confirm_slug": slug, "password": "not the password"})) == (
        "invalid_password"
    )
    assert error_code(stolen.delete(url, {"confirm_slug": slug, "password": PASSWORD})) == "invalid_mfa_code"
    assert error_code(stolen.delete(url, {"confirm_slug": "not-it", "password": PASSWORD})) == (
        "confirmation_mismatch"
    )
    run_jobs(platform)
    assert stolen.get(url).status_code == 200
    assert owner_conn.execute("SELECT count(*) FROM organizations WHERE id = %s", (org_id,)).fetchone() == (
        1,
    )
    # The owner, who knows the password and holds the second factor, can still delete it.
    accepted = stolen.delete(url, {"confirm_slug": slug, "password": PASSWORD, "code": _next_step_code(totp)})
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["kind"] == "delete_org"


def _next_step_code(totp: pyotp.TOTP) -> str:
    """The code of the next 30-second step (accepted within the ±1 step drift, never used before)."""
    return str(totp.at(time.time() + 30))


def test_a_pending_mfa_session_opens_nothing_but_the_mfa_step(
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    new_browser: Callable[[], Browser],
) -> None:
    account = make_account("pending")
    org_id = make_org(account)
    _enable_mfa(account)
    pending = new_browser()
    assert pending.login(account.email).json()["mfa_required"] is True
    values = {"org_id": str(org_id), "sku": "S"} | {
        k: str(uuid.uuid4())
        for k in (
            "session_id",
            "user_id",
            "invitation_id",
            "job_id",
            "key_id",
            "upload_id",
            "backtest_id",
            "model_id",
            "run_id",
            "proposal_id",
        )
    }
    checked = 0
    for (method, template), rule in EXPECTED.items():
        if rule.access not in (Access.SIGNED_IN, Access.ORG):
            continue
        response = send(pending, method, fill(template, values), {} if method != "GET" else None)
        assert response.status_code == 401, (method, template, response.text)
        assert error_code_or_none(response) == "mfa_required", (method, template)
        checked += 1
    assert checked >= 60
    # The two sign-in-flow endpoints do accept it.
    assert (
        error_code(send(pending, "POST", f"{API}/auth/login/mfa", {"code": "000000"})) == "invalid_mfa_code"
    )


def test_mfa_codes_cannot_be_replayed_or_reused(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser]
) -> None:
    account = make_account("replay")
    totp, recovery = _enable_mfa(account)
    first = new_browser()
    first.login(account.email)
    pending_token = first.client.cookies.get("sw_session")
    code = _next_step_code(totp)
    done = first.post(f"{API}/auth/login/mfa", {"code": code})
    assert done.status_code == 200
    assert first.client.cookies.get("sw_session") != pending_token  # rotated on MFA completion
    second = new_browser()
    second.login(account.email)
    assert error_code(second.post(f"{API}/auth/login/mfa", {"code": code})) == "invalid_mfa_code"
    assert second.post(f"{API}/auth/login/mfa", {"recovery_code": recovery[0]}).status_code == 200
    third = new_browser()
    third.login(account.email)
    for variant in (recovery[0], recovery[0].upper(), recovery[0].replace("-", " ")):
        assert (
            error_code(third.post(f"{API}/auth/login/mfa", {"recovery_code": variant})) == "invalid_mfa_code"
        )


@pytest.mark.parametrize("code", ["\uff11\uff12\uff13\uff14\uff15\uff16", "١٢٣٤٥٦", "12345٣", "²³¹456"])
def test_non_ascii_digits_are_an_invalid_code_not_a_server_error(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser], code: str
) -> None:
    """Regression SEC-02: str.isdigit() accepts other scripts' digits; hmac.compare_digest then raised
    TypeError on the non-ASCII str (500) on /auth/login/mfa and on every re-authentication endpoint."""
    account = make_account("digits")
    _enable_mfa(account)
    pending = new_browser()
    pending.login(account.email)
    response = pending.post(f"{API}/auth/login/mfa", {"code": code})
    assert (response.status_code, error_code(response)) == (401, "invalid_mfa_code")
    regenerate = account.browser.post(f"{API}/auth/mfa/recovery-codes", {"code": code})
    assert (regenerate.status_code, error_code(regenerate)) == (400, "invalid_mfa_code")


def test_second_factor_guessing_is_rate_limited(
    make_account: Callable[..., Account], new_browser: Callable[[], Browser]
) -> None:
    account = make_account("guess")
    _enable_mfa(account)
    pending = new_browser()
    pending.login(account.email)
    statuses = [pending.post(f"{API}/auth/login/mfa", {"code": f"{i:06d}"}).status_code for i in range(12)]
    # 10 per user per 10 minutes, shared with the enrolment above: at most 10 guesses, then only 429.
    first_refusal = statuses.index(429)
    assert first_refusal <= 10
    assert set(statuses[first_refusal:]) == {429}


def test_reset_tokens_are_single_use_expire_and_end_sessions(
    platform: Platform,
    make_account: Callable[..., Account],
    new_browser: Callable[[], Browser],
    owner_conn: psycopg.Connection,
) -> None:
    account = make_account("reset")
    anonymous = new_browser()
    anonymous.post(f"{API}/auth/password/forgot", {"email": account.email})
    run_jobs(platform)
    token = token_from(
        outbox_messages(platform.settings.email_outbox_dir, account.email)[-1], "/reset-password"
    )
    used = anonymous.post(
        f"{API}/auth/password/reset", {"token": token, "new_password": "A-new-synthetic-phrase-1"}
    )
    assert used.status_code == 200
    assert (
        error_code(
            anonymous.post(
                f"{API}/auth/password/reset", {"token": token, "new_password": "Another-phrase-22"}
            )
        )
        == "invalid_token"
    )
    assert account.browser.get(f"{API}/auth/me").status_code == 401  # every session ended by the reset

    anonymous.post(f"{API}/auth/password/forgot", {"email": account.email})
    run_jobs(platform)
    fresh = token_from(
        outbox_messages(platform.settings.email_outbox_dir, account.email)[-1], "/reset-password"
    )
    owner_conn.execute(
        "UPDATE one_time_tokens SET expires_at = now() - interval '1 second' "
        "WHERE purpose = 'reset_password' AND used_at IS NULL"
    )
    expired = anonymous.post(
        f"{API}/auth/password/reset",
        {"token": fresh, "new_password": "Third-synthetic-phrase-3"},  # gitleaks:allow - synthetic password
    )
    assert error_code(expired) == "invalid_token"
    lifetime = owner_conn.execute(
        "SELECT max(expires_at - created_at) FROM one_time_tokens WHERE purpose = 'reset_password'"
    ).fetchone()
    assert lifetime is not None
    assert lifetime[0].total_seconds() == pytest.approx(60 * 60, abs=5)


def test_role_cannot_be_chosen_when_accepting_an_invitation(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner, invitee = make_account("inviter"), make_account("invitee")
    org_id = make_org(owner)
    assert (
        owner.browser.post(
            f"{API}/orgs/{org_id}/invitations", {"email": invitee.email, "role": "viewer"}
        ).status_code
        == 201
    )
    run_jobs(platform)
    token = token_from(
        outbox_messages(platform.settings.email_outbox_dir, invitee.email)[-1], "/invitations/accept"
    )
    accepted = invitee.browser.post(
        f"{API}/invitations/accept", {"token": token, "role": "owner", "org_id": str(uuid.uuid4())}
    )
    assert accepted.status_code == 200
    roles = {m["email"]: m["role"] for m in owner.browser.get(f"{API}/orgs/{org_id}/members").json()}
    assert roles[invitee.email] == Role.VIEWER.value
