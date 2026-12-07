"""Billing: plan and usage, Stripe Checkout/Portal sessions, and the Stripe webhook."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel

from stockwright.app.api.deps import AdminAccess, DbDep, NowDep, OwnerAccess, SettingsDep
from stockwright.app.models import Plan
from stockwright.app.services import billing
from stockwright.app.services.stripe import StripeClient

router = APIRouter(tags=["billing"])


def stripe_http() -> Iterator[httpx.Client]:
    """The HTTP client used for Stripe calls (overridden in tests with a mock transport)."""
    with httpx.Client() as client:
        yield client


def stripe_client(settings: SettingsDep, http: Annotated[httpx.Client, Depends(stripe_http)]) -> StripeClient:
    if not settings.stripe_configured:
        raise billing.billing_unavailable()
    return StripeClient(settings, http)


StripeDep = Annotated[StripeClient, Depends(stripe_client)]


class BillingOverview(BaseModel):
    plan: Plan
    status: str
    current_period_end: datetime | None
    cancel_at_period_end: bool
    billing_available: bool
    has_billing_account: bool
    entitlements: dict[str, int]
    usage: dict[str, int]
    metered: dict[str, int]
    period: date


class CheckoutRequest(BaseModel):
    plan: Literal["team", "business"]


class RedirectResponse(BaseModel):
    url: str


class WebhookAck(BaseModel):
    status: str


@router.get("/orgs/{org_id}/billing", response_model=BillingOverview)
def get_billing(access: AdminAccess, db: DbDep, settings: SettingsDep, now: NowDep) -> BillingOverview:
    return BillingOverview.model_validate(
        billing.overview(db, access.org_id, now=now, stripe_configured=settings.stripe_configured)
    )


@router.post("/orgs/{org_id}/billing/checkout", response_model=RedirectResponse)
def checkout(
    body: CheckoutRequest, access: OwnerAccess, db: DbDep, settings: SettingsDep, stripe: StripeDep
) -> RedirectResponse:
    return RedirectResponse(url=billing.start_checkout(db, settings, stripe, access, Plan(body.plan)))


@router.post("/orgs/{org_id}/billing/portal", response_model=RedirectResponse)
def portal(access: OwnerAccess, db: DbDep, settings: SettingsDep, stripe: StripeDep) -> RedirectResponse:
    return RedirectResponse(url=billing.open_portal(db, settings, stripe, access))


async def raw_body(request: Request) -> bytes:
    """The exact bytes Stripe signed (parsing first would break the signature)."""
    return await request.body()


@router.post("/billing/webhook", response_model=WebhookAck)
def stripe_webhook(
    payload: Annotated[bytes, Depends(raw_body)],
    db: DbDep,
    settings: SettingsDep,
    now: NowDep,
    stripe_signature: Annotated[str | None, Header()] = None,
) -> WebhookAck:
    outcome = billing.handle_webhook(db, settings, payload, stripe_signature, now=now)
    return WebhookAck(status=outcome.status)
