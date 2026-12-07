"""Retention helpers for the append-only audit log (docs/privacy/PRIVACY_REVIEW.md §5).

Revision ID: 0003_retention
Revises: 0002_demo_dataset
Create Date: 2026-12-07

The application role holds INSERT and SELECT only on ``audit_log``, so it cannot minimise data there itself.
Two narrow SECURITY DEFINER functions (owned by stockwright_owner, executable by stockwright_app only) do the
two minimisations the retention policy needs, and nothing else:

* ``stockwright_redact_audit_ips(cutoff, batch)`` clears ``ip`` on entries older than ``cutoff``. It refuses a
  cutoff younger than 30 days, so a compromised application cannot erase recent forensic evidence.
* ``stockwright_scrub_deleted_org_audit(org_id, batch)`` replaces ``details`` of a deleted organisation's
  entries (org names, product fields, error text) with a marker, keeping action, actor ids, target ids and
  time. It refuses while the organisation row still exists.

Both work in batches (``LIMIT``) and return the number of rows changed; callers loop until it is below the
batch size, so no call holds row locks for long.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_retention"
down_revision: str | Sequence[str] | None = "0002_demo_dataset"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "stockwright_app"

_REDACT_IPS = """
CREATE FUNCTION public.stockwright_redact_audit_ips(p_cutoff timestamptz, p_limit integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    changed integer;
BEGIN
    IF p_limit IS NULL OR p_limit < 1 OR p_limit > 50000 THEN
        RAISE EXCEPTION 'batch size must be between 1 and 50000' USING ERRCODE = '22023';
    END IF;
    IF p_cutoff IS NULL OR p_cutoff > now() - interval '30 days' THEN
        RAISE EXCEPTION 'audit IPs younger than 30 days are kept' USING ERRCODE = '22023';
    END IF;
    UPDATE public.audit_log SET ip = NULL
     WHERE id IN (
        SELECT id FROM public.audit_log
         WHERE ip IS NOT NULL AND created_at < p_cutoff
         ORDER BY id
         LIMIT p_limit
    );
    GET DIAGNOSTICS changed = ROW_COUNT;
    RETURN changed;
END;
$$
"""

_SCRUB_ORG = """
CREATE FUNCTION public.stockwright_scrub_deleted_org_audit(p_org_id uuid, p_limit integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    changed integer;
BEGIN
    IF p_limit IS NULL OR p_limit < 1 OR p_limit > 50000 THEN
        RAISE EXCEPTION 'batch size must be between 1 and 50000' USING ERRCODE = '22023';
    END IF;
    IF p_org_id IS NULL OR EXISTS (SELECT 1 FROM public.organizations WHERE id = p_org_id) THEN
        RAISE EXCEPTION 'only a deleted organisation''s audit details can be scrubbed'
            USING ERRCODE = '55006';
    END IF;
    UPDATE public.audit_log SET details = '{"redacted": "org_deleted"}'::jsonb
     WHERE id IN (
        SELECT id FROM public.audit_log
         WHERE org_id = p_org_id
           AND action NOT IN ('org.deleted', 'org.deletion_requested')
           AND details <> '{}'::jsonb
           AND details <> '{"redacted": "org_deleted"}'::jsonb
         ORDER BY id
         LIMIT p_limit
    );
    GET DIAGNOSTICS changed = ROW_COUNT;
    RETURN changed;
END;
$$
"""

_SIGNATURES = (
    "public.stockwright_redact_audit_ips(timestamptz, integer)",
    "public.stockwright_scrub_deleted_org_audit(uuid, integer)",
)


def upgrade() -> None:
    op.execute(_REDACT_IPS)
    op.execute(_SCRUB_ORG)
    for signature in _SIGNATURES:
        # Functions are executable by PUBLIC by default; only the application role may call these.
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {APP_ROLE}")


def downgrade() -> None:
    for signature in _SIGNATURES:
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
