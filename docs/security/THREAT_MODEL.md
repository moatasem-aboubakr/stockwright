# Threat model

Method: STRIDE per trust boundary, then abuse cases. Each control is linked to where it is implemented and tested.
The **Status** column says whether a control exists in the code today (*implemented*), exists only in part
(*partial*), or is part of a component still being built (*planned*: product backend, frontend or CI). A
security test report, `docs/security/SECURITY_TESTING.md`, is forthcoming; until it exists, the tests named
below are the evidence. Contract details are in [`ARCHITECTURE.md` §4–§7](../architecture/ARCHITECTURE.md).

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
| T1 | 1 | **S**: credential stuffing, brute force | argon2id (RFC 9106 low-memory parameters or stronger; production refuses weaker); token buckets per IP and per account; progressive lockout; optional TOTP MFA with replay protection (`users.mfa_last_step`); login requires a verified e-mail | implemented | `platform/test_auth_flows.py` (lockout, full journey incl. replay), `platform/test_rate_limit.py`, `platform/test_security_primitives.py` |
| T2 | 1 | **S/E**: brute force by a holder of a stolen session through re-authentication endpoints (MFA enable/disable, recovery-code regeneration, account deletion) | these endpoints draw from the sign-in buckets before checking anything: `mfa_user` for codes, `login_account` for passwords (429 `rate_limited`) | implemented | `platform/test_auth_flows.py::test_second_factor_checks_of_a_signed_in_user_are_rate_limited`, `::test_password_checks_of_a_signed_in_user_are_rate_limited` |
| T3 | 1 | **S**: session theft or fixation | `__Host-` HttpOnly Secure SameSite=Lax cookie; only the SHA-256 is stored; token rotated on login, MFA and password change; other sessions revoked on password change, all on reset; idle and absolute expiry; MFA-pending sessions accepted only by `/auth/login/mfa` and `/auth/logout` | implemented | `platform/test_sessions_csrf.py`, `platform/test_auth_flows.py` |
| T4 | 1 | **T**: CSRF on state-changing endpoints | CSRF header token (HMAC of the session token, only its SHA-256 stored) plus an Origin/Referer check on every unsafe request, login and register included; SameSite=Lax | implemented | `platform/test_sessions_csrf.py` |
| T5 | 1 | **I**: account enumeration | identical responses and equalised timing (dummy hash) for login, register, reset and resend; `email_not_verified` only after a correct password | implemented | `platform/test_auth_flows.py::test_registration_and_login_do_not_reveal_whether_an_account_exists`, `::test_forgot_password_and_resend_respond_identically` |
| T6 | 1, 4 | **I/T**: cross-tenant read or write (IDOR) | membership check per request (non-members get 404); RLS enabled and forced on every tenant table with a NULL-safe policy (`NULLIF(current_setting('app.org_id', true), '')::uuid`), so an unbound connection sees and writes nothing; app role is not owner and not `BYPASSRLS`; composite `(org_id, id)` foreign keys between tenant tables, because foreign-key checks bypass RLS (ADR-0012); a schema test fails if a table with `org_id` lacks forced RLS | implemented | `platform/test_isolation.py`, `platform/test_rls.py`, `platform/test_schema.py` |
| T7 | 1 | **E**: role escalation (viewer approves, analyst manages members) | single `require_role` dependency; role matrix tested for every role; last-owner protection under a row lock; ownership changes by owners only | implemented (platform endpoints); planned for product endpoints | `platform/test_orgs_roles.py` |
| T8 | 1 | **T**: self-approval of purchase orders | approver must differ from creator unless the org has a single member | planned (product backend) | order tests (product) |
| T9 | 2 | **S/E**: stolen or over-scoped API key | scoped keys (`read`, `ingest:write`); only the hash is stored; prefix-only display; revocation; keys work only on endpoints that opt in with a scope and only for their own org; invalid keys never fall back to a cookie | implemented | `platform/test_api_keys.py` |
| T10 | 3 | **S/T**: forged, replayed or reordered webhook | HMAC-SHA256 signature over `t.payload` with 5-minute tolerance; idempotent processing keyed by event id; events older than `subscriptions.last_event_at` ignored; explicit state machine | implemented | `platform/test_billing.py` |
| T11 | 6 | **D**: decompression bomb or huge file | request body caps (1 MiB default, 25 MiB for upload and ingest paths) checked by `Content-Length` and streamed byte count; row, column and cell-length caps in the ingest contract; gzip decompressed-size cap and parsing in a time-limited worker job | partial: body caps and contract caps implemented; gzip cap and upload job planned (product backend) | `platform/test_http_platform.py::test_oversized_bodies_are_rejected`, `::test_upload_paths_get_the_larger_limit`, `ml/test_contracts.py` |
| T12 | 6 | **T**: CSV formula injection in exports | text cells starting `= + - @`, tab or CR are prefixed with `'`; numbers stay numbers | implemented (org export); planned for proposal CSV export | `platform/test_exports_deletion.py::test_export_contains_only_this_orgs_data_and_escapes_formulas` |
| T13 | 6 | **T**: data poisoning (unit errors, duplicate re-exports, shifted dates, schema drift, negative bursts) | data contracts with quarantine and file rejection | implemented in the library; wiring into uploads planned (product backend) | `ml/test_contracts.py` (H5) |
| T14 | 5 | **T/E**: malicious model artifact | no pickle; `.json`, `.txt` and `.parquet` only, content-checked; SHA-256 manifest verified on every load; Chronos weights loaded as safetensors from a local directory or the local Hugging Face cache with `local_files_only=True` and `HF_HUB_OFFLINE=1` | implemented | `ml/test_artifacts.py`, `ml/test_models.py` |
| T15 | 1 | **D**: compute exhaustion via expensive jobs | plan entitlements checked before work is enqueued; at most one heavy job per org (claim predicate plus a partial unique index); per-kind wall-clock limit enforced by killing the child process; a job reaped while its old worker is still running is killed there (`Abandoned`), so it never runs twice | implemented (queue and limits); entitlement checks at product endpoints planned | `platform/test_worker.py` (`test_one_heavy_job_per_org_at_a_time`, `test_wall_clock_limit_kills_the_child`, `test_a_job_reaped_while_running_is_stopped_in_its_old_worker`), `platform/test_billing.py::test_usage_metering_and_monthly_backtest_limit` |
| T16 | 1 | **I**: sensitive data in logs, errors or URLs | error envelope without stack traces; structured logs carry no bodies, tokens or passwords; rate-limit subjects stored hashed; e-mail link tokens in the URL fragment (never sent to servers or in `Referer`); one-time tokens stored as hashes, invitation tokens minted by the worker so raw tokens never sit in the jobs table; `/metrics` requires a bearer token and answers 404 otherwise; customer ids hashed at ingest | implemented, except customer-id hashing (planned, product backend) | `platform/test_http_platform.py` (`test_unexpected_errors_use_the_envelope_without_leaking_details`, `test_metrics_require_the_internal_token`), `platform/test_rate_limit.py`, `platform/test_sessions_csrf.py::test_only_token_digests_are_stored`; logs by review |
| T17 | 1 | **T**: XSS in the SPA | React escaping; no `dangerouslySetInnerHTML`; CSP `default-src 'self'` and `frame-ancestors 'none'`; JSON-only API | API headers implemented; SPA planned (frontend) | `platform/test_http_platform.py::test_security_headers_on_success_and_error_responses`; lint rule (frontend) |
| T18 | 4 | **R**: actions without accountability | append-only audit log (the app role holds INSERT and SELECT only) for auth, membership, keys, exports and deletions; approvals, promotions and rollbacks join it with the product backend | implemented (platform actions); planned (product actions) | `platform/test_schema.py::test_audit_log_is_append_only_for_the_application`, `platform/test_isolation.py::test_audit_log_only_lists_the_orgs_own_entries` |
| T19 | 1 | **E**: billing bypass or double charging | entitlements derived server-side from the subscription row, never from the client; plan changes only via verified webhooks; Checkout refused with 409 `subscription_exists` while a provider subscription is not canceled | implemented | `platform/test_billing.py` (`test_subscription_lifecycle_and_ordering`, `test_checkout_is_refused_while_a_subscription_is_live`) |
| T20 | all | supply chain | lockfiles; `pip-audit` and `npm audit` in CI; pinned GitHub Actions; minimal base image | partial: lockfile present; CI and image planned | CI (planned) |

## AI/ML-specific risks

| Risk | Relevance | Control |
|---|---|---|
| Prompt injection, unsafe LLM output | Not applicable: no LLM in the product | none needed |
| Cross-tenant model leakage | Applies: a model trained on tenant A must never serve tenant B | models are trained per tenant only (one backtest call per tenant); registry rows are RLS-protected; artifacts live under the tenant's own directory (`ARTIFACT_DIR/orgs/<org_id>/`), removed with the org; foundation models are zero-shot and never trained on tenant data |
| Poisoned training data shifting forecasts | Applies | data contracts; promotion gate requires statistical evidence (studentised block bootstrap with alpha spending, ADR-0013) and admin approval; rollback on coverage breach (planned, product backend) |
| Unsafe artifact loading | Applies | see T14 |
| Model resource exhaustion | Applies | see T15; Chronos runs in batches of `batch_size` (default 64); its context is the SKU's weekly history, far below the models' context limits |

## Residual risks (accepted, documented)

- An operator with owner-role database access can read all tenants. This is mitigated only by access control
  outside the application and by the audit trail.
- TOTP is phishable. WebAuthn is not implemented.
- Rate limits live in Postgres. A large distributed attack needs an upstream WAF or CDN.
- Email deliverability and SPF/DKIM depend on the deployment's SMTP provider.
- Two concurrent Checkout requests made before any webhook arrives can both create Stripe sessions; nothing locks
  across the Stripe call, so an owner who completes both gets two subscriptions.
- There is no retention job yet: finished jobs (including `send_email` payloads with e-mail addresses) and export
  files are never purged.
- There is no key-rotation path for `SECRET_ENCRYPTION_KEY`. If it is lost or changed, MFA secrets cannot be
  decrypted and MFA endpoints fail with a server error.
- Suspected, not confirmed: the 15 s statement timeout also applies to the worker, so deleting a very large tenant
  in one cascade may time out on every attempt, leaving the org hidden but its data in place.
- A worker process exits on a database error in claim, record or maintenance and relies on the container restart
  policy; stale jobs are reaped only between jobs.
- Stripe and SMTP integrations are tested against local fakes, not the real services.
