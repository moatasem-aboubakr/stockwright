# ADR-0002: Tenant isolation with PostgreSQL row-level security

Status: accepted (2026-12-07)

## Context
Every tenant table stores a merchant's commercial data. A single missing `WHERE org_id = …` in application code
would leak one tenant's sales to another. Isolation must not depend on every query being written correctly.

## Decision
- Shared schema; every tenant table carries `org_id`.
- `ENABLE` and `FORCE ROW LEVEL SECURITY`, with a policy comparing `org_id` to `current_setting('app.org_id', true)`.
- The application connects as a role that is neither the table owner nor `BYPASSRLS`. Each request or job sets
  `app.org_id` transaction-locally after the membership check.
- With no tenant set, queries return nothing (fail closed).

## Alternatives considered
- **Schema per tenant or database per tenant.** Stronger isolation, but migrations and connection pools multiply
  with the tenant count. Unjustified at this scale.
- **Application-level filtering only.** One bug away from a cross-tenant leak.

## Consequences
- Defence in depth: the service layer checks membership and role, and the database enforces row visibility.
- Tests assert isolation through the API and through raw SQL as the application role.
- Global tables (users, sessions, jobs) are not tenant-scoped. Code reaching them is reviewed separately and
  always filters explicitly.
