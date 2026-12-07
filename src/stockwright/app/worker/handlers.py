"""Platform job handlers: ``send_email``, ``export_org``, ``delete_org``."""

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


register("send_email", send_email)
register("export_org", export_org)
register("delete_org", delete_org)
