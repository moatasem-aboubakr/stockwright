# Security testing report (stage 3)

This round tested the Stockwright API, worker, database roles and dependencies. It ran on 2026-12-07,
against a local stack started for the purpose, with synthetic data only. Six findings were fixed, four
design limits were accepted, and one recommendation is open. Each finding has an entry in
[`ISSUES.md`](ISSUES.md).

**What this report does not claim.** It does not claim that the system is secure. It records which
controls were exercised, how, and what was observed. A passing test shows that one attack path behaved as
expected under the stated conditions, and nothing beyond that. Section 8 lists what was not tested.

## 1. Scope

**In scope:**
- The FastAPI application. Every route the API router mounts, 73 method-and-path pairs, was called by nine
  kinds of caller.
- The job worker: the ingest path and job error handling.
- The PostgreSQL roles and row-level security, probed as the runtime role.
- The production configuration checks.
- The Python and npm dependency trees.
- The git history.

**Out of scope:**
- The React SPA's own code: XSS testing in a browser, and its CSP as served by nginx.
- The nginx container and the compose stack as deployed. No compose plugin was available locally.
- Stripe and SMTP themselves. The webhook was tested with locally signed payloads, and e-mail went to the
  file outbox.
- Denial of service by volume.
- Third-party services of any kind. No external system was contacted. Static tools were fetched with `uvx`,
  and semgrep downloaded its public rule registry.

**Threat model:** [`THREAT_MODEL.md`](THREAT_MODEL.md). The Status column and the residual risks there were
updated from this round.

## 2. Environment

| Item | Value |
|---|---|
| Host | Apple M5 laptop, macOS 26.7.1. The user asked for light load, so the 1-minute load average was checked before each heavier step; it stayed between 2.4 and 5.4. |
| Runtime | Python 3.12.13 (`.venv`), FastAPI 0.165.2, Starlette 1.10.0, uvicorn 0.55.0, SQLAlchemy 2.1.10, psycopg 3.3.9, pydantic 2.14.4, pandas 3.1.2 |
| Database | PostgreSQL 17.12 in the `stockwright-pg` container (colima context `colima-p1`). Throwaway databases were bootstrapped with `tests/db_support.bootstrap_database`, exactly like production: `init.sql` roles, then Alembic as `stockwright_owner`; the app connects as `stockwright_api`. |
| Live API (development config) | `stockwright api --host 127.0.0.1 --port 8100`; `APP_ORIGIN=http://127.0.0.1:8100`; random 32-byte `SECRET_ENCRYPTION_KEY`; file e-mail outbox; default argon2 parameters (RFC 9106 low-memory) |
| Live API (production config) | `stockwright api --host 127.0.0.1 --port 8101` on the same database. Settings: `ENVIRONMENT=production`, `APP_ORIGIN=https://app.example.com`, `COOKIE_SECURE=true`, SMTP backend (never contacted), a synthetic `STRIPE_WEBHOOK_SECRET`. |
| Worker | `stockwright worker` against the same database, with `BACKTEST_FAMILIES=["naive","seasonal_naive","moving_average"]` and small bootstrap counts to keep the load light |
| Data | Two organisations, each with owner, admin, analyst and viewer, created entirely through the API: registration, e-mail verification from the outbox, invitations and acceptance. A third organisation came from `stockwright seed-demo --email demo-owner@example.com --password-stdin --org-name "Synthetic Demo Shop"`. All addresses are `@example.com`, and the demo data is the bundled CC BY 4.0 sample. |
| Harness controls | Plan limits block a fourth member on the free plan, so the operator set `organizations.plan = 'business'` for the two test organisations through the superuser connection, as a verified Stripe webhook would. Between probe groups, the `rate_limits` table was truncated, so that one group's spent tokens did not mask the next group's result. |

At the end, all three processes were stopped, the throwaway database was dropped, and the outbox and artifact
directories were deleted (section 9).

## 3. How to reproduce

The in-process suite runs against the same app and a throwaway database, through the product test fixtures:

```
HF_HUB_OFFLINE=1 DYLD_LIBRARY_PATH=.venv/lib/python3.12/site-packages/torch/lib \
  .venv/bin/python -m pytest tests/security -q -p no:cacheprovider
```

Last run, after the review corrections in section 7: `745 passed, 5 skipped in 20.44s`. The 5 skipped are the live tests, which need a running stack.
The counts per module are below.

| Module | Tests | Covers |
|---|---|---|
| `test_sec_route_matrix.py` | 661 | AUTHZ-01, AUTHZ-02: route inventory, and 73 routes × 9 principals |
| `test_sec_http.py` | 23 | headers, CORS, CSRF/Origin, error envelope, OpenAPI, metrics |
| `test_sec_input.py` | 22 | injection probes, NUL, traversal, upload abuse, wide headers, numbers, formula injection |
| `test_sec_auth.py` | 14 | enumeration, lockout, fixation, revocation, MFA bypass, reset tokens |
| `test_sec_abuse.py` | 12 | rate limits, API-key escalation, webhook, job flooding |
| `test_sec_disclosure.py` | 7 | secrets in configuration errors, SQL in job errors, mass assignment |
| `test_sec_live.py` | 5 | headers, CORS, Origin, cookies and login timing against a running stack (marker `live`) |
| `test_sec_rls.py` | 4 | FORCE RLS, role attributes, cross-tenant SQL, escalation attempts |
| `test_sec_idor.py` | 2 | every id route, both directions, with a state snapshot before and after |

To run the live tests against a stack you started yourself with synthetic data:

```
STOCKWRIGHT_SECURITY_LIVE_URL=http://127.0.0.1:8100 \
STOCKWRIGHT_SECURITY_LIVE_EMAIL=<synthetic verified account> STOCKWRIGHT_SECURITY_LIVE_PASSWORD=<its password> \
  .venv/bin/python -m pytest tests/security/test_sec_live.py -v -p no:cacheprovider
```

Results: 5 passed against `:8100`. Against `:8101`, with `STOCKWRIGHT_SECURITY_LIVE_ORIGIN=https://app.example.com`
added, 5 passed, including the `__Host-` cookie assertion.

The broader live probes reported in sections 4 to 6 were session-local Python scripts (httpx and psycopg)
that were not kept. Every check they made has an in-process counterpart in the suite above, named in the
Evidence column.

## 4. Static analysis and supply chain

| ID | Target | Command | Result |
|---|---|---|---|
| STATIC-01 | Python source | `uvx bandit -r src -ll` (bandit 1.9.4) | `No issues identified.` 16,530 lines scanned; 5 issues suppressed by reviewed `# nosec` comments: B615 (local-only model loading) and four B608 false positives, the catalog statements in `services/catalog.py` (built from module literals; the only runtime value is an `ORDER BY` taken from the `SORTS` allow-list after the key is checked) and the SKU filter in `services/uploads.py` (one of two fixed strings). Bandit does not honour ruff's `# noqa: S608`, so without these the CI `python-security` job and `make security` fail. Because bandit gives the other literals of those statements overlapping line ranges, it also logs two `nosec encountered (B608), but no failed test` warnings; the exit status is still 0. `tests/ops/test_ci_and_tooling.py` runs the CI bandit command (`-r src deploy -ll`). At `-l`, there are 4 Low B105 findings, all false positives: enum values and environment-variable *names* (`reset_password`, `auth.password_changed`, `auth.password_reset`, `STOCKWRIGHT_DEMO_PASSWORD`). |
| STATIC-02 | Python source | `uvx semgrep --config p/python --config p/owasp-top-ten --metrics=off src` (semgrep 1.188.0; the registry download worked) | `Ran 157 rules on 111 files: 0 findings.` These are the git-tracked files. A rerun with `--no-git-ignore`, which also covers the new untracked stage-3 files, gave `Ran 157 rules on 219 files: 0 findings.` |
| STATIC-03 | Locked Python dependencies | `uv export --frozen --all-extras --all-groups --no-hashes --no-emit-project` (uv 0.11.28; 476 lines), then `uvx pip-audit -r <file> --no-deps --disable-pip` (pip-audit 2.10.1) | `No known vulnerabilities found` |
| STATIC-04 | npm dependencies | `npm audit --json` in `web/` (npm 11.19.1) | 0 vulnerabilities in total (info, low, moderate, high and critical all 0), over 475 dependencies: 24 production, 452 development, 53 optional |
| STATIC-05 | Git history | `docker --context colima-p1 run --rm -v <repo>:/repo ghcr.io/gitleaks/gitleaks:v8.24.0 git /repo -v` | 17 commits, about 3.74 MB. 4 findings, all reviewed false positives (SEC-06): synthetic tokens in a web test, a planted fake key in a scanner test, and a code expression. After their fingerprints were added to `.gitleaksignore`, the CI form of the command (`--redact --exit-code 1 --gitleaks-ignore-path /repo/.gitleaksignore`) gave `no leaks found`. A `gitleaks dir` scan of the working tree found no leaks in `src`, `deploy`, `docs`, `experiments`, `kaggle`, `scripts`, `migrations`, `.github` or `web/e2e`, and only the same synthetic test literals in `tests` and `web/src`. |
| STATIC-06 | Licences | The `License-Expression` / classifier metadata of the 139 distributions in `.venv` (read with `importlib.metadata`), and the `license` field of every package in `npm ls --all` | The only copyleft Python dependency is psycopg / psycopg-binary 3.3.9 (LGPL-3.0-only). It is used unmodified as a dynamically imported library, which the LGPL permits under this project's Apache-2.0 licence. npm production dependencies: 23 packages, 13 MIT and 10 ISC. Development-only packages include MPL-2.0 (`axe-core`, `@axe-core/playwright`), CC-BY-4.0 (`caniuse-lite` data) and Python-2.0 (`argparse`); none ship in the built SPA's runtime code. |
| STATIC-07 | CodeQL (GitHub code scanning, Python and JavaScript/TypeScript) | the `codeql` workflow on every push to `main` | 4 alerts on the first run: three `py/log-injection` (webhook values in log fields; fixed, SEC-17) and one `py/clear-text-logging-sensitive-data` false positive (an environment variable's name in a message; reworded). |

## 5. Authentication and session tests

The live results come from the `:8100` stack unless marked otherwise. "Suite" names the in-process test
that repeats the check.

| ID | Target | Method | Expected | Result | Evidence |
|---|---|---|---|---|---|
| AUTHN-01 | Password policy | Register with too short, common (`password1234`), equal to the e-mail, and 129+ characters; then a 2,000-character password | 400 `weak_password` with each reason; 422 before hashing | `too_short`, `too_common`, `equals_email` and `too_long` each gave 400 `weak_password` with the matching reason; 2,000 characters gave 422 | live; platform suite `test_auth_flows.py` |
| AUTHN-02 | Enumeration, response bodies | Login for an unknown address versus a wrong password on a known account; register new versus existing; forgot and resend for known versus unknown | Byte-identical status and body | All identical (401/401, 202/202, 202/202, 202/202) | live; suite `test_sec_auth.py::test_login_register_forgot_and_resend_do_not_reveal_accounts` |
| AUTHN-05 | Enumeration, login timing | 20 interleaved pairs, unknown address versus wrong password on a known account. Buckets and lockout were reset every 4 pairs. | Median difference within the interquartile spread | Three runs (unknown vs known, milliseconds): 36.4 (IQR 29.2–38.2) vs 37.4 (27.8–38.4); 34.0 (33.2–35.6) vs 34.7 (34.4–36.2); 42.9 (36.6–44.4) vs 43.8 (37.6–48.0). The differences were 1.0, 0.7 and 0.8 ms. | live; suite `test_sec_live.py::test_login_timing_does_not_reveal_accounts` (8 pairs) |
| AUTHN-06 | Lockout | 5 wrong passwords, then the right one | The right password is refused with the same body | 401 `invalid_credentials`; the database shows `failed_logins = 5` and `locked_until` in the future | live; suite `test_sec_auth.py::test_lockout_refuses_even_the_right_password_with_the_same_answer` |
| AUTHN-07 | Session fixation | Plant a cookie value (an attacker's own live session) before the victim logs in | A fresh token is issued, and the carried session is revoked | The token changed; the planted session gave `/auth/me` 401 | live; suite `test_sec_auth.py::test_a_planted_session_cookie_is_replaced_and_dead` |
| AUTHN-08 | Rotation on re-login | Log in twice from one browser | Session token and CSRF token both rotate; the old token gives 401 | Both rotated; old token 401 `not_authenticated` | live |
| AUTHN-09 | Session revocation | Revoke one's own other session; revoke another user's session id | Own: 204, then 401. Foreign: 404, and that session is untouched | 204 / 401; foreign 404 `session_not_found`, still signed in | live; suite `test_sec_auth.py::test_revocation_and_logout_are_server_side` |
| AUTHN-10 | Logout | Replay the cookie after logout | 401 | 401 | live; suite as above |
| AUTHN-11 | MFA step skipped | With a password-only (pending) session, call every signed-in and organisation route | 401 `mfa_required` everywhere except `/auth/login/mfa` and `/auth/logout` | Live: 6 routes sampled, all 401. Suite: all 60 signed-in and organisation routes, 401 `mfa_required` | suite `test_sec_auth.py::test_a_pending_mfa_session_opens_nothing_but_the_mfa_step` |
| AUTHN-12 | TOTP replay | Complete MFA, then present the same code on a second login | Second use 401; token rotated on MFA completion | First 200 (token rotated), replay 401 `invalid_mfa_code`. The code used at enrolment was also refused afterwards (replay protection). | live; suite `test_sec_auth.py::test_mfa_codes_cannot_be_replayed_or_reused` |
| AUTHN-13 | Recovery code reuse | Use a recovery code, then reuse it as typed, upper-cased and space-separated | First use 200; every reuse 401 | 200 / 401 / 401 | live; suite as above |
| AUTHN-14 | TOTP brute force | Wrong codes on one pending session | 429 within 10 attempts | 10 × 401, then 429 | live; suite `test_sec_auth.py::test_second_factor_guessing_is_rate_limited` |
| AUTHN-15 | Non-ASCII TOTP digits | `１２３４５６` (full-width) and other scripts' digits | 401 `invalid_mfa_code` | **Before the fix: 500** (SEC-02). After: 401 | live; suite `test_sec_auth.py::test_non_ascii_digits_are_an_invalid_code_not_a_server_error` |
| AUTHN-16 | Reset token reuse and expiry | Reset, reuse the token, then request a new token and expire it in the database | Reuse 400 `invalid_token`; expired 400; sessions ended | First 200; reuse 400 `invalid_token`; expired 400 `invalid_token`; the pre-reset session gave `/auth/me` 401 | live; suite `test_sec_auth.py::test_reset_tokens_are_single_use_expire_and_end_sessions` |
| AUTHN-17 | Reset token lifetime | `expires_at - created_at` | 60 minutes | 60 | live |
| AUTHN-18 | MFA enrolment by a stolen session | With only the session cookie and CSRF token: `POST /auth/mfa/setup`, then `POST /auth/mfa/enable` with a valid code from the returned secret, without a password and with a wrong one | Refused; no recovery codes; MFA stays off and the owner signs in with the password alone | **Before the fix: 200 with 10 recovery codes**, and the owner's next sign-in stopped at the MFA step (SEC-13). After: 422 without a password, 400 `invalid_password` with a wrong one, MFA off | suite `test_sec_auth.py::test_a_stolen_session_cannot_enrol_its_own_authenticator_without_the_password` |
| AUTHN-19 | Sessions after enabling MFA | An older session and a copy of the current cookie exist; the owner enables MFA with password and code | Both copies 401; the current session's token and CSRF token rotate | **Before the fix: the older session kept working (200, unsafe requests 201)** (SEC-13). After: both 401 `not_authenticated`; the old CSRF token gives 403 `csrf_failed`, the new one works | suite `test_sec_auth.py::test_enabling_mfa_rotates_the_session_and_ends_every_other_one` |
| AUTHN-20 | Organisation deletion by a stolen session | The owner has MFA on. With only the session cookie and CSRF token: `DELETE /orgs/{org_id}` with the slug read from `GET /orgs/{org_id}`, then with a wrong password, then with the password but no code | Refused; the organisation survives a worker run; with password and a fresh code, 202 | **Before the fix: 202 `delete_org` with the slug alone, and the job removed every organisation row** (SEC-14). After: 422 without a password, 400 `invalid_password`, 400 `invalid_mfa_code`; the organisation is still served after `run_jobs`; password plus code gives 202 | suite `test_sec_auth.py::test_a_stolen_session_cannot_delete_an_organisation_without_reauthenticating` |
| PROD-01 | Cookie in the production config (`:8101`) | `Set-Cookie` of a login | `__Host-` prefix, Secure, HttpOnly, SameSite=Lax, Path=/, no Domain | `__Host-sw_session=<token>; HttpOnly; Max-Age=604800; Path=/; SameSite=lax; Secure` | live; suite `test_sec_live.py::test_session_cookie_attributes` |
| PROD-02 | HSTS and OpenAPI in production | `GET /healthz`, `GET /api/v1/openapi.json` | HSTS of at least one year; OpenAPI 404 | `max-age=63072000; includeSubDomains`; 404 | live; suite `test_sec_http.py::test_production_hides_openapi_and_sends_hsts` |
| PROD-03 | `http` Origin against an `https` APP_ORIGIN | Login with `Origin: http://127.0.0.1:8101` | 403 | 403 `origin_rejected` | live |
| PROD-05 | Unsafe production configuration | Start `stockwright api` with the development settings and `ENVIRONMENT=production` | Refuses to start | Exit 1: `unsafe production configuration: the file email outbox is for development only; COOKIE_SECURE must be true; APP_ORIGIN must use https`. Before SEC-04's fix the error also printed `input_value={...}` | live |

## 6. Authorisation, HTTP layer, input, abuse and database tests

### 6.1 Authorisation

| ID | Target | Method | Expected | Result | Evidence |
|---|---|---|---|---|---|
| AUTHZ-01 | Route inventory | Enumerate `PLATFORM_ROUTERS` and `PRODUCT_ROUTERS`; compare them with the §5/§5.1 table in `tests/security/security_support.py` (written from the architecture document) and with the OpenAPI paths | Every mounted route has an expectation; none is stale; OpenAPI lists the same routes, plus the deliberately hidden `/metrics` | 73 routes, all classified | suite `test_sec_route_matrix.py::test_every_mounted_route_is_in_the_matrix`, `::test_the_openapi_document_lists_the_same_routes` |
| AUTHZ-02 | Role and scope matrix | Each of the 73 routes called by owner, admin, analyst, viewer, a signed-in non-member, anonymous, a `read` key, an `ingest:write` key, and another organisation's `read` key. Allowed callers use non-existent ids and empty bodies, so nothing changes. | Allowed: reaches the endpoint. Refused: exactly the prescribed code (`forbidden`, `org_not_found`, `not_authenticated`, `session_required`, `insufficient_scope`, `api_key_required`) | 657 route × caller cases passed. Outsiders get a byte-identical answer for an existing organisation and a random id. | suite `test_sec_route_matrix.py::test_route_matrix`, `::test_org_routes_answer_outsiders_exactly_like_a_missing_organisation` |
| AUTHZ-03 | IDOR | Every route with an id besides `org_id` (21 routes). The owner of one tenant calls their own organisation's path with the other tenant's real ids (upload, backtest, model, run, proposal, export job, API key, invitation, member, session, SKU), in both directions. Each call is compared with a call using random ids. | 404 `<thing>_not_found`, identical to a missing id, and no state change | All 404 and identical to the control; a database snapshot before and after was unchanged (proposal status, model stage, product MOQ, key revocation, invitation, member role, session, upload count). Live: 40 requests over the OpenAPI routes, all 404. A non-member on every `/orgs/{org_id}` route of the demo organisation got 404 `org_not_found` (no 422 leak). | suite `test_sec_idor.py`; live AUTHZ-IDOR-LIVE, AUTHZ-IDOR-ORG |
| AUTHZ-04 | Mass assignment | Extra fields in the bodies: `plan`, `slug`, `id` on organisations; `email_verified_at`, `is_platform_admin` on register; `org_id` on keys, members, supply settings and products; `role` and `org_id` when accepting an invitation | Ignored (stored values unchanged), or 422 where the model forbids extras | The plan stayed `free` and the slug was derived; the registered user was unverified and not an admin; the key and membership stayed in their own organisation; supply settings and products gave 422; the invited role was kept | live; suite `test_sec_disclosure.py::test_extra_fields_cannot_set_protected_attributes`, `test_sec_auth.py::test_role_cannot_be_chosen_when_accepting_an_invitation` |

### 6.2 HTTP layer

| ID | Target | Method | Expected | Result | Evidence |
|---|---|---|---|---|---|
| HDR-01 | Security headers | 200 JSON, 200 OpenAPI, 200 CSV export, 200 ZIP export, 401, 403 (origin), 403 (csrf), 404 (route and org), 405, 413, 422 and 500 | All eight §7 headers, with exact values; no `Access-Control-*` | All present on every type | live; suite `test_sec_http.py::test_security_headers_on_every_response_type`, `::test_headers_and_envelope_on_unhandled_errors` |
| HDR-02 | Export download names | `Content-Disposition` of the CSV and ZIP exports | `attachment` with server-made names | `purchase-order-<uuid>.csv`, `stockwright-export-<slug>-<date>.zip` | live |
| HDR-03 | Responses from uvicorn itself | Raw socket, `Content-Length: ²` | — | `400 Bad Request` with the body `Invalid HTTP request received.` and no security headers (SEC-10, accepted) | live |
| CORS-01 | CORS | Preflight and a credentialed GET from `https://evil.example`, `null` and the app origin | No `Access-Control-*` headers at all | None (the preflight answers 405) | live; suite `test_sec_http.py::test_cors_is_not_enabled_for_any_origin` |
| CSRF-01 | CSRF and Origin | A cookie-authenticated `PATCH /orgs/{id}` and `POST /orgs` with: no token; a wrong token; another session's token; a foreign Origin; no Origin or Referer; `Origin: null`; a userinfo trick (`http://127.0.0.1:8100@evil.example`); a port-suffix trick; a foreign Referer; and cross-site form, multipart and text/plain bodies | 403 `csrf_failed` / `origin_rejected`; nothing changed | All 403 with the expected code; the organisation name was unchanged | live; suite `test_sec_http.py::test_unsafe_requests_need_the_app_origin`, `::test_cross_site_and_tokenless_writes_are_refused` |
| CSRF-02 | Control | Same Origin, or a same-site Referer only, with the session's token | 200 | 200 / 200 | live |
| CSRF-03 | Non-ASCII Origin | `Origin: http://évil.example` (UTF-8 bytes) on login | 403 | **Before the fix: 500** (SEC-02). After: 403 `origin_rejected` | live; suite `test_sec_http.py::test_non_ascii_origin_is_rejected_not_a_server_error` |
| CSRF-04 | `Authorization` header plus cookie | `Bearer junk` / `Basic …` with the session cookie and no CSRF token | The cookie never authorises on its own; nothing is created | 403 `csrf_failed`, or 401 `invalid_api_key` / `session_required`; no organisation was created | live; suite `test_sec_http.py::test_an_authorization_header_never_turns_a_cookie_into_a_credential` |
| ERR-01 | Error envelope | A 422 with a password in the body; JSON nested 200,000 levels deep; invalid JSON; `NaN` literal; an unhandled exception | No input echo, no traceback | 422 without the input; deep nesting 400 `bad_request`; 500 gives the generic envelope only | live; suite `test_sec_http.py::test_validation_errors_do_not_echo_inputs`, `::test_malformed_and_deeply_nested_json_is_a_client_error`, `::test_headers_and_envelope_on_unhandled_errors` |
| ERR-02 | Docs UIs and metrics | `/docs`, `/redoc`, `/api/v1/docs`, `/api/v1/redoc`; `/metrics` with no token, a wrong token, a non-ASCII token and the right token | Docs 404; metrics 404, 404, 404, 200 | As expected | live; suite `test_sec_http.py::test_metrics_need_the_internal_token` |

### 6.3 Input handling

| ID | Target | Method | Expected | Result | Evidence |
|---|---|---|---|---|---|
| INPUT-01 | Upload file names | `../../../etc/passwd.csv` and a backslash-and-slash traversal | Display name only; file stored by SHA-256 | `passwd.csv`, `evil.csv`; stored at `org_root/uploads/<sha256>` | live; suite `test_sec_input.py::test_upload_names_are_display_only` |
| INPUT-02 | SQL injection and range probes on the catalogue | `q` = `' OR 1=1--`, `%`, `_`, `\`, `'; DROP TABLE products;--`; `sort`/`cls` injections; `offset` = -1, `1 OR 1=1`, 10,000,001; `limit` = 0, 201; `q` of 101 characters | `q` matched literally (0 rows); others 422 | As expected. `q=%00`: **before the fix 500** (SEC-03), after 400 `invalid_input` | live; suite `test_sec_input.py::test_catalog_search_sort_and_paging_resist_injection`, `::test_nul_characters_are_a_client_error_not_a_server_error` |
| INPUT-03 | Path traversal in `{sku}` | `..%2F..%2Fetc%2Fpasswd`, `%2e%2e/...`, `....//`, `%5C..` | 404 `sku_not_found`; a SKU is a lookup key, never a path | As expected; `a%00b` gave 500 before the fix and 400 after | live; suite `test_sec_input.py::test_sku_path_parameters_are_lookup_keys_not_paths` |
| INPUT-04 | CSV formula injection | SKUs `=1+1` and `@SUM(A1)`, and descriptions `=HYPERLINK(...)` and `\t-2+3`, carried through backtest, promotion, forecast and an approved proposal's CSV export | Text cells beginning `= + - @ TAB CR` are prefixed with `'`; numbers stay numbers | Prefixed (`"'=HYPERLINK(""http://example.com"",""x"")"`) | live; suite `test_sec_input.py::test_purchase_order_export_neutralises_formulas` |
| INPUT-05 | Upload abuse at the request | Gzip bomb (201 MiB of `0` in 200 KiB); invalid UTF-8; Latin-1; empty; `.exe`; a `.gz` name that is not gzip; truncated gzip; NUL bytes | 400 with a specific code; no job queued | `decompressed_too_large`, `bad_encoding`, `bad_encoding`, `empty_file`, `unsupported_file_type`, `malformed_gzip`, `malformed_gzip`. NUL: **before the fix accepted, then the job crashed** (SEC-03); after, 400 `bad_encoding` | live; suite `test_sec_input.py::test_unusable_uploads_are_refused_at_the_request` |
| INPUT-06 | Oversized bodies | A 25 MiB + 10 B upload (by Content-Length); a 27 MiB chunked ingest body with no length; a 1.25 MiB chunked JSON body | 413 | 413 `payload_too_large` for all three | live |
| INPUT-07 | Hostile content judged by the worker | BOM with CRLF; a 50,000-column header; 40,000 identical column names; a 1 MiB cell; unbalanced quotes; a formula SKU | Accepted, or rejected with a report; no crashed job | BOM/CRLF accepted; both headers `too_many_columns`; `cell_too_long`; `malformed_csv`; the formula SKU was stored (and escaped on export). Worker job time for the 40,000-name header: **6.235 s before the fix** (SEC-01), 1.151–1.696 s for all jobs after | live worker log; suite `test_sec_input.py::test_wide_headers_are_rejected_before_pandas_parses_them` |
| INPUT-08 | Non-finite and out-of-range numbers | `NaN`, `Infinity`, `-Infinity`, `1e309`, `1e400`, a 23-digit integer, `1.5` for an integer field, lower-case or decomposed currency; product `unit_cost NaN`, `moq 1e20`, negative lead time, `case_pack 0` | 422 | 422 for each (`-0.0` for a CV is a legal zero and gave 200) | live; suite `test_sec_input.py::test_numbers_must_be_finite_and_in_range` |
| INPUT-09 | ReDoS candidates | The regular expressions in `src/stockwright/app` (request id, currency, sort, class, control characters, slug, SHA-256 name, e-mail redaction), and `EmailStr` on 0.5–0.9 MB hostile addresses | No super-linear cost on request input | The route patterns are anchored and linear. Hostile e-mail addresses are refused in under 1 ms (length checks). `services/emails.redact_addresses` was quadratic on long `@`-free runs, though it only sees server-side error text (SEC-09, fixed in stage 4) | suite `test_sec_input.py::test_email_validation_is_fast_on_hostile_addresses`; in-process timing (SEC-09) |

### 6.4 Abuse controls

| ID | Target | Method | Expected | Result | Evidence |
|---|---|---|---|---|---|
| ABUSE-01 | Login per account | 11 wrong passwords for one address, then an upper-cased variant | 429 after 10; the variant shares the bucket | 10 × 401, then 429 with `Retry-After: 90`; the variant 429 | live; suite `test_sec_auth.py::test_per_account_bucket_is_shared_by_case_and_space_variants` |
| ABUSE-02 | Login per IP | 31 attempts with distinct unknown accounts from one IP | 31st 429 | 30 × 401, then 429 | live; suite `test_sec_abuse.py::test_login_is_limited_per_ip_across_accounts` |
| ABUSE-03 | Reset and verification mail per address | 4 requests each, including a case variant | 4th 429 | `[202, 202, 202, 429]`; the variant 429 | live; suite `test_sec_abuse.py::test_reset_and_verification_mail_is_limited_per_address` |
| ABUSE-04 | Register per IP | 11 registrations | 11th 429 | 10 × 202, then 429 (also hit, unplanned, while seeding: 10 per hour) | live; suite `test_sec_abuse.py::test_registration_is_limited_per_ip` |
| ABUSE-04b | Uploads per organisation | 31 distinct uploads | 31st 429 | 30 × 201, then 429 | suite `test_sec_abuse.py::test_uploads_are_limited_per_organisation` |
| ABUSE-05 | API-key scope escalation | Read key: upload, ingest, mint a key, change supply settings, members, audit, `/auth/me`, `/orgs`, another organisation's catalogue. Ingest key: read, backtest. Also lower-case `bearer`, a tampered secret, and `Basic` with a valid cookie | Only scoped endpoints of the key's own organisation | 401 `session_required` / 403 `insufficient_scope` / 404 `org_not_found` as prescribed; lower-case scheme 200; tampered 401; `Basic` with cookie 401 | live; suite `test_sec_abuse.py::test_api_keys_cannot_escalate` |
| ABUSE-06 | Revoked key, and keys of a deleted organisation | Use after revocation; use after `DELETE /orgs/{id}` | 401 `invalid_api_key` | As expected | live (revocation only); suite as above (both) |
| ABUSE-07 | Job flooding | 3–5 repeats each of `POST /backtests`, `/cycles`, `/forecasts`, `/export` | One active job per kind | Backtests 202 then 409 `backtest_in_progress`; cycles, forecasts and exports returned the same job id | live; suite `test_sec_abuse.py::test_job_requests_are_deduplicated_not_queued_without_bound` |
| ABUSE-08 | Heavy jobs per organisation | Running heavy jobs, counted during the flood | At most 1 | 0 and 1 in the two observations | live |
| ABUSE-09 | Synchronous proposal cost | 3 × `POST /order-proposals` on the 42-SKU demo, three runs | Measured | 42–63 ms, 39–77 ms and 64–89 ms; no rate limit (SEC-08) | live |
| ABUSE-10 | Stripe webhook (`:8101`) | No signature; wrong secret; signature over another body; `v0` only; no timestamp; t − 301 s; t + 301 s; valid; replay | 400 `invalid_signature` / `stale_signature`; valid 200; replay `duplicate` | As expected. A foreign Origin is irrelevant on this machine endpoint (400 by signature) | live; suite `test_sec_abuse.py::test_webhook_signature_tolerance_and_replay` |
| ABUSE-11 | Malformed `Stripe-Signature` | A 5,000-digit `t`; non-ASCII `v1`; Unicode digits | 400 | **Before the fix: 500** for the first two (SEC-02); after, 400 `invalid_signature` | live; suite `test_sec_abuse.py::test_malformed_signature_headers_are_refused_not_server_errors` |

### 6.5 Row-level security and database roles

These checks ran as `stockwright_api`, both on the live database and in the suite.

| ID | Target | Method | Expected | Result | Evidence |
|---|---|---|---|---|---|
| RLS-01 | FORCE RLS | `pg_class.relforcerowsecurity` for the RLS tables | Every tenant table forced | 15/15 forced. Tables that have `org_id` but no RLS: `api_keys`, `audit_log`, `jobs`, `memberships`, `one_time_tokens`, `subscriptions`, `usage` (platform tables, application-filtered; SEC-07) | live; suite `test_sec_rls.py::test_every_tenant_table_forces_rls_and_the_roles_cannot_bypass_it` |
| RLS-02 | Role attributes | `pg_roles`, `pg_auth_members` | No SUPERUSER, BYPASSRLS, CREATEROLE or CREATEDB; the api role inherits app with `SET FALSE` | As expected | live; suite as above |
| RLS-03 | Unbound reads | `SELECT count(*)` on every tenant table without `app.org_id` | 0 rows | 0 visible, against 10,757 rows seen by the superuser | live; suite `test_sec_rls.py::test_the_app_role_cannot_cross_tenants` |
| RLS-04 | Bound to tenant A, reading B by explicit `org_id` | `WHERE org_id = <B>` | 0 rows | 0 | live; suite as above |
| RLS-05 | Cross-tenant writes | Insert for B while bound to A; update or delete B's rows; move A's row to B; insert unbound | Refused, or 0 rows | `new row violates row-level security policy` for the inserts and the move; update and delete affected 0 rows | live; suite as above |
| RLS-06 | Escalation | `SET ROLE` (app, owner, postgres); `SET SESSION AUTHORIZATION`; `row_security = off`; `ALTER TABLE … NO FORCE` / `DISABLE ROW LEVEL SECURITY`; `DROP` / `CREATE POLICY`; `CREATE TABLE` / `FUNCTION`; `UPDATE`/`DELETE`/`TRUNCATE audit_log`; `pg_read_file`; `COPY … TO PROGRAM`; `CREATE EXTENSION`; `GRANT`; `ALTER ROLE … BYPASSRLS` | Every statement refused | All refused (InsufficientPrivilege, or the "query would be affected by row-level security policy" error for `row_security = off`) | live; suite `test_sec_rls.py::test_the_app_role_cannot_switch_rls_off_or_escalate` |
| RLS-07 | Binding is open to the role | `set_config('app.org_id', <other tenant>)` as the app role | Possible by design (SEC-07) | Sees the other tenant's 42 products | live; suite `test_sec_rls.py::test_binding_a_tenant_is_open_to_the_app_role_by_design` |

### 6.6 Information disclosure

| ID | Target | Method | Expected | Result | Evidence |
|---|---|---|---|---|---|
| DISC-01 | Configuration errors | `Settings(...)` with a bad `DATABASE_URL` containing a password, and malformed encryption keys | No secret value in the error text | **Before the fix the value was printed** (SEC-04); after, it is not | suite `test_sec_disclosure.py::test_configuration_errors_do_not_echo_secret_values` |
| DISC-02 | Job error text | `jobs.error` after a database error | No SQL statement | **Before the fix it contained `[SQL: INSERT INTO products ...]`** (SEC-05); after, `DataError: DataError: PostgreSQL text fields cannot contain NUL (0x00) bytes` | live worker log; suite `test_sec_disclosure.py::test_job_errors_shown_to_members_carry_no_sql` |

## 7. Fix verification

**Regression tests fail without their fixes.** Every fix was reverted *in memory*, by a throwaway pytest
plugin that monkeypatches the old implementations back in; no repository file was touched. The regression
tests were then run against the reverted code:
- 15 of the regression cases failed, covering SEC-01, SEC-02, SEC-03 (uploads) and SEC-05.
- `test_nul_characters_are_a_client_error_not_a_server_error` failed once the `DataError` handler was
  removed (SEC-03).
- 3 of the 4 `test_configuration_errors_do_not_echo_secret_values` cases failed with
  `hide_input_in_errors=False` (SEC-04).

With the fixes in place, all of them pass. Some parametrised cases also pass on the old code, by design:
- Unicode digits in `Stripe-Signature`: the server decodes the header as Latin-1, so the old code never saw
  them as digits.
- A zero-width-prefixed Origin: it is unparseable either way.

These cases pin the behaviour; they are not regression proof.

**Independent review (same day).** A second engineer re-ran the suite, and reverted the fixes in a scratch
copy of `src/stockwright` that was imported first through `PYTHONPATH`. The in-process suite, without the
route matrix, then gave `20 failed, 61 passed, 5 skipped`, which matches the counts above. The review
found two gaps in the fixes, and both are now closed with regression tests (ISSUES.md, "Review correction"
under SEC-01 and SEC-05):
- SEC-01: a leading blank line, or a quote inside a field, made `header_width` count fewer columns than
  pandas parses. The new cases fail on the first version of the fix (`3 failed, 3 passed` for the header
  tests) and pass on the corrected one.
- SEC-05: the driver's text could still carry `LINE n:` statement excerpts and `CONTEXT` lines. The new
  test fails on the first version.

After the correction, the gitleaks CI command was re-run with the locally cached image, with
`--pull never --network none`. It reported `17 commits scanned` and `no leaks found`.

**Live before and after.** The same probe set ran against the live stack before and after the fixes,
counted from the process logs:

| Process | Unhandled errors (`"unhandled error"` / `"job handler raised"`), before | After |
|---|---|---|
| API, development config (`:8100`) | 8 | 0 |
| API, production config (`:8101`) | 2 | 0 |
| Worker | 3 | 0 |

## 8. Limits of this round (not tested, or tested only partly)

- **Browser-side:**
  - The SPA was not tested in a browser: DOM XSS, the CSP served by nginx, clickjacking of the static site,
    and the `#token=` fragment handling.
  - The nginx proxy (`deploy/static/`) was not run. Its header and `/metrics` blocking claims rest on the
    devops tests.
- **Scale:**
  - No load or volumetric denial-of-service testing was done.
  - Worst-case worker memory under the configured upload caps (1,000,000 rows × 64 columns within 200 MiB
    decompressed) was not measured.
  - Proposal cost was measured on 42 SKUs here and at 1,000 SKUs by the benchmarks (about 0.7 to 0.9 s per
    request); the 5,000- and 20,000-SKU plan limits were not measured (SEC-08).
- **Timing:** Enumeration timing was measured from one client on localhost, with 20 pairs (live probe) and
  8 pairs (committed test). A remote attacker sees more noise, but also many more samples. The argon2
  parameters were the defaults.
- **Third-party integrations:** Stripe and SMTP were not exercised against the real services. The webhook
  was tested with locally signed events.
- **CSV formula escaping:** It covers `= + - @ TAB CR`, per ARCHITECTURE §7. Whether other leading
  characters (for example a line feed, or full-width forms) are evaluated by particular spreadsheet
  applications was not tested.
- **Deployment and infrastructure:**
  - The operator side: backup encryption, host hardening, TLS termination and secret storage.
  - The Postgres superuser and owner roles: an operator with owner-role access can read every tenant
    (THREAT_MODEL residual risk).
- **Other workstreams:** Code that other stage-3 workstreams were changing during this round (retention,
  privacy redaction, reliability) was scanned (STATIC-01, STATIC-02) and exercised indirectly by the suite,
  but it was not reviewed in depth.

## 9. Clean-up

- The `:8100` and `:8101` API processes and the worker were stopped. A port check (`lsof` on 8100–8109)
  showed nothing listening.
- The throwaway database `sw_sec_live_*` was dropped with `tests/db_support.drop_database`.
- The scratch outbox and artifact directories, which held only synthetic data, were deleted.
- The in-process suite creates and drops its own `sw_test_*` database.
