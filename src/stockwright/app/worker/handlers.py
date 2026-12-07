"""Platform job handlers: ``send_email``, ``export_org``, ``delete_org``, ``cancel_orphaned_subscription``."""

from __future__ import annotations

import uuid
from typing import Any

from stockwright.app.db import utcnow
from stockwright.app.email import build_email_backend
from stockwright.app.services import deletion, emails, exports
from stockwright.app.worker.registry import JobContext, PermanentJobError, register


def send_email(ctx: JobContext) -> dict[str, Any]:
    # Composition may mint a link token; it is committed only if the message was handed to the backend.
    with emails.addresses_redacted_from_errors(), ctx.database.transaction() as db:
        try:
            message = emails.compose(db, ctx.settings, ctx.payload, now=utcnow())
        except emails.UnknownTemplateError as exc:
            raise PermanentJobError(str(exc)) from exc
        if message is None:
            return {"sent": False}
        build_email_backend(ctx.settings).send(message)
    return {"sent": True}


def export_org(ctx: JobContext) -> dict[str, Any]:
    if ctx.org_id is None:
        raise PermanentJobError("export_org requires an organisation")
    return exports.build_export(ctx.database, ctx.settings, ctx.org_id, ctx.job_id)


def delete_org(ctx: JobContext) -> dict[str, Any]:
    try:
        org_id = uuid.UUID(str(ctx.payload["org_id"]))
    except (KeyError, ValueError) as exc:
        raise PermanentJobError("delete_org payload needs a valid org_id") from exc
    try:
        return deletion.delete_organization(ctx.database, ctx.settings, org_id)
    except deletion.DeletionNotRequestedError as exc:
        raise PermanentJobError(str(exc)) from exc


def cancel_orphaned_subscription(ctx: JobContext) -> dict[str, Any]:
    subscription_id = ctx.payload.get("subscription_id")
    if not isinstance(subscription_id, str) or not subscription_id:
        raise PermanentJobError("cancel_orphaned_subscription payload needs a subscription_id")
    if ctx.settings.stripe_secret_key is None:
        # Fail visibly: the customer is being billed for a deleted organisation until someone cancels it.
        raise PermanentJobError(f"Stripe is not configured; cancel {subscription_id} in the Stripe dashboard")
    return {"canceled": deletion.cancel_orphaned_subscription(ctx.settings, subscription_id)}


register("send_email", send_email)
register("export_org", export_org)
register("delete_org", delete_org)
register("cancel_orphaned_subscription", cancel_orphaned_subscription)
