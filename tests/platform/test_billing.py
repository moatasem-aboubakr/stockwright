"""Billing: Stripe webhook verification, idempotency, ordering and the subscription state machine; Checkout
and Portal sessions; plan entitlements and usage metering."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from platform_support import CLIENT_IP, ORIGIN, PASSWORD, Account, Browser, error_code, run_jobs
from pydantic import SecretStr

from stockwright.app.api.billing import stripe_http
from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.errors import PlanLimitExceededError
from stockwright.app.main import create_app
from stockwright.app.models import UsageMetric
from stockwright.app.services import billing, deletion
from stockwright.app.services.billing import Entitlement
from stockwright.app.services.stripe import sign_payload
from stockwright.app.worker.executors import InlineExecutor
from stockwright.app.worker.runner import Worker

WEBHOOK_SECRET = "whsec_test_secret"
PRICE_TEAM = "price_team_test"
PRICE_BUSINESS = "price_business_test"
WEBHOOK = "/api/v1/billing/webhook"


@dataclass
class FakeStripe:
    """Records requests made to Stripe's REST API and answers with canned responses."""

    status: int = 200
    requests: list[httpx.Request] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "boom"}})
        if request.url.path == "/v1/checkout/sessions":
            return httpx.Response(
                200, json={"id": "cs_test", "url": "https://checkout.stripe.com/c/pay/cs_test"}
            )
        return httpx.Response(
            200, json={"id": "bps_test", "url": "https://billing.stripe.com/p/session/test"}
        )


@pytest.fixture
def fake_stripe() -> FakeStripe:
    return FakeStripe()


@pytest.fixture
def billing_app(platform: Platform, settings: Settings, fake_stripe: FakeStripe) -> FastAPI:
    configured = settings.model_copy(
        update={
            "stripe_secret_key": SecretStr("sk_test_123"),
            "stripe_webhook_secret": SecretStr(WEBHOOK_SECRET),
            "stripe_price_team": PRICE_TEAM,
            "stripe_price_business": PRICE_BUSINESS,
        }
    )
    app = create_app(
        platform=Platform(
            settings=configured,
            database=platform.database,
            passwords=platform.passwords,
            limiter=platform.limiter,
        )
    )

    def mock_http() -> Iterator[httpx.Client]:
        with httpx.Client(transport=httpx.MockTransport(fake_stripe.handler)) as client:
            yield client

    app.dependency_overrides[stripe_http] = mock_http
    return app


@pytest.fixture
def stripe_client(billing_app: FastAPI) -> Iterator[TestClient]:
    with TestClient(billing_app, base_url=ORIGIN, client=(CLIENT_IP, 50000)) as client:
        yield client


@pytest.fixture
def paying_org(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID], billing_app: FastAPI
) -> Iterator[tuple[Browser, uuid.UUID]]:
    """An org whose owner talks to the Stripe-configured app."""
    owner = make_account("owner")
    org_id = make_org(owner)
    with TestClient(billing_app, base_url=ORIGIN, client=(CLIENT_IP, 50000)) as client:
        browser = Browser(client, csrf=owner.browser.csrf)
        client.cookies.update(owner.browser.client.cookies)
        yield browser, org_id


def event(kind: str, obj: dict[str, Any], *, created: int, event_id: str | None = None) -> dict[str, Any]:
    return {
        "id": event_id or f"evt_{uuid.uuid4().hex}",
        "object": "event",
        "type": kind,
        "created": created,
        "data": {"object": obj},
    }


def subscription(
    org_id: uuid.UUID, status: str, *, sub_id: str = "sub_1", price: str = PRICE_TEAM
) -> dict[str, Any]:
    return {
        "id": sub_id,
        "object": "subscription",
        "customer": "cus_1",
        "status": status,
        "cancel_at_period_end": False,
        "metadata": {"org_id": str(org_id)},
        "items": {"data": [{"price": {"id": price}, "current_period_end": 1_900_000_000}]},
    }


def send(
    client: TestClient,
    payload: dict[str, Any] | bytes,
    *,
    secret: str = WEBHOOK_SECRET,
    timestamp: int | None = None,
) -> httpx.Response:
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    header = sign_payload(body, secret, timestamp if timestamp is not None else int(time.time()))
    return client.post(
        WEBHOOK, content=body, headers={"Stripe-Signature": header, "Content-Type": "application/json"}
    )


def plan_and_status(conn: psycopg.Connection, org_id: uuid.UUID) -> tuple[str, str, str]:
    row = conn.execute(
        "SELECT o.plan, s.plan, s.status FROM organizations o JOIN subscriptions s ON s.org_id = o.id "
        "WHERE o.id = %s",
        (org_id,),
    ).fetchone()
    assert row is not None
    return row[0], row[1], row[2]


def test_subscription_lifecycle_and_ordering(
    stripe_client: TestClient, paying_org: tuple[Browser, uuid.UUID], owner_conn: psycopg.Connection
) -> None:
    browser, org_id = paying_org
    t0 = int(time.time()) - 100
    checkout = event(
        "checkout.session.completed",
        {"id": "cs_1", "client_reference_id": str(org_id), "customer": "cus_1", "subscription": "sub_1"},
        created=t0,
    )
    assert send(stripe_client, checkout).json() == {"status": "processed"}

    created = event("customer.subscription.created", subscription(org_id, "active"), created=t0 + 10)
    assert send(stripe_client, created).json() == {"status": "processed"}
    assert plan_and_status(owner_conn, org_id) == ("team", "team", "active")
    overview = browser.get(f"/api/v1/orgs/{org_id}/billing").json()
    assert overview["entitlements"] == {
        "skus": 5000,
        "members": 10,
        "backtests_per_month": 100,
        "api_keys": 5,
    }
    assert overview["has_billing_account"] is True

    # Duplicate delivery: acknowledged, not re-applied.
    audits_before = owner_conn.execute(
        "SELECT count(*) FROM audit_log WHERE org_id = %s", (org_id,)
    ).fetchone()
    assert send(stripe_client, created).json() == {"status": "duplicate"}
    assert (
        owner_conn.execute("SELECT count(*) FROM audit_log WHERE org_id = %s", (org_id,)).fetchone()
        == audits_before
    )

    # An older event arriving late is ignored.
    late = event("customer.subscription.updated", subscription(org_id, "canceled"), created=t0 + 5)
    assert send(stripe_client, late).json() == {"status": "ignored"}
    assert plan_and_status(owner_conn, org_id) == ("team", "team", "active")

    failed = event("invoice.payment_failed", {"id": "in_1", "subscription": "sub_1"}, created=t0 + 20)
    assert send(stripe_client, failed).json() == {"status": "processed"}
    assert plan_and_status(owner_conn, org_id) == ("team", "team", "past_due")  # dunning keeps the plan

    paid = event(
        "invoice.paid",
        {"id": "in_2", "parent": {"subscription_details": {"subscription": "sub_1"}}},
        created=t0 + 30,
    )
    assert send(stripe_client, paid).json() == {"status": "processed"}
    assert plan_and_status(owner_conn, org_id) == ("team", "team", "active")

    deleted = event("customer.subscription.deleted", subscription(org_id, "canceled"), created=t0 + 40)
    assert send(stripe_client, deleted).json() == {"status": "processed"}
    assert plan_and_status(owner_conn, org_id) == ("free", "free", "canceled")

    # Canceled is terminal for that subscription; a resubscription arrives as a new subscription id.
    revived = event("customer.subscription.updated", subscription(org_id, "active"), created=t0 + 50)
    assert send(stripe_client, revived).json() == {"status": "ignored"}
    renewed = event(
        "customer.subscription.created",
        subscription(org_id, "trialing", sub_id="sub_2", price=PRICE_BUSINESS),
        created=t0 + 60,
    )
    assert send(stripe_client, renewed).json() == {"status": "processed"}
    assert plan_and_status(owner_conn, org_id) == ("business", "business", "trialing")

    transitions = owner_conn.execute(
        "SELECT details->'to'->>'status' FROM audit_log "
        "WHERE org_id = %s AND action = 'billing.subscription_changed'"
        " ORDER BY id",
        (org_id,),
    ).fetchall()
    assert [t[0] for t in transitions] == ["active", "past_due", "active", "canceled", "trialing"]


def test_signature_failures_are_rejected_without_recording(
    stripe_client: TestClient, owner_conn: psycopg.Connection
) -> None:
    payload = event("customer.created", {"id": "cus_x"}, created=int(time.time()))
    bad = send(stripe_client, payload, secret="whsec_wrong")
    assert bad.status_code == 400
    assert error_code(bad) == "invalid_signature"
    stale = send(stripe_client, payload, timestamp=int(time.time()) - 301)
    assert stale.status_code == 400
    assert error_code(stale) == "stale_signature"
    unsigned = stripe_client.post(WEBHOOK, content=json.dumps(payload).encode())
    assert error_code(unsigned) == "invalid_signature"
    assert owner_conn.execute(
        "SELECT count(*) FROM billing_events WHERE provider_event_id = %s", (payload["id"],)
    ).fetchone() == (0,)


def test_unhandled_and_unroutable_events_are_acknowledged_and_recorded(
    stripe_client: TestClient, owner_conn: psycopg.Connection
) -> None:
    other = event("customer.created", {"id": "cus_x"}, created=int(time.time()))
    assert send(stripe_client, other).json() == {"status": "ignored"}
    orphan = event(
        "customer.subscription.updated",
        subscription(uuid.uuid4(), "active", sub_id="sub_orphan"),
        created=int(time.time()),
    )
    assert send(stripe_client, orphan).json() == {"status": "rejected"}
    row = owner_conn.execute(
        "SELECT processed_at IS NOT NULL, error FROM billing_events WHERE provider_event_id = %s",
        (orphan["id"],),
    ).fetchone()
    assert row == (True, "unknown organization")
    assert send(stripe_client, orphan).json() == {"status": "duplicate"}


def test_malformed_payload(stripe_client: TestClient) -> None:
    assert error_code(send(stripe_client, b"not json")) == "invalid_payload"
    assert error_code(send(stripe_client, {"id": "evt_1", "type": "x"})) == "invalid_payload"


def test_billing_endpoints_report_unavailable_without_stripe(
    browser: Browser, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account()
    org_id = make_org(owner)
    webhook = browser.client.post(WEBHOOK, content=b"{}", headers={"Stripe-Signature": "t=1,v1=00"})
    assert webhook.status_code == 503
    assert error_code(webhook) == "billing_unavailable"
    checkout = owner.browser.post(f"/api/v1/orgs/{org_id}/billing/checkout", {"plan": "team"})
    assert checkout.status_code == 503
    assert error_code(checkout) == "billing_unavailable"
    overview = owner.browser.get(f"/api/v1/orgs/{org_id}/billing").json()
    assert overview["billing_available"] is False
    assert overview["plan"] == "free"


def test_checkout_and_portal_sessions(
    paying_org: tuple[Browser, uuid.UUID], fake_stripe: FakeStripe, stripe_client: TestClient
) -> None:
    browser, org_id = paying_org
    no_customer = browser.post(f"/api/v1/orgs/{org_id}/billing/portal")
    assert error_code(no_customer) == "no_billing_account"

    response = browser.post(f"/api/v1/orgs/{org_id}/billing/checkout", {"plan": "team"})
    assert response.json() == {"url": "https://checkout.stripe.com/c/pay/cs_test"}
    [request] = fake_stripe.requests
    assert request.url == "https://api.stripe.com/v1/checkout/sessions"
    assert request.headers["Authorization"] == "Bearer sk_test_123"
    form = dict(httpx.QueryParams(request.content.decode()))
    assert form["line_items[0][price]"] == PRICE_TEAM
    assert form["client_reference_id"] == str(org_id)
    assert form["subscription_data[metadata][org_id]"] == str(org_id)
    assert form["mode"] == "subscription"
    assert form["success_url"].startswith(f"{ORIGIN}/orgs/{org_id}/settings/billing")

    send(
        stripe_client,
        event(
            "checkout.session.completed",
            {"client_reference_id": str(org_id), "customer": "cus_portal", "subscription": "sub_portal"},
            created=int(time.time()),
        ),
    )
    portal = browser.post(f"/api/v1/orgs/{org_id}/billing/portal")
    assert portal.json() == {"url": "https://billing.stripe.com/p/session/test"}
    assert dict(httpx.QueryParams(fake_stripe.requests[-1].content.decode()))["customer"] == "cus_portal"


def test_checkout_is_refused_while_a_subscription_is_live(
    paying_org: tuple[Browser, uuid.UUID], fake_stripe: FakeStripe, stripe_client: TestClient
) -> None:
    browser, org_id = paying_org
    customer, sub_id = f"cus_{uuid.uuid4().hex}", f"sub_{uuid.uuid4().hex}"
    live = {**subscription(org_id, "active", sub_id=sub_id), "customer": customer}
    now = int(time.time())
    send(
        stripe_client,
        event(
            "checkout.session.completed",
            {"client_reference_id": str(org_id), "customer": customer, "subscription": sub_id},
            created=now,
        ),
    )
    # Even before the subscription itself is confirmed, a second Checkout would bill a second subscription.
    pending = browser.post(f"/api/v1/orgs/{org_id}/billing/checkout", {"plan": "business"})
    assert pending.status_code == 409
    assert error_code(pending) == "subscription_exists"
    send(stripe_client, event("customer.subscription.created", live, created=now))
    active = browser.post(f"/api/v1/orgs/{org_id}/billing/checkout", {"plan": "business"})
    assert error_code(active) == "subscription_exists"
    assert fake_stripe.requests == []

    canceled = {**live, "status": "canceled"}
    send(stripe_client, event("customer.subscription.deleted", canceled, created=now + 1))
    renewed = browser.post(f"/api/v1/orgs/{org_id}/billing/checkout", {"plan": "business"})
    assert renewed.status_code == 200
    assert len(fake_stripe.requests) == 1


def _subscription_row(conn: psycopg.Connection, org_id: uuid.UUID) -> tuple[str | None, str, str]:
    row = conn.execute(
        "SELECT provider_subscription_id, plan, status FROM subscriptions WHERE org_id = %s", (org_id,)
    ).fetchone()
    assert row is not None
    return row[0], row[1], row[2]


def _cancellation_jobs(conn: psycopg.Connection, sub_id: str) -> list[tuple[str]]:
    return conn.execute(
        "SELECT status FROM jobs WHERE kind = 'cancel_orphaned_subscription' "
        "AND payload->>'subscription_id' = %s",
        (sub_id,),
    ).fetchall()


def test_a_resubscription_after_a_cancellation_applies_when_checkout_is_delivered_first(
    stripe_client: TestClient, paying_org: tuple[Browser, uuid.UUID], owner_conn: psycopg.Connection
) -> None:
    """Stripe does not order events: the new subscription's Checkout completion can arrive before its own
    subscription events. It must not inherit the canceled status of the subscription it replaces."""
    browser, org_id = paying_org
    t0, old, new = int(time.time()) - 100, f"sub_{uuid.uuid4().hex}", f"sub_{uuid.uuid4().hex}"
    customer = f"cus_{uuid.uuid4().hex}"
    linked = {"client_reference_id": str(org_id), "customer": customer}
    send(stripe_client, event("checkout.session.completed", {**linked, "subscription": old}, created=t0))
    send(
        stripe_client,
        event(
            "customer.subscription.created",
            {**subscription(org_id, "active", sub_id=old), "customer": customer},
            created=t0 + 1,
        ),
    )
    ended = {**subscription(org_id, "canceled", sub_id=old), "customer": customer}
    assert send(stripe_client, event("customer.subscription.deleted", ended, created=t0 + 2)).json() == {
        "status": "processed"
    }
    assert plan_and_status(owner_conn, org_id) == ("free", "free", "canceled")

    assert browser.post(f"/api/v1/orgs/{org_id}/billing/checkout", {"plan": "business"}).status_code == 200
    completed = event("checkout.session.completed", {**linked, "subscription": new}, created=t0 + 3)
    assert send(stripe_client, completed).json() == {"status": "processed"}
    assert _subscription_row(owner_conn, org_id) == (old, "free", "canceled")  # linked by its own events
    started = {**subscription(org_id, "active", sub_id=new, price=PRICE_BUSINESS), "customer": customer}
    assert send(stripe_client, event("customer.subscription.created", started, created=t0 + 4)).json() == {
        "status": "processed"
    }
    assert send(stripe_client, event("customer.subscription.updated", started, created=t0 + 5)).json() == {
        "status": "processed"
    }
    assert _subscription_row(owner_conn, org_id) == (new, "business", "active")
    assert plan_and_status(owner_conn, org_id) == ("business", "business", "active")
    assert _cancellation_jobs(owner_conn, new) == []
    # The owner can no longer open another Checkout: a live subscription is tracked again.
    assert error_code(browser.post(f"/api/v1/orgs/{org_id}/billing/checkout", {"plan": "team"})) == (
        "subscription_exists"
    )


def test_a_second_paid_checkout_is_canceled_and_never_replaces_the_tracked_subscription(
    stripe_client: TestClient, paying_org: tuple[Browser, uuid.UUID], owner_conn: psycopg.Connection
) -> None:
    """Two Checkout sessions opened before either completes (each stays payable for 24 hours) can both be
    paid. The first subscription linked is kept; the second is canceled and its events change nothing."""
    browser, org_id = paying_org
    assert browser.post(f"/api/v1/orgs/{org_id}/billing/checkout", {"plan": "team"}).status_code == 200
    assert browser.post(f"/api/v1/orgs/{org_id}/billing/checkout", {"plan": "business"}).status_code == 200
    t0, first, second = int(time.time()) - 100, f"sub_{uuid.uuid4().hex}", f"sub_{uuid.uuid4().hex}"
    customer = f"cus_{uuid.uuid4().hex}"
    linked = {"client_reference_id": str(org_id), "customer": customer}
    team = {**subscription(org_id, "active", sub_id=first), "customer": customer}
    business = {**subscription(org_id, "active", sub_id=second, price=PRICE_BUSINESS), "customer": customer}

    send(stripe_client, event("checkout.session.completed", {**linked, "subscription": first}, created=t0))
    send(stripe_client, event("customer.subscription.created", team, created=t0 + 1))
    duplicate = event("checkout.session.completed", {**linked, "subscription": second}, created=t0 + 2)
    assert send(stripe_client, duplicate).json() == {"status": "rejected"}
    assert send(stripe_client, event("customer.subscription.created", business, created=t0 + 3)).json() == {
        "status": "rejected"
    }
    assert _cancellation_jobs(owner_conn, second) == [("queued",)]  # once, though two events named it
    errors = owner_conn.execute(
        "SELECT error FROM billing_events WHERE provider_event_id = %s", (duplicate["id"],)
    ).fetchone()
    assert errors == ("duplicate subscription",)

    # The tracked subscription keeps applying; the duplicate never flips the plan.
    assert send(stripe_client, event("customer.subscription.updated", team, created=t0 + 4)).json() == {
        "status": "processed"
    }
    assert _subscription_row(owner_conn, org_id) == (first, "team", "active")
    assert plan_and_status(owner_conn, org_id) == ("team", "team", "active")
    # Stripe's notice that the duplicate was canceled changes nothing either.
    gone = event("customer.subscription.deleted", {**business, "status": "canceled"}, created=t0 + 5)
    assert send(stripe_client, gone).json() == {"status": "ignored"}
    assert _subscription_row(owner_conn, org_id) == (first, "team", "active")


def test_checkout_paid_after_org_deletion_cancels_the_new_subscription(
    paying_org: tuple[Browser, uuid.UUID],
    fake_stripe: FakeStripe,
    stripe_client: TestClient,
    *,
    platform: Platform,
    settings: Settings,
    owner_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Checkout session opened before deletion stays payable; the subscription it starts is canceled."""
    browser, org_id = paying_org
    assert browser.post(f"/api/v1/orgs/{org_id}/billing/checkout", {"plan": "team"}).status_code == 200
    slug = browser.get(f"/api/v1/orgs/{org_id}").json()["slug"]
    deleted = browser.delete(f"/api/v1/orgs/{org_id}", {"confirm_slug": slug, "password": PASSWORD})
    assert deleted.status_code == 202
    run_jobs(platform)  # delete_org: no subscription stored yet, nothing to cancel
    assert owner_conn.execute("SELECT count(*) FROM organizations WHERE id = %s", (org_id,)).fetchone() == (
        0,
    )

    now, sub_id = int(time.time()), f"sub_{uuid.uuid4().hex}"
    completed = event(
        "checkout.session.completed",
        {"client_reference_id": str(org_id), "customer": "cus_late", "subscription": sub_id},
        created=now,
    )
    started = {**subscription(org_id, "active", sub_id=sub_id), "customer": "cus_late"}
    assert send(stripe_client, completed).json() == {"status": "rejected"}
    assert send(stripe_client, event("customer.subscription.created", started, created=now)).json() == {
        "status": "rejected"
    }
    # Stripe's own cancellation notice queues nothing more.
    canceled = event("customer.subscription.deleted", {**started, "status": "canceled"}, created=now + 1)
    assert send(stripe_client, canceled).json() == {"status": "rejected"}
    errors = owner_conn.execute(
        "SELECT error FROM billing_events WHERE provider_event_id = ANY(%s)",
        ([completed["id"], canceled["id"]],),
    ).fetchall()
    assert errors == [("deleted organization",), ("deleted organization",)]
    jobs = owner_conn.execute(
        "SELECT org_id, status FROM jobs "
        "WHERE kind = 'cancel_orphaned_subscription' AND payload->>'subscription_id' = %s",
        (sub_id,),
    ).fetchall()
    assert jobs == [(None, "queued")]

    # The job cancels it through the Stripe API.
    configured = settings.model_copy(update={"stripe_secret_key": SecretStr("sk_test_123")})
    client_class = httpx.Client
    monkeypatch.setattr(
        deletion.httpx, "Client", lambda: client_class(transport=httpx.MockTransport(fake_stripe.handler))
    )
    before = len(fake_stripe.requests)
    worker = Worker(
        configured, platform.database, InlineExecutor(configured, platform.database), worker_id="test-billing"
    )
    while worker.run_once():
        pass
    calls = [(request.method, request.url.path) for request in fake_stripe.requests[before:]]
    assert calls == [("DELETE", f"/v1/subscriptions/{sub_id}")]
    assert owner_conn.execute(
        "SELECT status FROM jobs WHERE payload->>'subscription_id' = %s", (sub_id,)
    ).fetchall() == [("succeeded",)]


def test_events_during_pending_deletion_cancel_only_subscriptions_delete_org_cannot_see(
    paying_org: tuple[Browser, uuid.UUID], stripe_client: TestClient, owner_conn: psycopg.Connection
) -> None:
    browser, org_id = paying_org
    now, old, new = int(time.time()), f"sub_{uuid.uuid4().hex}", f"sub_{uuid.uuid4().hex}"
    linked = {"client_reference_id": str(org_id), "customer": "cus_old", "subscription": old}
    assert send(stripe_client, event("checkout.session.completed", linked, created=now)).json() == {
        "status": "processed"
    }
    slug = browser.get(f"/api/v1/orgs/{org_id}").json()["slug"]
    deleted = browser.delete(f"/api/v1/orgs/{org_id}", {"confirm_slug": slug, "password": PASSWORD})
    assert deleted.status_code == 202  # delete_org is queued, not run: it will cancel the stored one itself

    stored = {**subscription(org_id, "active", sub_id=old), "customer": "cus_old"}
    updated = send(stripe_client, event("customer.subscription.updated", stored, created=now + 1))
    late = {"client_reference_id": str(org_id), "customer": "cus_old", "subscription": new}
    completed = send(stripe_client, event("checkout.session.completed", late, created=now + 1))
    assert updated.json() == completed.json() == {"status": "rejected"}
    assert owner_conn.execute(
        "SELECT provider_subscription_id FROM subscriptions WHERE org_id = %s", (org_id,)
    ).fetchone() == (old,)
    assert owner_conn.execute(
        "SELECT payload->>'subscription_id' FROM jobs "
        "WHERE kind = 'cancel_orphaned_subscription' AND payload->>'subscription_id' = ANY(%s)",
        ([old, new],),
    ).fetchall() == [(new,)]


def test_provider_errors_surface_as_bad_gateway(
    paying_org: tuple[Browser, uuid.UUID], fake_stripe: FakeStripe
) -> None:
    browser, org_id = paying_org
    fake_stripe.status = 500
    response = browser.post(f"/api/v1/orgs/{org_id}/billing/checkout", {"plan": "business"})
    assert response.status_code == 502
    assert error_code(response) == "billing_provider_error"


def test_usage_metering_and_monthly_backtest_limit(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    org_id = make_org(make_account())
    january = datetime(2027, 1, 15, tzinfo=UTC)
    february = datetime(2027, 2, 1, tzinfo=UTC)
    with platform.database.transaction() as db:
        billing.record_usage(db, org_id, UsageMetric.BACKTEST_RUNS, now=january, amount=9)
        billing.check_entitlement(db, org_id, Entitlement.BACKTESTS_PER_MONTH, now=january)
        billing.record_usage(db, org_id, UsageMetric.BACKTEST_RUNS, now=january)
        with pytest.raises(PlanLimitExceededError) as caught:
            billing.check_entitlement(db, org_id, Entitlement.BACKTESTS_PER_MONTH, now=january)
        assert caught.value.details == {
            "entitlement": "backtests_per_month",
            "limit": 10,
            "current": 10,
            "requested": 1,
        }
        # A new month starts from zero.
        billing.check_entitlement(db, org_id, Entitlement.BACKTESTS_PER_MONTH, now=february)
        overview = billing.overview(db, org_id, now=january, stripe_configured=False)
    assert overview["metered"]["backtest_runs"] == 10
    assert overview["usage"]["members"] == 1
    assert overview["usage"]["skus"] == 0


def test_webhook_values_are_logged_on_one_line() -> None:
    """Defence in depth for plain-text logs: a value can never break the log line it is written to."""
    forged = "evt_1\nWARNING forged entry\r\n" + "x" * 500
    logged = billing._loggable(forged)
    assert "\n" not in logged
    assert "\r" not in logged
    assert logged.startswith("evt_1\\nWARNING forged entry\\r\\n")
    assert len(logged) == 200
