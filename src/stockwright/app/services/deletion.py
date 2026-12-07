"""Organisation deletion (the ``delete_org`` job) and post-deletion cleanup hooks."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any

import httpx

from stockwright.app.config import Settings
from stockwright.app.db import Database
from stockwright.app.models import Organization, Subscription
from stockwright.app.services import audit
from stockwright.app.services.audit import AuditAction
from stockwright.app.services.stripe import StripeClient
from stockwright.app.storage import remove_org_files

logger = logging.getLogger(__name__)

OrgDeletionHook = Callable[[Settings, uuid.UUID], None]
_HOOKS: list[OrgDeletionHook] = []


def register_org_deletion_hook(hook: OrgDeletionHook) -> None:
    """Run ``hook(settings, org_id)`` after an organisation's rows are gone (e.g. external storage cleanup).

    Hooks must be idempotent: a retried job runs them again.
    """
    if hook not in _HOOKS:
        _HOOKS.append(hook)


class DeletionNotRequestedError(RuntimeError):
    """The target organisation is live; deletion jobs only finish what a deletion request started."""


def delete_organization(database: Database, settings: Settings, org_id: uuid.UUID) -> dict[str, Any]:
    with database.transaction() as db:
        org = db.get(Organization, org_id, with_for_update=True)
        if org is not None and org.deleted_at is None:
            raise DeletionNotRequestedError(f"organization {org_id} has not been scheduled for deletion")
        subscription_id = None
        if org is not None:
            subscription = db.get(Subscription, org_id)
            subscription_id = subscription.provider_subscription_id if subscription else None
    canceled = _cancel_provider_subscription(settings, subscription_id)
    with database.transaction() as db:
        org = db.get(Organization, org_id, with_for_update=True)
        rows_deleted = org is not None
        if org is not None:
            # ON DELETE CASCADE removes memberships, keys, jobs and every tenant table row. Cascades run as
            # the table owner with row security not forced, so they reach all of the tenant's rows.
            db.delete(org)
            audit.record(
                db,
                AuditAction.ORG_DELETED,
                actor=audit.SYSTEM,
                org_id=org_id,
                target_type="organization",
                target_id=org_id,
            )
    files_removed = remove_org_files(settings, org_id)
    for hook in _HOOKS:
        hook(settings, org_id)
    return {"rows_deleted": rows_deleted, "files_removed": files_removed, "subscription_canceled": canceled}


def _cancel_provider_subscription(settings: Settings, subscription_id: str | None) -> bool:
    if subscription_id is None or settings.stripe_secret_key is None:
        return False
    with httpx.Client() as http:
        StripeClient(settings, http).cancel_subscription(subscription_id)
    return True
