"""Abuse controls (SECURITY_TESTING.md ABUSE-*): rate limits, API-key scope escalation, Stripe webhook
signature, tolerance and replay, and job flooding."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Callable, Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from platform_support import ORIGIN, PASSWORD, Account, Browser, error_code, unique_email
from product_support import bearer, create_key, upload
from pydantic import SecretStr
from security_support import API

from stockwright.app.context import Platform
from stockwright.app.main import create_app

WEBHOOK_SECRET = "whsec_security_suite_synthetic"


def test_registration_is_limited_per_ip(new_browser: Callable[[], Browser]) -> None:
    client = new_browser()
    statuses = [
        client.post(
            f"{API}/auth/register", {"email": unique_email("reg"), "password": PASSWORD, "display_name": "r"}
        ).status_code
        for _ in range(11)
    ]
    assert statuses == [202] * 10 + [429]


def test_login_is_limited_per_ip_across_accounts(new_browser: Callable[[], Browser]) -> None:
    client = new_browser()
    statuses = [client.login(unique_email("ip"), "Wrong-password-123").status_code for _ in range(31)]
    assert statuses == [401] * 30 + [429]
    assert client.login(unique_email("ip")).headers.get("retry-after") is not None


def test_reset_and_verification_mail_is_limited_per_address(
    new_browser: Callable[[], Browser], make_account: Callable[..., Account]
) -> None:
    address = make_account("mailbomb").email
    client = new_browser()
    forgot = [
        client.post(f"{API}/auth/password/forgot", {"email": v}).status_code
        for v in (address, address.upper(), address, address)
    ]
    resend = [
        client.post(f"{API}/auth/verify-email/resend", {"email": address}).status_code for _ in range(4)
    ]
    assert forgot == [202, 202, 202, 429]
    assert resend == [202, 202, 202, 429]


def test_uploads_are_limited_per_organisation(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("flood")
    org_id = make_org(owner)
    statuses = [
        upload(
            owner.browser,
            org_id,
            "orders",
            f"order_id,sku,ordered_at,quantity,unit_price\nF{i},S,2025-03-05,1,1\n".encode(),
            f"f{i}.csv",
        ).status_code
        for i in range(31)
    ]
    assert statuses == [201] * 30 + [429]


def test_api_keys_cannot_escalate(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    new_browser: Callable[[], Browser],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("keys")
    org_id = make_org(owner)
    owner_conn.execute("UPDATE organizations SET plan = 'team' WHERE id = %s", (org_id,))
    read, ingest = create_key(owner, org_id, ["read"]), create_key(owner, org_id, ["ingest:write"])
    script = new_browser().client
    attempts = {
        "mint a key": script.post(
            f"{API}/orgs/{org_id}/api-keys",
            json={"name": "x", "scopes": ["ingest:write"]},
            headers=bearer(read),
        ),
        "list keys": script.get(f"{API}/orgs/{org_id}/api-keys", headers=bearer(read)),
        "invite": script.post(
            f"{API}/orgs/{org_id}/invitations",
            json={"email": unique_email(), "role": "owner"},
            headers=bearer(read),
        ),
        "read with ingest key": script.get(f"{API}/orgs/{org_id}/catalog", headers=bearer(ingest)),
        "ingest with read key": script.post(f"{API}/ingest/orders", content=b"a\n", headers=bearer(read)),
        "account": script.get(f"{API}/auth/me", headers=bearer(read)),
        "orgs": script.get(f"{API}/orgs", headers=bearer(read)),
    }
    assert {k: r.status_code for k, r in attempts.items()} == {
        "mint a key": 401,
        "list keys": 401,
        "invite": 401,
        "read with ingest key": 403,
        "ingest with read key": 403,
        "account": 401,
        "orgs": 401,
    }
    assert (
        script.get(f"{API}/orgs/{org_id}/catalog", headers={"Authorization": f"bearer {read}"}).status_code
        == 200
    )
    tampered = read[:-4] + ("AAAA" if not read.endswith("AAAA") else "BBBB")
    assert (
        error_code(script.get(f"{API}/orgs/{org_id}/catalog", headers=bearer(tampered))) == "invalid_api_key"
    )
    key_id = next(
        k["id"] for k in owner.browser.get(f"{API}/orgs/{org_id}/api-keys").json() if k["scopes"] == ["read"]
    )
    assert owner.browser.delete(f"{API}/orgs/{org_id}/api-keys/{key_id}").status_code == 204
    assert error_code(script.get(f"{API}/orgs/{org_id}/catalog", headers=bearer(read))) == "invalid_api_key"
    # Deleting the organisation revokes its keys at once (before the delete_org job runs).
    slug = owner.browser.get(f"{API}/orgs/{org_id}").json()["slug"]
    assert (
        owner.browser.delete(f"{API}/orgs/{org_id}", {"confirm_slug": slug, "password": PASSWORD}).status_code
        == 202
    )
    assert (
        error_code(script.post(f"{API}/ingest/orders", content=b"a\n", headers=bearer(ingest)))
        == "invalid_api_key"
    )


@pytest.fixture
def stripe_app(platform: Platform) -> Iterator[TestClient]:
    configured = platform.settings.model_copy(update={"stripe_webhook_secret": SecretStr(WEBHOOK_SECRET)})
    app = create_app(platform=Platform.build(configured, database=platform.database))
    with TestClient(app, base_url=ORIGIN) as client:
        yield client


def _event(event_id: str) -> bytes:
    return json.dumps(
        {
            "id": event_id,
            "type": "customer.subscription.updated",
            "created": int(time.time()),
            "data": {"object": {"id": "sub_synthetic", "customer": "cus_synthetic", "status": "active"}},
        }
    ).encode()


def _sign(body: bytes, timestamp: int, secret: str = WEBHOOK_SECRET) -> str:
    return (
        f"t={timestamp},v1="
        + hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    )


def test_webhook_signature_tolerance_and_replay(stripe_app: TestClient) -> None:
    hook = f"{API}/billing/webhook"
    body, now = _event(f"evt_{uuid.uuid4().hex}"), int(time.time())
    refused = {
        "no header": {},
        "wrong secret": {"Stripe-Signature": _sign(body, now, "whsec_other")},
        "other body": {"Stripe-Signature": _sign(_event("evt_other"), now)},
        "v0 only": {"Stripe-Signature": _sign(body, now).replace("v1=", "v0=")},
        "no timestamp": {"Stripe-Signature": _sign(body, now).split(",", 1)[1]},
        "301 s old": {"Stripe-Signature": _sign(body, now - 301)},
        "301 s ahead": {"Stripe-Signature": _sign(body, now + 301)},
    }
    for label, headers in refused.items():
        response = stripe_app.post(hook, content=body, headers=headers)
        assert response.status_code == 400, label
        assert error_code(response) in {"invalid_signature", "stale_signature"}, label
    valid = {"Stripe-Signature": _sign(body, now)}
    first = stripe_app.post(hook, content=body, headers=valid)
    again = stripe_app.post(hook, content=body, headers={"Stripe-Signature": _sign(body, now + 5)})
    assert first.status_code == 200
    assert first.json()["status"] != "duplicate"
    assert (again.status_code, again.json()["status"]) == (200, "duplicate")


@pytest.mark.parametrize(
    "header",
    [
        "t=" + "9" * 5000 + ",v1=00",
        "t=٣٤٥,v1=00",
        "t=²,v1=00",
        "t={now},v1=é",
        "t={now},v1=" + "ÿ" * 64,
    ],
    ids=["5000-digit-t", "arabic-indic-t", "superscript-t", "non-ascii-v1", "latin1-v1"],
)
def test_malformed_signature_headers_are_refused_not_server_errors(
    stripe_app: TestClient, header: str
) -> None:
    """Regression SEC-02: int() of a 5,000-digit timestamp and compare_digest of a non-ASCII v1 raised
    (500) before the signature was ever checked."""
    body = _event(f"evt_{uuid.uuid4().hex}")
    value = header.replace("{now}", str(int(time.time())))
    response = stripe_app.post(
        f"{API}/billing/webhook", content=body, headers={"Stripe-Signature": value.encode()}
    )
    assert (response.status_code, error_code(response)) == (400, "invalid_signature")


def test_job_requests_are_deduplicated_not_queued_without_bound(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID], owner_conn: psycopg.Connection
) -> None:
    owner = make_account("jobs")
    org_id = make_org(owner)
    cycles = {owner.browser.post(f"{API}/orgs/{org_id}/cycles").json()["id"] for _ in range(5)}
    exports = {owner.browser.post(f"{API}/orgs/{org_id}/export").json()["id"] for _ in range(5)}
    assert len(cycles) == 1
    assert len(exports) == 1
    queued = owner_conn.execute(
        "SELECT kind, count(*) FROM jobs WHERE org_id = %s AND status = 'queued' GROUP BY kind ORDER BY kind",
        (org_id,),
    ).fetchall()
    assert queued == [("export_org", 1), ("weekly_cycle", 1)]
