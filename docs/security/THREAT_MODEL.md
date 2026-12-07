# Threat model

Method: STRIDE per trust boundary, then abuse cases. Each control is linked to where it is implemented and tested.
Status values refer to the latest security test run recorded in [`SECURITY_TESTING.md`](SECURITY_TESTING.md).

## Assets

| Asset | Why it matters |
|---|---|
| Merchant sales history, products, costs, inventory | Commercially sensitive. Leaking it to a competitor (another tenant) is the worst outcome. |
| Order proposals and exports | Drive real purchasing. Tampering changes money spent. |
| Model registry and artifacts | A swapped or poisoned model silently changes order quantities. |
| Credentials: password hashes, sessions, MFA secrets, API keys | Account takeover. |
| Billing state | Entitlement bypass, revenue loss. |
| Audit log | Accountability. Must be append-only. |

## Actors

Anonymous internet user; authenticated user of another tenant (the most important case); low-privilege member
(viewer or analyst) trying to escalate; a holder of a stolen API key; a malicious file uploader; a forged payment
webhook sender; an operator with database access (out of scope for prevention, in scope for audit).

## Trust boundaries

1. Browser ↔ API (public internet)
2. Merchant scripts ↔ ingest API (API key)
3. Stripe ↔ webhook endpoint
4. API/worker ↔ PostgreSQL (application role versus owner role)
5. Worker ↔ artifact store and foundation-model weights on disk
6. Uploaded file contents ↔ parser

## STRIDE analysis

| # | Boundary | Threat (STRIDE) | Control | Test |
|---|---|---|---|---|
| T1 | 1 | **S**: credential stuffing, brute force | argon2id; per-IP and per-account token buckets; progressive lockout; optional TOTP MFA | `tests/platform/test_auth*.py` |
| T2 | 1 | **S**: session theft or fixation | `__Host-` HttpOnly Secure SameSite cookie; only the hash is stored; token rotated on login, MFA and password change; idle and absolute expiry | session tests |
| T3 | 1 | **T**: CSRF on state-changing endpoints | per-session CSRF header token plus Origin check; SameSite=Lax | CSRF tests |
| T4 | 1 | **I**: account enumeration | identical responses and equalised timing for login, register, reset and resend | enumeration tests |
| T5 | 1, 4 | **I**: cross-tenant read or write (IDOR) | membership check per request; RLS with FORCE; app role is not owner and not BYPASSRLS; fail closed when no tenant is set | API and raw-SQL isolation tests |
| T6 | 1 | **E**: role escalation (viewer approves, analyst manages members) | single `require_role` dependency; role matrix tested for every role; last-owner protection | role-matrix tests |
| T7 | 1 | **T**: self-approval of purchase orders | approver must differ from creator unless the org has a single member | order tests |
| T8 | 2 | **S/E**: stolen or over-scoped API key | scoped keys; only the hash is stored; prefix-only display; revocation; restricted to ingest and read endpoints | API-key tests |
| T9 | 3 | **S/T**: forged or replayed webhook | HMAC-SHA256 signature over `t.payload` with 5-minute tolerance; idempotent processing keyed by event id; state machine ignores stale events | webhook tests |
| T10 | 6 | **D**: decompression bomb or huge file | size limit before parsing; gzip decompressed-size cap; row, column and cell-length caps; parsing in a time-limited worker job | upload tests |
| T11 | 6 | **T**: CSV formula injection in exports | prefix `'` on cells starting `= + - @`, tab or CR | export tests |
| T12 | 6 | **T**: data poisoning (unit errors, duplicate re-exports, shifted dates) | data contracts with quarantine and file rejection | contract tests (H5) |
| T13 | 5 | **T/E**: malicious model artifact | no pickle; JSON, LightGBM text and parquet only; SHA-256 manifest verified on load; weights loaded as safetensors from a configured directory with the Hub offline | artifact tests |
| T14 | 1 | **D**: compute exhaustion via expensive jobs | plan entitlements (SKUs, runs per month); one heavy job per org; per-kind wall-clock limit in a child process | worker and entitlement tests |
| T15 | 1 | **I**: sensitive data in logs or errors | error envelope without stack traces in production; structured logs exclude bodies, tokens and passwords; customer ids hashed at ingest | log review, error tests |
| T16 | 1 | **T**: XSS in the SPA | React escaping; no `dangerouslySetInnerHTML`; CSP `default-src 'self'`; JSON-only API | CSP header test, lint rule |
| T17 | 4 | **R**: actions without accountability | append-only audit log (UPDATE/DELETE revoked for the app role) for auth, membership, keys, approvals, exports, promotions, rollbacks, deletions | audit tests |
| T18 | 1 | **E**: billing bypass | entitlements derived server-side from the subscription row, never from the client; plan changes only via verified webhooks | entitlement tests |
| T19 | all | supply chain | lockfiles; `pip-audit` and `npm audit` in CI; pinned GitHub Actions; minimal base image | CI |

## AI/ML-specific risks

| Risk | Relevance | Control |
|---|---|---|
| Prompt injection, unsafe LLM output | Not applicable: no LLM in the product | none needed |
| Cross-tenant model leakage | Applies: a model trained on tenant A must never serve tenant B | models are trained per tenant only; registry rows are RLS-protected; foundation models are zero-shot and never trained on tenant data |
| Poisoned training data shifting forecasts | Applies | data contracts; promotion gate requires statistical evidence and admin approval; rollback on coverage breach |
| Unsafe artifact loading | Applies | see T13 |
| Model resource exhaustion | Applies | see T14; Chronos batch size and context capped |

## Residual risks (accepted, documented)

- An operator with owner-role database access can read all tenants. This is mitigated only by access control
  outside the application and by the audit trail.
- TOTP is phishable. WebAuthn is not implemented.
- Rate limits live in Postgres. A large distributed attack needs an upstream WAF or CDN.
- Email deliverability and SPF/DKIM depend on the deployment's SMTP provider.
