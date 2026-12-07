# ADR-0012: Schema-level tenant integrity: composite tenant foreign keys and a NULL-safe RLS policy

Status: accepted (2026-12-07). Refines [ADR-0002](0002-row-level-security.md).

## Context
ADR-0002 isolates tenants with forced row-level security keyed on `app.org_id`. Two gaps showed up while the
schema was being implemented:

1. **Foreign-key checks bypass RLS.** PostgreSQL validates a foreign key without applying the referenced table's
   policies. With single-column references (`upload_id → uploads.id`), a tenant that learns or guesses another
   tenant's row id could insert a child row in its own tenant that points at the other tenant's parent. RLS hides
   the parent, but the link itself crosses tenants, and cascades on the parent would then delete the child.
2. **The setting is not always NULL when unset.** `current_setting('app.org_id', true)` returns NULL on a fresh
   connection, but on a pooled connection where an earlier transaction used a transaction-local
   `set_config(..., true)` it returns `''`. The policy as first written (`current_setting(...)::uuid`) then raises
   `invalid input syntax for type uuid` instead of returning zero rows.

## Decision
- Every parent tenant table that other tenant tables reference has `UNIQUE (org_id, id)`. Every reference between
  tenant tables is a composite foreign key `(org_id, <ref>) → parent (org_id, id)`, so a child row can only point
  at a parent in its own tenant. This also covers self-references (`model_versions.parent_id`) and both sides of
  `gate_decisions`.
- The policy on all tenant tables is
  `org_id = NULLIF(current_setting('app.org_id', true), '')::uuid` in both `USING` and `WITH CHECK`, so "unset"
  means NULL in every connection state and an unbound query sees and writes nothing.
- References from tenant tables to global tables (`jobs`, `users`) stay single-column; those tables are not
  tenant-scoped and are reached only through services that filter explicitly.

## Alternatives considered
- **Triggers that compare the child's and parent's `org_id`.** Same guarantee, but procedural, slower on bulk
  inserts and easy to forget on a new table.
- **Relying on unguessable UUIDs.** Ids appear in URLs, exports and logs; secrecy of ids is not a control.
- **`coalesce(current_setting(...), '')` compared as text.** Works, but moves the comparison off the `uuid` type
  and its index; `NULLIF` keeps it typed.

## Consequences
- Cross-tenant links are impossible at the schema level, independent of application code.
- Parent tables carry one extra unique index each.
- Tests cover both properties: a cross-tenant child insert fails, and an unbound query on a pooled connection
  returns zero rows rather than an error (`tests/platform/test_rls.py`, `tests/platform/test_schema.py`).
