# Threat model

Method: STRIDE per trust boundary, then abuse cases. Each control is linked to where it is implemented and tested.
The **Status** column says whether a control exists in the code today (*implemented*), exists only in part
(*partial*), or is part of a component still being built (*planned*). Test ids in the Status column
(AUTHN-, AUTHZ-, CSRF-, INPUT-, ABUSE-, RLS-, STATIC-) refer to the security test report,
[`SECURITY_TESTING.md`](SECURITY_TESTING.md), and SEC- ids to the issue register, [`ISSUES.md`](ISSUES.md).
Contract details are in [`ARCHITECTURE.md` §4–§7](../architecture/ARCHITECTURE.md).

## Assets

| Asset | Why it matters |
|---|---|
| Merchant sales history, products, costs, inventory | Commercially sensitive. Leaking it to a competitor (another tenant) is the worst outcome. |
| Order proposals and exports | Drive real purchasing. Tampering changes money spent. |
| Model registry and artifacts | A swapped or poisoned model silently changes order quantities. |
| Credentials: password hashes, sessions, MFA secrets, API keys, one-time tokens | Account takeover. |
| Billing state | Entitlement bypass, revenue loss, double charging. |
| Audit log | Accountability. Must be append-only. |

## Actors

Anonymous internet user; authenticated user of another tenant (the most important case); low-privilege member
(viewer or analyst) trying to escalate; a holder of a stolen session or API key; a malicious file uploader; a
forged payment webhook sender; an operator with database access (out of scope for prevention, in scope for audit).

## Trust boundaries

1. Browser ↔ API (public internet)
2. Merchant scripts ↔ ingest API (API key)
3. Stripe ↔ webhook endpoint
4. API/worker ↔ PostgreSQL (application role versus owner role)
5. Worker ↔ artifact store and foundation-model weights on disk
6. Uploaded file contents ↔ parser

## STRIDE analysis

Test paths are relative to `tests/`.

| # | Boundary | Threat (STRIDE) | Control | Status | Test |
|---|---|---|---|---|---|
| T1 | 1 | **S**: credential stuffing, brute force | argon2id (RFC 9106 low-memory parameters or stronger; production refuses weaker); token buckets per IP and per account; progressive lockout; optional TOTP MFA with replay protection (`users.mfa_last_step`); login requires a verified e-mail | implemented; tested AUTHN-01, -05, -06, -14, ABUSE-01 to -04 | `platform/test_auth_flows.py` (lockout, full journey incl. replay), `platform/test_rate_limit.py`, `platform/test_security_primitives.py` |
| T2 | 1 | **S/E**: irreversible actions, or brute force, by a holder of a stolen session through re-authentication endpoints (MFA enable/disable, recovery-code regeneration, account deletion, organisation deletion) | account and organisation deletion need the password and, with MFA on, a second factor; the slug typed to delete an organisation is a typo guard only, since any member can read it (SEC-14); these endpoints draw from the sign-in buckets before checking anything: `mfa_user` for codes, `login_account` for passwords (429 `rate_limited`) | implemented; tested AUTHN-20 (limit: no grace period, SEC-14) | `platform/test_auth_flows.py::test_second_factor_checks_of_a_signed_in_user_are_rate_limited`, `::test_password_checks_of_a_signed_in_user_are_rate_limited`, `security/test_sec_auth.py::test_a_stolen_session_cannot_delete_an_organisation_without_reauthenticating` |
| T3 | 1 | **S**: session theft or fixation | `__Host-` HttpOnly Secure SameSite=Lax cookie; only the SHA-256 is stored; token rotated on login, MFA, enabling MFA and password change; other sessions revoked on password change and on enabling MFA, all on reset; enabling MFA requires the current password, so a stolen session cannot enrol its own authenticator and lock the owner out (SEC-13); idle and absolute expiry; MFA-pending sessions accepted only by `/auth/login/mfa` and `/auth/logout` | implemented; tested AUTHN-07 to -10, -18, -19, PROD-01 | `platform/test_sessions_csrf.py`, `platform/test_auth_flows.py`, `security/test_sec_auth.py` |
| T4 | 1 | **T**: CSRF on state-changing endpoints | CSRF header token (HMAC of the session token, only its SHA-256 stored) plus an Origin/Referer check on every unsafe request, login and register included; SameSite=Lax | implemented; tested CSRF-01 to -04 (a non-ASCII Origin caused a 500, fixed: SEC-02) | `platform/test_sessions_csrf.py` |
| T5 | 1 | **I**: account enumeration | identical responses and equalised timing (dummy hash) for login, register, reset and resend; `email_not_verified` only after a correct password | implemented; tested AUTHN-02, AUTHN-05 | `platform/test_auth_flows.py::test_registration_and_login_do_not_reveal_whether_an_account_exists`, `::test_forgot_password_and_resend_respond_identically` |
| T6 | 1, 4 | **I/T**: cross-tenant read or write (IDOR) | membership check per request (non-members get 404); RLS enabled and forced on every tenant table with a NULL-safe policy (`NULLIF(current_setting('app.org_id', true), '')::uuid`), so an unbound connection sees and writes nothing; app role is not owner and not `BYPASSRLS`; composite `(org_id, id)` foreign keys between tenant tables, because foreign-key checks bypass RLS (ADR-0012); a schema test fails if a table with `org_id` lacks forced RLS | implemented; tested AUTHZ-02, AUTHZ-03, RLS-01 to -07 (limit: SEC-07) | `platform/test_isolation.py`, `platform/test_rls.py`, `platform/test_schema.py` |
| T7 | 1 | **E**: role escalation (viewer approves, analyst manages members) | single `require_role` dependency; role matrix tested for every role; last-owner protection under a row lock; ownership changes by owners only | implemented (platform and product endpoints; every mounted route × 9 callers, AUTHZ-01/02) | `platform/test_orgs_roles.py` |
| T8 | 1 | **T**: self-approval of purchase orders | approver must differ from creator unless the org has a single member | implemented, rule refined: the creator may decide only when no other owner or admin exists (ARCHITECTURE §5); not re-tested in the security round | order tests (product) |
| T9 | 2 | **S/E**: stolen or over-scoped API key | scoped keys (`read`, `ingest:write`); only the hash is stored; prefix-only display; revocation; keys work only on endpoints that opt in with a scope and only for their own org; invalid keys never fall back to a cookie | implemented; tested ABUSE-05, ABUSE-06 | `platform/test_api_keys.py` |
| T10 | 3 | **S/T**: forged, replayed or reordered webhook | HMAC-SHA256 signature over `t.payload` with 5-minute tolerance; idempotent processing keyed by event id; events older than `subscriptions.last_event_at` ignored; explicit state machine | implemented; tested ABUSE-10, ABUSE-11 (malformed headers caused 500s, fixed: SEC-02) | `platform/test_billing.py` |
| T11 | 6 | **D**: decompression bomb or huge file | request body caps (1 MiB default, 25 MiB for upload and ingest paths) checked by `Content-Length` and streamed byte count; row, column and cell-length caps in the ingest contract; gzip decompressed-size cap and parsing in a time-limited worker job | implemented: body caps, contract caps, gzip cap, NUL rejection, and a linear header-width check before parsing (SEC-01, SEC-03); tested INPUT-05 to -07 | `platform/test_http_platform.py::test_oversized_bodies_are_rejected`, `::test_upload_paths_get_the_larger_limit`, `ml/test_contracts.py` |
| T12 | 6 | **T**: CSV formula injection in exports | text cells starting `= + - @`, tab or CR are prefixed with `'`; numbers stay numbers | implemented (organisation export and proposal CSV export); tested INPUT-04 | `platform/test_exports_deletion.py::test_export_contains_only_this_orgs_data_and_escapes_formulas` |
| T13 | 6 | **T**: data poisoning (unit errors, duplicate re-exports, shifted dates, schema drift, negative bursts) | data contracts with quarantine and file rejection | implemented (contracts run in the ingest job: quarantine and rejection reports) | `ml/test_contracts.py` (H5) |
| T14 | 5 | **T/E**: malicious model artifact | no pickle; `.json`, `.txt` and `.parquet` only, content-checked; SHA-256 manifest verified on every load; Chronos weights loaded as safetensors from a local directory or the local Hugging Face cache with `local_files_only=True` and `HF_HUB_OFFLINE=1` | implemented (not re-tested in the security round) | `ml/test_artifacts.py`, `ml/test_models.py` |
| T15 | 1 | **D**: compute exhaustion via expensive jobs | plan entitlements checked before work is enqueued; at most one heavy job per org (claim predicate plus a partial unique index); per-kind wall-clock limit enforced by killing the child process; a job reaped while its old worker is still running is killed there (`Abandoned`), so it never runs twice | implemented (queue limits; plan entitlements checked before work is enqueued); tested ABUSE-07, ABUSE-08; see SEC-08 | `platform/test_worker.py` (`test_one_heavy_job_per_org_at_a_time`, `test_wall_clock_limit_kills_the_child`, `test_a_job_reaped_while_running_is_stopped_in_its_old_worker`), `platform/test_billing.py::test_usage_metering_and_monthly_backtest_limit` |
| T16 | 1 | **I**: sensitive data in logs, errors or URLs | error envelope without stack traces; structured logs carry no bodies, tokens or passwords; rate-limit subjects stored hashed; e-mail link tokens in the URL fragment (never sent to servers or in `Referer`); one-time tokens stored as hashes, invitation tokens minted by the worker so raw tokens never sit in the jobs table; `/metrics` requires a bearer token and answers 404 otherwise; customer ids hashed at ingest | implemented, including customer-id hashing at ingest; job errors no longer carry SQL (SEC-05) and configuration errors no longer echo secrets (SEC-04) | `platform/test_http_platform.py` (`test_unexpected_errors_use_the_envelope_without_leaking_details`, `test_metrics_require_the_internal_token`), `platform/test_rate_limit.py`, `platform/test_sessions_csrf.py::test_only_token_digests_are_stored`; logs by review |
| T17 | 1 | **T**: XSS in the SPA | React escaping; no `dangerouslySetInnerHTML`; CSP `default-src 'self'` and `frame-ancestors 'none'`; JSON-only API | API headers implemented and tested (HDR-01); SPA built, its CSP served by nginx (`deploy/static/`), not browser-tested in the security round | `platform/test_http_platform.py::test_security_headers_on_success_and_error_responses`; lint rule (frontend) |
| T18 | 4 | **R**: actions without accountability | append-only audit log (the app role holds INSERT and SELECT only) for auth, membership, keys, exports and deletions; approvals, promotions and rollbacks join it with the product backend | implemented (platform and product actions); RLS-06 confirms UPDATE/DELETE/TRUNCATE of `audit_log` are refused | `platform/test_schema.py::test_audit_log_is_append_only_for_the_application`, `platform/test_isolation.py::test_audit_log_only_lists_the_orgs_own_entries` |
| T19 | 1 | **E**: billing bypass or double charging | entitlements derived server-side from the subscription row, never from the client; plan changes only via verified webhooks; Checkout refused with 409 `subscription_exists` while a provider subscription is not canceled | implemented (not re-tested beyond the webhook, ABUSE-10) | `platform/test_billing.py` (`test_subscription_lifecycle_and_ordering`, `test_checkout_is_refused_while_a_subscription_is_live`) |
| T20 | all | supply chain | lockfiles; `pip-audit` and `npm audit` in CI; pinned GitHub Actions; minimal base image | implemented: lockfiles; pip-audit, npm audit and gitleaks in CI (`.github/workflows/ci.yml`, with `codeql.yml` and `dependency-review.yml`); actions pinned to commit SHAs. STATIC-03 to -06: no known vulnerabilities; 4 gitleaks false positives reviewed (SEC-06) | `ops/test_ci_and_tooling.py` (`test_ci_has_the_required_jobs`, `test_actions_are_pinned_to_a_full_commit_sha`, `test_dependabot_covers_every_ecosystem`) |

## AI/ML-specific risks

| Risk | Relevance | Control |
|---|---|---|
| Prompt injection, unsafe LLM output | Not applicable: no LLM in the product | none needed |
| Cross-tenant model leakage | Applies: a model trained on tenant A must never serve tenant B | models are trained per tenant only (one backtest call per tenant); registry rows are RLS-protected; artifacts live under the tenant's own directory (`ARTIFACT_DIR/orgs/<org_id>/`), removed with the org; foundation models are zero-shot and never trained on tenant data |
| Poisoned training data shifting forecasts | Applies | data contracts; promotion gate requires statistical evidence (studentised block bootstrap with alpha spending, ADR-0013) and admin approval; rollback on coverage breach (implemented in the weekly cycle; tested by `product/test_pipeline.py::test_backtest_promotion_forecast_orders_and_breach_rollback` and `product/test_integrity.py::test_rollback_notices_are_queued_with_the_rollback_and_retried`) |
| Unsafe artifact loading | Applies | see T14 |
| Model resource exhaustion | Applies | see T15; Chronos runs in batches of `batch_size` (default 64); its context is the SKU's weekly history, far below the models' context limits |

## Residual risks (accepted, documented)

- An operator with owner-role database access can read all tenants. This is mitigated only by access control
  outside the application and by the audit trail.
- Row-level security bounds application code that forgets a tenant filter, not code running as the
  application role: `stockwright_api` sets `app.org_id` itself for every tenant transaction, so SQL injection
  or code execution in the API or worker could choose any tenant. The platform tables that carry `org_id`
  (`api_keys`, `audit_log`, `jobs`, `memberships`, `one_time_tokens`, `subscriptions`, `usage`) have no RLS and
  rely on application filtering (ISSUES.md SEC-07; tested by AUTHZ-02, AUTHZ-03 and RLS-01 to RLS-07).
- TOTP is phishable. WebAuthn is not implemented.
- Rate limits live in Postgres. A large distributed attack needs an upstream WAF or CDN.
- `POST /order-proposals` computes the proposal inside the request and has no per-organisation rate limit. It
  took about 0.7 to 0.9 s per request at 1,000 SKUs and was not measured at the 5,000- and 20,000-SKU plan
  limits (ISSUES.md SEC-08, open).
- Requests carrying an `Authorization` header skip the Origin check; this relies on browsers never attaching
  that header cross-site without a CORS preflight (no CORS is granted), and the session cookie still needs its
  CSRF token on such requests (ISSUES.md SEC-11).
- Responses produced by uvicorn itself for malformed HTTP (400 `Invalid HTTP request received.`) carry no
  security headers; nginx adds them in the compose deployment (ISSUES.md SEC-10).
- Email deliverability and SPF/DKIM depend on the deployment's SMTP provider.
- Two concurrent Checkout requests made before any webhook arrives can both create Stripe sessions; nothing locks
  across the Stripe call, so an owner who completes both gets two subscriptions.
- Checkout sessions are neither stored nor expired when an organisation is deleted. A session paid afterwards is
  caught by the webhook, which queues `cancel_orphaned_subscription` to cancel the new subscription; the first
  invoice is not refunded automatically.
- Retention: a retention pass (`services/retention.py`, `RETENTION_*` settings) was added in stage 3 and purges
  or redacts finished jobs, `send_email` payloads and export files, among other data. The security round did
  not test it; until it is deployed and running, those records are kept.
- There is no key-rotation path for `SECRET_ENCRYPTION_KEY`. If it is lost or changed, MFA secrets cannot be
  decrypted: every TOTP code is refused with `invalid_mfa_code` (a warning `mfa secret could not be decrypted` is
  logged per attempt), and users with MFA need a recovery code to sign in
  (`platform/test_auth_flows.py::test_totp_after_an_encryption_key_change_is_refused_like_a_wrong_code`).
- Suspected, not confirmed: the 15 s statement timeout also applies to the worker, so deleting a very large tenant
  in one cascade may time out on every attempt, leaving the org hidden but its data in place.
- Worker database errors: `run_forever` retries claim and maintenance with a capped exponential backoff (up to
  30 s) instead of exiting (reliability suite, `tests/reliability/test_rel_database_outage.py`). Stale jobs are
  reaped only between jobs.
- Stripe and SMTP integrations are tested against local fakes, not the real services.
- Fixed in stage 4: the e-mail address redaction regex (`services/emails.redact_addresses`) was quadratic in the
  length of `@`-free runs; it is anchored now (ISSUES.md SEC-09).
