"""Organisation deletion (the ``delete_org`` job) and post-deletion cleanup hooks."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any

import httpx
from sqlalchemy import Table, delete, select, tuple_

from stockwright.app.config import Settings
from stockwright.app.db import Database
from stockwright.app.models import TENANT_MODELS, Base, Organization, Subscription
from stockwright.app.services import audit, retention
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
        org_present = org is not None
        if org is not None:
            subscription = db.get(Subscription, org_id)
            subscription_id = subscription.provider_subscription_id if subscription else None
    canceled = _cancel_provider_subscription(settings, subscription_id)
    rows_purged = _purge_leaf_tables(database, settings, org_id) if org_present else 0
    with database.transaction() as db:
        org = db.get(Organization, org_id, with_for_update=True)
        rows_deleted = org is not None
        if org is not None:
            # ON DELETE CASCADE removes memberships, keys, jobs and the remaining tenant rows. Cascades run as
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
    # Audit entries stay (accountability) but lose free-text details such as the organisation's name.
    audit_scrubbed = retention.scrub_deleted_org_audit(database, settings, org_id)
    files_removed = remove_org_files(settings, org_id)
    for hook in _HOOKS:
        hook(settings, org_id)
    return {
        "rows_deleted": rows_deleted,
        "tenant_rows_purged": rows_purged,
        "audit_entries_scrubbed": audit_scrubbed,
        "files_removed": files_removed,
        "subscription_canceled": canceled,
    }


def _leaf_tenant_tables() -> list[Table]:
    """Tenant tables no foreign key points at, from the metadata: safe to empty in any order."""
    referenced = {
        fk.column.table.name
        for table in Base.metadata.sorted_tables
        for fk in table.foreign_keys
        if fk.column.table is not table
    }
    tables = [model.__table__ for model in TENANT_MODELS]
    return [table for table in tables if isinstance(table, Table) and table.name not in referenced]


def _purge_leaf_tables(database: Database, settings: Settings, org_id: uuid.UUID) -> int:
    """Delete the bulk of a tenant's rows in short batches before the final cascade.

    The large tables (order lines, demand, forecast values, quarantine rows, ...) are leaves, so emptying
    them first keeps the cascading ``DELETE`` of the organisation row small and inside the statement timeout.
    Each batch is its own tenant transaction; a retried job continues where the last attempt stopped.
    """
    total = 0
    batch = settings.retention_batch_size
    for table in _leaf_tenant_tables():
        key = tuple_(*table.primary_key.columns)
        while True:
            chosen = select(*table.primary_key.columns).where(table.c.org_id == org_id).limit(batch)
            with database.tenant_tx(org_id) as db:
                result = db.execute(delete(table).where(key.in_(chosen)))
            removed = max(int(getattr(result, "rowcount", 0) or 0), 0)
            total += removed
            if removed < batch:
                break
    return total


def cancel_orphaned_subscription(settings: Settings, subscription_id: str) -> bool:
    """Cancel a Stripe subscription that started after its organisation was deleted (from a Checkout session
    opened before the deletion); queued by the billing webhook. Returns ``False`` without a Stripe key."""
    return _cancel_provider_subscription(settings, subscription_id)


def _cancel_provider_subscription(settings: Settings, subscription_id: str | None) -> bool:
    if subscription_id is None or settings.stripe_secret_key is None:
        return False
    with httpx.Client() as http:
        StripeClient(settings, http).cancel_subscription(subscription_id)
    return True
