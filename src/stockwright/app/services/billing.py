"""Plans, entitlements, usage metering and the subscription state machine."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.db import bind_tenant
from stockwright.app.email import app_link
from stockwright.app.errors import (
    BadRequestError,
    ConflictError,
    PlanLimitExceededError,
    ServiceUnavailableError,
)
from stockwright.app.models import (
    ApiKey,
    AuditLog,
    BillingEvent,
    Job,
    JobStatus,
    Membership,
    OneTimeToken,
    Organization,
    Plan,
    Product,
    Subscription,
    SubscriptionStatus,
    TokenPurpose,
    Usage,
    UsageMetric,
)
from stockwright.app.services import audit
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.jobs import enqueue
from stockwright.app.services.stripe import StripeClient, verify_signature

logger = logging.getLogger(__name__)


class Entitlement(StrEnum):
    SKUS = "skus"
    MEMBERS = "members"
    BACKTESTS_PER_MONTH = "backtests_per_month"
    API_KEYS = "api_keys"


@dataclass(frozen=True, slots=True)
class Entitlements:
    skus: int
    members: int
    backtests_per_month: int
    api_keys: int

    def limit(self, entitlement: Entitlement) -> int:
        value: int = getattr(self, entitlement.value)
        return value


PLAN_ENTITLEMENTS: dict[Plan, Entitlements] = {
    Plan.FREE: Entitlements(skus=500, members=2, backtests_per_month=10, api_keys=1),
    Plan.TEAM: Entitlements(skus=5_000, members=10, backtests_per_month=100, api_keys=5),
    Plan.BUSINESS: Entitlements(skus=20_000, members=50, backtests_per_month=1_000, api_keys=20),
}
PAID_PLANS = (Plan.TEAM, Plan.BUSINESS)
# Statuses under which the subscribed plan's entitlements apply; past_due keeps them during dunning.
_ENTITLED_STATUSES = frozenset(
    {SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING, SubscriptionStatus.PAST_DUE}
)


def billing_unavailable() -> ServiceUnavailableError:
    return ServiceUnavailableError("billing_unavailable", "Billing is not configured on this deployment.")


def month_start(moment: datetime) -> date:
    return moment.astimezone(UTC).date().replace(day=1)


def org_plan(db: Session, org_id: uuid.UUID) -> Plan:
    return Plan(db.scalars(select(Organization.plan).where(Organization.id == org_id)).one())


def usage_value(db: Session, org_id: uuid.UUID, metric: UsageMetric, period: date) -> int:
    value = db.scalars(
        select(Usage.value).where(
            Usage.org_id == org_id, Usage.period == period, Usage.metric == metric.value
        )
    ).one_or_none()
    return int(value or 0)


def record_usage(
    db: Session, org_id: uuid.UUID, metric: UsageMetric, *, now: datetime, amount: int = 1
) -> None:
    statement = insert(Usage).values(
        org_id=org_id, period=month_start(now), metric=metric.value, value=amount
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["org_id", "period", "metric"],
            set_={"value": Usage.value + statement.excluded.value},
        )
    )


def current_count(db: Session, org_id: uuid.UUID, entitlement: Entitlement, *, now: datetime) -> int:
    """How much of ``entitlement`` the organisation uses now. Counting SKUs binds the tenant for this
    transaction (products are an RLS table)."""
    match entitlement:
        case Entitlement.MEMBERS:
            members = db.scalar(
                select(func.count()).select_from(Membership).where(Membership.org_id == org_id)
            )
            pending = db.scalar(
                select(func.count())
                .select_from(OneTimeToken)
                .where(
                    OneTimeToken.org_id == org_id,
                    OneTimeToken.purpose == TokenPurpose.INVITE.value,
                    OneTimeToken.used_at.is_(None),
                    OneTimeToken.expires_at > now,
                )
            )
            return int(members or 0) + int(pending or 0)
        case Entitlement.API_KEYS:
            return int(
                db.scalar(
                    select(func.count())
                    .select_from(ApiKey)
                    .where(ApiKey.org_id == org_id, ApiKey.revoked_at.is_(None))
                )
                or 0
            )
        case Entitlement.BACKTESTS_PER_MONTH:
            return usage_value(db, org_id, UsageMetric.BACKTEST_RUNS, month_start(now))
        case Entitlement.SKUS:
            bind_tenant(db, org_id)
            return int(
                db.scalar(select(func.count()).select_from(Product).where(Product.org_id == org_id)) or 0
            )


def ensure_within_limit(
    db: Session, org_id: uuid.UUID, entitlement: Entitlement, *, current: int, requested: int = 1
) -> None:
    limit = PLAN_ENTITLEMENTS[org_plan(db, org_id)].limit(entitlement)
    if current + requested > limit:
        raise PlanLimitExceededError(entitlement.value, limit, current, requested)


def check_entitlement(
    db: Session, org_id: uuid.UUID, entitlement: Entitlement, *, now: datetime, requested: int = 1
) -> None:
    """Raise ``plan_limit_exceeded`` if adding ``requested`` units would exceed the plan (call before
    enqueueing work)."""
    ensure_within_limit(
        db, org_id, entitlement, current=current_count(db, org_id, entitlement, now=now), requested=requested
    )


def overview(db: Session, org_id: uuid.UUID, *, now: datetime, stripe_configured: bool) -> dict[str, Any]:
    plan = org_plan(db, org_id)
    subscription = db.get_one(Subscription, org_id)
    period = month_start(now)
    return {
        "plan": plan.value,
        "status": subscription.status,
        "current_period_end": subscription.current_period_end,
        "cancel_at_period_end": subscription.cancel_at_period_end,
        "billing_available": stripe_configured,
        "has_billing_account": subscription.provider_customer_id is not None,
        "entitlements": asdict(PLAN_ENTITLEMENTS[plan]),
        "usage": {e.value: current_count(db, org_id, e, now=now) for e in Entitlement},
        "metered": {m.value: usage_value(db, org_id, m, period) for m in UsageMetric},
        "period": period,
    }


# --- Stripe Checkout and Customer Portal --------------------------------------------------------------


def _billing_page(settings: Settings, org_id: uuid.UUID, checkout: str | None) -> str:
    link = app_link(settings, f"/orgs/{org_id}/settings/billing")
    return f"{link}?checkout={checkout}" if checkout else link


def start_checkout(
    db: Session, settings: Settings, stripe: StripeClient, access: OrgAccess, plan: Plan
) -> str:
    """Create a Stripe Checkout session for ``plan``; returns the URL to redirect the owner to."""
    price = settings.stripe_price_for(plan.value)
    if price is None:
        raise billing_unavailable()
    subscription = db.get_one(Subscription, access.org_id)
    if (
        subscription.provider_subscription_id is not None
        and subscription.status != SubscriptionStatus.CANCELED.value
    ):
        # A second Checkout would create a second Stripe subscription billed alongside the first; plan
        # changes, payment fixes and cancellation of a live subscription go through the Customer Portal.
        raise ConflictError(
            "subscription_exists",
            "This organisation already has a subscription; manage it in the billing portal.",
        )
    url = stripe.create_checkout_session(
        org_id=access.org_id,
        price_id=price,
        customer_id=subscription.provider_customer_id,
        success_url=_billing_page(settings, access.org_id, "success"),
        cancel_url=_billing_page(settings, access.org_id, "canceled"),
    )
    audit.record(
        db,
        audit.AuditAction.BILLING_CHECKOUT_STARTED,
        actor=access.actor,
        org_id=access.org_id,
        target_type="organization",
        target_id=access.org_id,
        details={"plan": plan.value},
    )
    return url


def open_portal(db: Session, settings: Settings, stripe: StripeClient, access: OrgAccess) -> str:
    subscription = db.get_one(Subscription, access.org_id)
    if subscription.provider_customer_id is None:
        raise ConflictError(
            "no_billing_account", "This organisation has no billing account yet; choose a plan first."
        )
    url = stripe.create_portal_session(
        customer_id=subscription.provider_customer_id, return_url=_billing_page(settings, access.org_id, None)
    )
    audit.record(
        db,
        audit.AuditAction.BILLING_PORTAL_OPENED,
        actor=access.actor,
        org_id=access.org_id,
        target_type="organization",
        target_id=access.org_id,
    )
    return url


# --- Stripe webhooks -------------------------------------------------------------------------------------

_STATUS_MAP = {
    "active": SubscriptionStatus.ACTIVE,
    "trialing": SubscriptionStatus.TRIALING,
    "past_due": SubscriptionStatus.PAST_DUE,
    "unpaid": SubscriptionStatus.PAST_DUE,
    "canceled": SubscriptionStatus.CANCELED,
    "incomplete_expired": SubscriptionStatus.CANCELED,
    "paused": SubscriptionStatus.CANCELED,
}


class EventRejectedError(Exception):
    """A well-formed event that cannot be applied; recorded with the reason and acknowledged."""


class DeletedOrganizationError(EventRejectedError):
    """The event names an organisation that was deleted here, or is being deleted.

    A Checkout session opened before the deletion stays payable for up to 24 hours, so a subscription can
    start after ``delete_org`` canceled the stored one; ``subscription_id`` is that live subscription
    (``None`` when the event needs no cancellation, e.g. it reports one already canceled).
    """

    def __init__(self, subscription_id: str | None) -> None:
        super().__init__("deleted organization")
        self.subscription_id = subscription_id


class DuplicateSubscriptionError(EventRejectedError):
    """The event starts or updates a second live subscription while another one is tracked.

    A Checkout session stays payable for 24 hours, so an owner can pay an abandoned session after a later one,
    or two owners can pay one each. The first subscription linked to the organisation is kept, and the
    newcomer ``subscription_id`` is canceled so the merchant is never billed twice.
    """

    def __init__(self, subscription_id: str) -> None:
        super().__init__("duplicate subscription")
        self.subscription_id = subscription_id


CANCEL_ORPHANED_SUBSCRIPTION = "cancel_orphaned_subscription"


def _loggable(value: object) -> str:
    """A webhook value as a log field, with line breaks escaped and the length capped.

    Payloads are signature-checked and JSON logs escape them; this keeps plain-text log mode safe too.
    """
    return str(value).replace("\r", "\\r").replace("\n", "\\n")[:200]


@dataclass(frozen=True, slots=True)
class WebhookOutcome:
    status: str  # processed | duplicate | ignored | rejected
    detail: str | None = None


def handle_webhook(
    db: Session, settings: Settings, payload: bytes, signature: str | None, *, now: datetime
) -> WebhookOutcome:
    if settings.stripe_webhook_secret is None:
        raise billing_unavailable()
    verify_signature(
        payload,
        signature,
        settings.stripe_webhook_secret.get_secret_value(),
        tolerance_seconds=settings.stripe_webhook_tolerance_seconds,
        now=now.timestamp(),
    )
    event = _parse_event(payload)
    inserted = db.execute(
        insert(BillingEvent)
        .values(provider_event_id=event["id"], type=event["type"], payload=event)
        .on_conflict_do_nothing(index_elements=["provider_event_id"])
        .returning(BillingEvent.provider_event_id)
    ).scalar_one_or_none()
    record = db.get_one(BillingEvent, event["id"], with_for_update=True)
    if inserted is None and record.processed_at is not None:
        return WebhookOutcome("duplicate")
    try:
        with db.begin_nested():
            outcome = _apply_event(db, settings, event)
    except DeletedOrganizationError as exc:
        outcome = WebhookOutcome("rejected", str(exc))
        if exc.subscription_id is not None:
            _queue_orphan_cancellation(db, exc.subscription_id, event["id"])
        logger.warning(
            "billing event for a deleted organization",
            extra={"event_id": _loggable(event["id"]), "subscription_id": _loggable(exc.subscription_id)},
        )
    except DuplicateSubscriptionError as exc:
        outcome = WebhookOutcome("rejected", str(exc))
        _queue_orphan_cancellation(db, exc.subscription_id, event["id"])
        logger.warning(
            "billing event for a second live subscription; it is canceled",
            extra={"event_id": _loggable(event["id"]), "subscription_id": _loggable(exc.subscription_id)},
        )
    except EventRejectedError as exc:
        outcome = WebhookOutcome("rejected", str(exc))
        logger.warning(
            "billing event rejected", extra={"event_id": _loggable(event["id"]), "reason": _loggable(exc)}
        )
    record.processed_at = now
    record.error = outcome.detail if outcome.status == "rejected" else None
    return outcome


def _queue_orphan_cancellation(db: Session, subscription_id: str, event_id: str) -> None:
    """Cancel the subscription from a job (retried on provider errors), once per subscription."""
    queued = db.scalar(
        select(Job.id)
        .where(
            Job.kind == CANCEL_ORPHANED_SUBSCRIPTION,
            Job.payload["subscription_id"].astext == subscription_id,
            Job.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value, JobStatus.SUCCEEDED.value]),
        )
        .limit(1)
    )
    if queued is None:
        enqueue(
            db,
            CANCEL_ORPHANED_SUBSCRIPTION,
            org_id=None,
            payload={"subscription_id": subscription_id, "event_id": event_id},
        )


def _parse_event(payload: bytes) -> dict[str, Any]:
    try:
        event = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BadRequestError("invalid_payload", "Webhook body is not valid JSON.") from exc
    if (
        not isinstance(event, dict)
        or not isinstance(event.get("id"), str)
        or not isinstance(event.get("type"), str)
        or not isinstance(event.get("created"), int)
        or not isinstance(event.get("data"), dict)
        or not isinstance(event["data"].get("object"), dict)
    ):
        raise BadRequestError("invalid_payload", "Webhook body is not a Stripe event.")
    return event


def _apply_event(db: Session, settings: Settings, event: dict[str, Any]) -> WebhookOutcome:
    obj: dict[str, Any] = event["data"]["object"]
    created = datetime.fromtimestamp(event["created"], tz=UTC)
    match event["type"]:
        case "checkout.session.completed":
            return _link_checkout(db, obj)
        case (
            "customer.subscription.created"
            | "customer.subscription.updated"
            | "customer.subscription.deleted"
        ):
            return _apply_subscription(db, settings, obj, created, deleted=event["type"].endswith("deleted"))
        case "invoice.payment_failed" | "invoice.paid":
            return _apply_invoice(db, obj, created, paid=event["type"] == "invoice.paid")
        case _:
            return WebhookOutcome("ignored", f"unhandled event type {event['type']}")


def _org_uuid(value: object) -> uuid.UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _locked_subscription(db: Session, org_id: uuid.UUID, live_subscription_id: str | None) -> Subscription:
    """Lock the organisation, then its subscription row; refuse organisations deleted or being deleted.

    The organisation row is locked first, as ``schedule_deletion`` and ``delete_org`` do, so an event either
    lands before the deletion request (and ``delete_org`` cancels the subscription it linked) or sees
    ``deleted_at``. ``live_subscription_id`` is canceled if the organisation turns out to be deleted.
    """
    organization = db.get(Organization, org_id, with_for_update=True)
    if organization is None:
        # Audit entries outlive the organisation: they tell a deleted tenant from one this deployment never
        # had (e.g. another environment sharing the Stripe account), whose subscriptions must not be touched.
        deleted_here = db.scalar(
            select(AuditLog.id)
            .where(AuditLog.org_id == org_id, AuditLog.action == audit.AuditAction.ORG_DELETED.value)
            .limit(1)
        )
        if deleted_here is not None:
            raise DeletedOrganizationError(live_subscription_id)
        raise EventRejectedError("unknown organization")
    subscription = db.get(Subscription, org_id, with_for_update=True)
    if organization.deleted_at is not None:
        stored = subscription.provider_subscription_id if subscription is not None else None
        # delete_org cancels the stored subscription itself; only a newer one needs its own cancellation.
        raise DeletedOrganizationError(None if live_subscription_id == stored else live_subscription_id)
    if subscription is None:
        raise EventRejectedError("unknown organization")
    return subscription


def _find_subscription(
    db: Session, obj: dict[str, Any], subscription_id: str | None, live_subscription_id: str | None
) -> Subscription:
    metadata = obj.get("metadata")
    org_id = _org_uuid(metadata.get("org_id")) if isinstance(metadata, dict) else None
    if org_id is not None:
        return _locked_subscription(db, org_id, live_subscription_id)
    for column, value in (
        (Subscription.provider_subscription_id, subscription_id),
        (Subscription.provider_customer_id, obj.get("customer")),
    ):
        if isinstance(value, str):
            found = db.scalars(select(Subscription.org_id).where(column == value)).one_or_none()
            if found is not None:
                return _locked_subscription(db, found, live_subscription_id)
    raise EventRejectedError("unknown organization")


def _link_checkout(db: Session, obj: dict[str, Any]) -> WebhookOutcome:
    org_id = _org_uuid(obj.get("client_reference_id"))
    if org_id is None:
        raise EventRejectedError("checkout session without client_reference_id")
    started = obj.get("subscription") if isinstance(obj.get("subscription"), str) else None
    subscription = _locked_subscription(db, org_id, started)
    stored = subscription.provider_subscription_id
    if started is not None and stored not in (None, started):
        if subscription.status != SubscriptionStatus.CANCELED.value:
            raise DuplicateSubscriptionError(started)
        # The stored subscription was canceled. Its successor is linked by its own subscription events,
        # which name the organisation in their metadata: linking it here would pair the new id with the old
        # subscription's canceled status, and the guard below that keeps canceled subscriptions canceled
        # would then drop every event of the new one.
        started = None
    if isinstance(obj.get("customer"), str):
        subscription.provider_customer_id = obj["customer"]
    if started is not None:
        subscription.provider_subscription_id = started
    return WebhookOutcome("processed")


def _plan_for_price(settings: Settings, obj: dict[str, Any]) -> Plan:
    items = obj.get("items", {}).get("data", []) if isinstance(obj.get("items"), dict) else []
    for item in items:
        price = item.get("price", {}).get("id") if isinstance(item, dict) else None
        for plan in PAID_PLANS:
            if price is not None and price == settings.stripe_price_for(plan.value):
                return plan
    raise EventRejectedError("subscription price does not match a configured plan")


def _period_end(obj: dict[str, Any]) -> datetime | None:
    # Newer Stripe API versions moved current_period_end from the subscription onto its items.
    value = obj.get("current_period_end")
    if value is None and isinstance(obj.get("items"), dict):
        items = obj["items"].get("data") or []
        value = items[0].get("current_period_end") if items and isinstance(items[0], dict) else None
    return datetime.fromtimestamp(value, tz=UTC) if isinstance(value, int) else None


def _is_stale(subscription: Subscription, created: datetime) -> bool:
    return subscription.last_event_at is not None and created < subscription.last_event_at


def _apply_subscription(
    db: Session, settings: Settings, obj: dict[str, Any], created: datetime, *, deleted: bool
) -> WebhookOutcome:
    subscription_id = obj.get("id") if isinstance(obj.get("id"), str) else None
    if subscription_id is None:
        raise EventRejectedError("subscription object without id")
    status = SubscriptionStatus.CANCELED if deleted else _STATUS_MAP.get(str(obj.get("status")))
    live = None if status == SubscriptionStatus.CANCELED else subscription_id
    subscription = _find_subscription(db, obj, subscription_id, live)
    if _is_stale(subscription, created):
        return WebhookOutcome("ignored", "older than the last applied event")
    if status is None:
        # incomplete: the first payment has not succeeded yet; nothing changes until it resolves.
        return WebhookOutcome("ignored", f"subscription status {obj.get('status')} grants nothing")
    same_subscription = subscription.provider_subscription_id == subscription_id
    if (
        not same_subscription
        and subscription.provider_subscription_id is not None
        and subscription.status != SubscriptionStatus.CANCELED.value
        and status != SubscriptionStatus.CANCELED
    ):
        # A different live subscription is tracked: the first one linked is kept, this one is canceled.
        raise DuplicateSubscriptionError(subscription_id)
    if (
        same_subscription
        and subscription.status == SubscriptionStatus.CANCELED
        and status != subscription.status
    ):
        # A canceled Stripe subscription never becomes active again; renewals arrive as new subscriptions.
        return WebhookOutcome("ignored", "subscription already canceled")
    if (
        not same_subscription
        and status == SubscriptionStatus.CANCELED
        and subscription.provider_subscription_id
    ):
        return WebhookOutcome("ignored", "cancellation of a superseded subscription")
    plan = _plan_for_price(settings, obj) if status in _ENTITLED_STATUSES else Plan.FREE
    previous = (subscription.plan, subscription.status)
    subscription.provider_subscription_id = subscription_id
    if isinstance(obj.get("customer"), str):
        subscription.provider_customer_id = obj["customer"]
    subscription.status = status.value
    subscription.plan = plan.value
    subscription.current_period_end = _period_end(obj)
    subscription.cancel_at_period_end = bool(obj.get("cancel_at_period_end", False))
    _finish_transition(db, subscription, created, previous)
    return WebhookOutcome("processed")


def _apply_invoice(db: Session, obj: dict[str, Any], created: datetime, *, paid: bool) -> WebhookOutcome:
    subscription_id = obj.get("subscription")
    if not isinstance(subscription_id, str):
        parent = obj.get("parent") if isinstance(obj.get("parent"), dict) else {}
        details = parent.get("subscription_details") if isinstance(parent, dict) else None
        subscription_id = details.get("subscription") if isinstance(details, dict) else None
    if not isinstance(subscription_id, str):
        return WebhookOutcome("ignored", "invoice not attached to a subscription")
    subscription = db.scalars(
        select(Subscription).where(Subscription.provider_subscription_id == subscription_id).with_for_update()
    ).one_or_none()
    if subscription is None:
        raise EventRejectedError("unknown subscription")
    if _is_stale(subscription, created):
        return WebhookOutcome("ignored", "older than the last applied event")
    current = SubscriptionStatus(subscription.status)
    if paid and current == SubscriptionStatus.PAST_DUE:
        target = SubscriptionStatus.ACTIVE
    elif not paid and current in {SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING}:
        target = SubscriptionStatus.PAST_DUE
    else:
        return WebhookOutcome("ignored", f"no transition from {current.value}")
    previous = (subscription.plan, subscription.status)
    subscription.status = target.value
    _finish_transition(db, subscription, created, previous)
    return WebhookOutcome("processed")


def _finish_transition(
    db: Session, subscription: Subscription, created: datetime, previous: tuple[str, str]
) -> None:
    subscription.last_event_at = created
    subscription.updated_at = datetime.now(UTC)
    entitled = SubscriptionStatus(subscription.status) in _ENTITLED_STATUSES
    organization = db.get_one(Organization, subscription.org_id)
    organization.plan = subscription.plan if entitled else Plan.FREE.value
    if previous != (subscription.plan, subscription.status):
        audit.record(
            db,
            audit.AuditAction.SUBSCRIPTION_CHANGED,
            actor=audit.SYSTEM,
            org_id=subscription.org_id,
            target_type="subscription",
            target_id=subscription.provider_subscription_id,
            details={
                "from": {"plan": previous[0], "status": previous[1]},
                "to": {"plan": subscription.plan, "status": subscription.status},
            },
        )
