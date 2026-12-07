# Privacy and data-retention review

**Status: engineering review.** This document describes what personal data Stockwright stores, why, where,
for how long and who can reach it, as built in this repository. It is written by engineers for engineers and
operators. It is **not legal advice, not a data-protection impact assessment and not a compliance
certification**. The "rationale" column uses legal-basis-style wording only to make the purpose of each item
explicit; whether a given deployment meets GDPR, UK GDPR, CCPA or any other regime depends on the operator,
its contracts and its jurisdiction, and must be assessed by someone qualified to do so.

Related documents: ARCHITECTURE §4 (schema), §6 (worker), §7 (security); THREAT_MODEL; RUNBOOK §11 (deletion
requests); OBSERVABILITY §5 (log fields). Where those documents still say that there is no retention job,
this review and `src/stockwright/app/services/retention.py` supersede them.

Roles, in plain terms: a merchant (the **organisation**) uploads its own sales data and decides what goes in;
for that data the deployment operator acts on the merchant's behalf. Account data (users' e-mail addresses,
sessions, audit trail) is kept by the operator to run the service.

## 1. Data inventory

Defaults are those of `src/stockwright/app/config.py` and `deploy/`; every retention period below is
configurable (`STOCKWRIGHT_RETENTION_*`, see `deploy/.env.example`).

| # | Category and fields | Location | Purpose | Rationale (legal-basis style) | Retention | Who can access |
|---|---|---|---|---|---|---|
| 1 | Account identity: `users.email`, `display_name`, `email_verified_at`, `created_at` | Postgres `users` | Sign-in, transactional e-mail, showing co-members who is who | Needed to provide the service the user signed up for | Until account deletion; then the row becomes a tombstone (`deleted-<id>@deleted.invalid`, "Deleted user"; id and timestamps kept so `created_by`-style references stay valid) | The user; members of the same organisation see e-mail and name in the member list and in the organisation export; operators with database access |
| 2 | Credentials: `password_hash` (argon2id), `mfa_secret_enc` (AES-256-GCM under `SECRET_ENCRYPTION_KEY`), MFA recovery code hashes (SHA-256), `mfa_last_step` | `users`, `mfa_recovery_codes` | Authentication | Security of the account | Until changed; removed or replaced at account deletion | Nobody through the API; never exported, never logged (tested, §8) |
| 3 | Sessions: token and CSRF hashes (SHA-256), client IP, user agent, timestamps | `sessions` | Authentication; lets the user review and revoke sessions; account-takeover investigation | Security (legitimate-interest style) | Deleted 30 days after the session ended (absolute expiry 7 days, idle expiry 12 hours, or revocation); deleted at once at account deletion | The user (session list); operators |
| 4 | One-time tokens: SHA-256 of e-mail verification, password reset and invitation tokens; invitations also hold the invitee's e-mail, role and inviter id | `one_time_tokens` | Account verification, password reset, invitations | Needed to provide the requested action | Validity 24 h / 60 min / 7 days; rows deleted 7 days after use or expiry | Organisation admins see pending invitations; owners get them in the export |
| 5 | Organisation and membership: name, slug, plan; member roles | `organizations`, `memberships` | Tenancy, authorisation | Needed to provide the service | Until organisation deletion | Members |
| 6 | API keys: name, prefix, SHA-256 hash, scopes, creator, last use | `api_keys` | Machine access | Needed to provide the service; security | Until organisation deletion | Admins; owners in the export (never the hash) |
| 7 | Billing: Stripe customer and subscription ids, plan, status | `subscriptions` | Billing state | Contract and billing | Until organisation deletion | Admins (`GET /billing`) |
| 8 | Stripe webhook events: full event payload (a completed Checkout carries the payer's e-mail, name and address as entered at Stripe) | `billing_events` | Idempotent, ordered processing of billing events | Contract and billing | Payload reduced to id, type and creation time 90 days after processing; the reduced row is kept (duplicate detection). Events never processed keep their payload (§9) | Operators only |
| 9 | Usage counters per month | `usage` | Plan limits | Contract | Until organisation deletion | Admins; owners in the export |
| 10 | Job queue: payloads (ids; `send_email` jobs addressed by e-mail carry the address), results, error text | `jobs` | Asynchronous work | Needed to provide the service | `send_email` payloads reduced to the template name 30 days after the job finished; finished jobs deleted after 90 days except jobs with an idempotency key, jobs referenced by another row, and failed `delete_org` jobs (§5); account deletion redacts the user's e-mail jobs at once | Members can fetch their organisation's jobs by id; owners get them in the export (no payloads) |
| 11 | Rate-limit buckets: key = bucket name + first 32 hex characters of SHA-256 of the case-folded IP address or e-mail address | `rate_limits` | Abuse prevention | Security (legitimate-interest style) | Deleted 24 hours after the last hit (must exceed the slowest bucket's refill; validated at start-up) | Operators only |
| 12 | Audit log: actor user/API-key ids, organisation id, action, target, client IP, details | `audit_log` (append-only for the application) | Accountability, security investigation | Security and accountability (legitimate-interest style) | Entries kept for the life of the deployment; the IP is cleared after 365 days (the database refuses anything under 30); a deleted organisation's entries lose their `details` at deletion (§6.2) | Organisation admins (their organisation's entries, including the IP, through `GET /orgs/{org_id}/audit`); owners in the export (without IP); operators |
| 13 | Tenant business data: order lines (order id, SKU, time, quantity, price, `customer_ref`), products, demand, inventory, supply settings, models, backtests, forecasts, proposals, gate decisions, monitoring | 15 tenant tables, row-level security per organisation | The product: forecasts and order proposals | Processing on the merchant's behalf | Until organisation deletion | Members by role; API keys with the `read` scope |
| 14 | `customer_ref`: HMAC of the merchant's customer id (§7) | `order_lines`, quarantine rows | Distinguishing repeat customers without storing their ids | Data minimisation | As item 13 | As item 13 |
| 15 | Raw uploads: the uploaded file, byte for byte (a `customer_id` column, if present, is stored as uploaded) | `ARTIFACT_DIR/orgs/<org_id>/uploads/<sha256>` | Ingest and re-ingest | Processing on the merchant's behalf | Deleted 180 days after the upload was last processed (accepted or rejected); files of pending uploads are kept | Operators (filesystem) only; not downloadable through the API |
| 16 | Quarantine rows: rows the ingest rejected, as uploaded except that `customer_id` is replaced by its HMAC; at most 1,000 per upload | `quarantine_rows` | Showing the merchant what to fix | Processing on the merchant's behalf | Deleted 180 days after the upload was last processed; the upload's counts and report stay | Members |
| 17 | Model artifacts | `ARTIFACT_DIR/orgs/<org_id>/models` | Forecasting | Processing on the merchant's behalf | Until organisation deletion | Operators (filesystem) |
| 18 | Organisation exports: a ZIP of everything in items 5-16 that belongs to the organisation, including members' e-mail addresses | `ARTIFACT_DIR/orgs/<org_id>/exports/<job_id>.zip` | Data portability | The organisation's request | Deleted 7 days after it was built; the download then answers 410 `export_expired` | Owners (every download is audit-logged) |
| 19 | Outgoing e-mail: recipient address, subject, body with one-time links | SMTP provider; in development a file outbox (refused in production) | Transactional e-mail | Needed to provide the requested action | Composed at send time and not stored by Stockwright; the provider's retention applies | Provider |
| 20 | Application logs (JSON on stdout) | Container logs | Operations | Operating the service (legitimate-interest style) | Docker `json-file` rotation: 10 MB × 5 files per container (`deploy/docker-compose.yml`), plus whatever store the operator ships them to | Operators |
| 21 | Reverse-proxy access log: client IP (`remote_addr`), user agent, path without query string, status | `web` container logs | Security and operations | Security (legitimate-interest style) | As item 20 | Operators |
| 22 | Backups: database dump and artifact directory | `BACKUP_DIR` and the operator's off-host copy | Recovery | Operating the service | 14 days by default (`BACKUP_KEEP_DAYS`), plus off-host retention | Operators |
| 23 | Browser storage: `localStorage` holds the theme, the last organisation id and, per organisation, the id of the latest export job; `sessionStorage` holds the CSRF token between the password and MFA steps and an invitation token until it is accepted (this tab only); the session cookie is HttpOnly, SameSite=Lax, and Secure with the `__Host-` prefix in production | The user's browser | The web app | Needed to provide the service | Tab or browser lifetime | The user |

Not collected: payment card data (entered at Stripe Checkout, never seen by Stockwright), postal addresses,
phone numbers, analytics or tracking, third-party fonts or scripts in the web app.

## 2. Data flows

1. **Browser → API** (HTTPS in production, nginx in front): sign-up and sign-in data, uploads, settings. The
   API stores what §1 lists; the session cookie is the only credential the browser holds.
2. **Integrations → API**: `POST /api/v1/ingest/orders` with an API key (`ingest:write`).
3. **API → worker** through the `jobs` table: ingest, backtests, forecasts, exports, deletion, e-mail.
4. **Worker → SMTP provider**: transactional e-mail. Link tokens are minted at send time and exist only in the
   e-mail; the database keeps their SHA-256.
5. **API/worker → Stripe** (only when configured): Checkout and Portal sessions carry the organisation id and
   price, never member e-mail addresses; the payer enters their details at Stripe. **Stripe → API**: signed
   webhook events (item 8).
6. **Owner → export**: the worker writes the ZIP; the owner downloads it over the API.
7. **Operator → backups**: `deploy/backup/backup.sh` dumps the database (as superuser, because tenant tables
   force row-level security) and archives the artifact directory.

## 3. Subprocessors and external services

| Service | When | Data it receives | Configuration |
|---|---|---|---|
| Stripe (test mode in this repository's setup; any Stripe account in a real deployment) | Only when `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` are set | Organisation id, plan price; the payer's own details entered at Checkout | `STOCKWRIGHT_STRIPE_*` |
| SMTP provider (any; chosen by the operator) | Every transactional e-mail | Recipient address, message | `STOCKWRIGHT_SMTP_*` |
| Hosting, storage and backup locations | Always | Everything in §1 | The operator's infrastructure |

No other external service is contacted at run time: model weights are read from local disk
(`HF_HUB_OFFLINE=1` in the image) and the web app loads no third-party resources.

## 4. IP addresses: purpose and retention

IP addresses are processed for security: rate limiting (hashed, 24 h); sessions, so a user can recognise
their own sessions (30 days after the session ends); the audit log, to investigate account misuse
(organisation admins see the IPs of their organisation's entries; cleared after 365 days); and the
reverse-proxy access log (rotation, §1 item 20). The application's own JSON logs contain no IP addresses
(tested, §8). Operators who need shorter periods lower `RETENTION_SESSION_DAYS` and `RETENTION_AUDIT_IP_DAYS`
(minimum 30) and the retention of their log store.

## 5. Retention policy as implemented

`services/retention.py` holds the rules; the worker's maintenance loop runs them once per
`RETENTION_INTERVAL_SECONDS` (default 3,600 s). Design:

- **Batched and short.** Each statement touches at most `RETENTION_BATCH_SIZE` rows (default 1,000) in its own
  transaction, at most `RETENTION_MAX_BATCHES` (default 20) statements per rule per run; a backlog is worked
  down over several runs. Candidate rows are chosen with `LIMIT … FOR UPDATE SKIP LOCKED`, so maintenance
  does not wait on rows a request holds and holds its own locks only for one small batch. The bound on rows
  per statement is what keeps each statement inside the 15 s statement timeout; statement durations were
  not measured at production scale (the tests use a handful of rows). Some candidate queries (jobs by finish
  time, audit entries by age) have no dedicated index and scan their table.
- **Idempotent.** Redacted rows are marked (`redacted_at`) and skipped; a second run with the same clock
  changes nothing (tested).
- **One run at a time.** A session-level advisory lock on an autocommit connection; a second worker skips.
- **Failure isolation.** A failing rule is logged (rule name and exception class, never the exception text,
  which can carry SQL parameters) and the others still run; a failing run never stops job processing.
- **Row-level security stays on.** Tenant tables are only read or changed inside a tenant transaction.

| Rule | What happens | Default | Kept on purpose |
|---|---|---|---|
| `send_email` payloads | Payload becomes `{"template", "redacted_at"}`; addresses in the error text become `[address]` | 30 days after the job finished | Queued and running jobs |
| Finished jobs | Deleted | 90 days after finishing | Jobs with an idempotency key (they deduplicate re-submissions and are an upload's or backtest's history; they go with the organisation), jobs referenced by a foreign key from any table (discovered from the ORM metadata, checked per tenant), failed `delete_org` jobs (an erasure that still needs an operator) |
| Export archives | File deleted; download answers 410 `export_expired` | 7 days after the build | Archives whose job is queued or running; orphan files and `.partial` leftovers go once the file itself is that old |
| One-time tokens | Deleted | 7 days after use or expiry | Live tokens |
| Sessions | Deleted | 30 days after absolute expiry, idle expiry or revocation | Live sessions |
| Rate-limit buckets | Deleted | 24 hours idle | — |
| Raw upload data | Quarantine rows and stored files of accepted or rejected uploads deleted | 180 days after the upload was last processed | Pending/processing uploads; the upload row, counts and report |
| Stripe events | Payload reduced to id, type, created | 90 days after processing | Unprocessed events |
| Audit IPs | `ip` cleared through `stockwright_redact_audit_ips` | 365 days | The entry itself |

The audit log stays append-only for the application role. Migration `0003_retention` adds two
`SECURITY DEFINER` functions, executable only by `stockwright_app`, that perform exactly two minimisations:
clearing IPs older than a cutoff (the function refuses cutoffs younger than 30 days, so a compromised
application cannot wipe recent evidence) and replacing the `details` of a deleted organisation's entries
(refused while the organisation exists).

Why these periods: 30 days of e-mail payloads covers delivery retries and support questions about a missing
e-mail; 90 days of job history covers a quarter of operational debugging; 7 days of export availability is
long enough to download and short enough that a full copy of an organisation's data does not linger; 180
days of raw uploads lets a merchant inspect rejected rows over two quarterly reviews; 365 days of audit IPs
matches a yearly security review. These are engineering defaults, not legal requirements.

## 6. Data-subject and customer requests

### 6.1 Organisation export (portability)

Owners request `POST /api/v1/orgs/{org_id}/export` and download the ZIP within 7 days. Contents:

- `tables/<table>.csv` for every tenant table (all 15, enumerated from the ORM metadata; CSV cells are
  escaped against formula injection), `manifest.json` with row counts;
- `organization.json`, `members.json` (user id, e-mail, display name, role), `subscription.json`,
  `usage.json`, `api_keys.json` (no hashes), `audit_log.json` (no IPs), `jobs.json` (no payloads),
  `invitations.json` (no token hashes).

Never included: password hashes, MFA secrets, recovery-code hashes, API-key hashes, session or CSRF hashes,
token hashes, raw upload files. `tests/platform/test_exports_deletion.py` checks that every tenant table and
every platform table holding organisation rows is covered (a new table fails the test until it is mapped)
and that none of those secrets, by value or by column name, appear in the archive.

### 6.2 Organisation deletion (erasure)

An owner deletes the organisation (`DELETE /api/v1/orgs/{org_id}` with `confirm_slug`, re-entering the password
and, with MFA on, a second factor). It is hidden and its
API keys revoked at once; the `delete_org` job then:

1. cancels the Stripe subscription (when configured);
2. empties the large tenant tables in batches (the tables no foreign key points at, from the metadata), so the
   final cascade stays small and inside the statement timeout; a retried job continues where it stopped;
3. deletes the organisation row; the cascade removes every remaining tenant row, memberships, API keys,
   subscription, usage, invitations and the organisation's jobs;
4. replaces the `details` of the organisation's audit entries with `{"redacted": "org_deleted"}` (they held,
   for example, the organisation's old and new names and changed product fields). Action, actor ids, target
   ids and time remain, for accountability; the deletion entries keep their job id and reason;
5. removes `ARTIFACT_DIR/orgs/<org_id>/` (uploads, models, exports) and runs registered cleanup hooks.

Tested: every tenant table and every platform table with an `org_id` is empty for the organisation (both
enumerated from the metadata), another organisation's rows and files are untouched, the directory is gone,
and no audit entry of the organisation contains an e-mail address or its names.

### 6.3 Account deletion

`DELETE /api/v1/auth/account` with the password (and a second factor when MFA is on):

- **Sole owner of an organisation that has other members:** refused with 409 `ownership_transfer_required`
  and the organisation ids, until ownership is transferred (`PATCH` a member's role to `owner`) or the other
  members leave. This keeps an organisation from losing its last owner.
- **Only member of an organisation:** that organisation is scheduled for deletion (§6.2).
- **Otherwise:** the user's memberships are removed; the organisations continue.
- Then: sessions, the user's one-time tokens and recovery codes are deleted; every `send_email` job addressed
  to the user (by id or address) is redacted, and queued ones are cancelled; the user row becomes the
  tombstone described in §1 item 1 (password replaced by the hash of a random value, MFA cleared). The
  address can be registered again.
- What remains: audit entries with the user's id as actor (pseudonymous; IPs cleared after 365 days);
  `created_by`/`decided_by` ids in organisations' data; invitations other organisations sent to the address
  (their data; deleted 7 days after expiry); rate-limit buckets (hashed, 24 h); backups (14 days plus
  off-host). The reply to the requester should list these (RUNBOOK §11).

### 6.4 Access requests from an individual

There is no self-service personal-data report beyond `/auth/me`, the session list and the organisation export.
For an access request, an operator verifies the requester (RUNBOOK §11) and runs, as the Postgres superuser
(tenant tables force row-level security), with `\set uid '<user id>'` and `\set email '<address>'` in psql:

```sql
SELECT id, email, display_name, email_verified_at, mfa_enabled_at IS NOT NULL AS mfa_enabled, created_at,
       deleted_at FROM users WHERE id = :'uid';
SELECT org_id, role, created_at FROM memberships WHERE user_id = :'uid';
SELECT id, created_at, last_seen_at, expires_at, revoked_at, host(ip) AS ip, user_agent
  FROM sessions WHERE user_id = :'uid';
SELECT id, org_id, action, target_type, target_id, host(ip) AS ip, details, created_at FROM audit_log
 WHERE actor_user_id = :'uid' OR (target_type = 'user' AND target_id = :'uid') ORDER BY id;
SELECT id, org_id, role, created_at, expires_at, used_at FROM one_time_tokens
 WHERE purpose = 'invite' AND email = :'email';
SELECT id, status, created_at, payload ->> 'template' AS template FROM jobs
 WHERE kind = 'send_email' AND (payload ->> 'user_id' = :'uid' OR lower(payload ->> 'email') = lower(:'email'));
```

These six queries were checked against a throwaway database bootstrapped like production (evidence, §10).
Data inside merchants' uploads about *their* customers is the merchant's to answer for; Stockwright holds
only the HMAC of a customer id (§7), which the operator cannot reverse without the candidate id.

## 7. `customer_ref`: pseudonymisation, not anonymisation

Order uploads may carry a `customer_id`. Before anything is stored in the database, `services/panel.py`
replaces it with `HMAC-SHA256(K, customer_id)` truncated to 32 hex characters (128 bits), where `K` is derived
from `SECRET_ENCRYPTION_KEY` with the context string `stockwright/customer-ref/v1`. Quarantine rows get the
same treatment. Limits:

- **Reversible by guessing with the key.** Customer ids are often short or sequential. Anyone holding
  `SECRET_ENCRYPTION_KEY` (operators, a stolen environment file) can hash candidate ids and match them. The
  value is pseudonymous personal data, not anonymous data.
- **Linkable across organisations.** The key is per deployment, not per organisation, so the same customer id
  uploaded by two merchants yields the same reference. Nothing in the product joins across tenants, but an
  operator could. A per-organisation key (adding the org id to the derivation) would remove this; it would
  also change every stored reference, so it needs a migration plan.
- **Linkable over time** within an organisation; that is the purpose (repeat-customer analysis).
- **Not applied to the raw file.** The stored upload (§1 item 15) keeps the raw ids until its retention
  period ends or the organisation is deleted.
- **Key loss or rotation** changes all future references; existing ones can no longer be matched to new
  uploads. There is no rotation procedure (THREAT_MODEL residual risks).

Other columns of an upload (order ids, free-text product descriptions) are stored as given; merchants
should not put personal data there, and the product does not ask for any.

## 8. Logs

The application logs JSON lines (`app/logging.py`); fields are listed in OBSERVABILITY §5. Findings:

- Access lines carry the route template, never the raw path, query string, body, cookies or headers; there is
  no client IP in application logs.
- Job failures are logged with their error text. E-mail delivery failures used to carry the recipient address
  (SMTP replies echo it). `send_email` now re-raises failures with addresses replaced by `[address]` and the
  original exception suppressed, so neither the job's `error` column nor the traceback contains it; retries
  and permanence are unchanged.
- Retention and maintenance failures are logged with the exception class only.
- Database errors: the SQLAlchemy engine is created with `hide_parameters=True` (`app/db.py`), so a failing
  statement logged by the HTTP middleware (`unhandled error`) or stored as a job's `error` does not append its
  bound parameters (addresses, IPs, token hashes); tested by
  `test_database_errors_never_echo_statement_parameters`. PostgreSQL's own message can still quote a value: a
  unique violation's `DETAIL` names the duplicate key (registration avoids this with `ON CONFLICT DO NOTHING`);
  see §9.
- The reverse proxy logs the client IP and user agent (§1 item 21); this is the one place IPs appear in logs.

`tests/platform/test_retention.py` captures every record at DEBUG, rendered by the production JSON formatter,
during registration, verification, a failed and a successful sign-in, MFA set-up, organisation and API-key
creation, an API-key request, password reset and sign-out, and asserts that none of the password, new
password, verification and reset tokens, session cookie, CSRF token, TOTP secret, recovery codes, API key,
the user's e-mail address or the client IP appears. Separate tests cover an SMTP refusal and account
deletion.

## 9. Residual risks and recommendations

- **Audit entries are kept indefinitely** (minus IPs after 365 days). They hold pseudonymous ids, actions and,
  for live organisations, details such as organisation names and changed product fields.
- **Raw upload files hold raw customer ids for up to 180 days** after processing (and in backups for their
  retention). Deleting the file right after a successful ingest would shorten this; it would remove the
  ability to re-ingest from the stored copy, which only rejected uploads use today.
- **Unprocessed Stripe events keep their payload** indefinitely; they indicate a stuck webhook an operator
  should resolve.
- **`customer_ref` limits** (§7): per-deployment key, guessable with the key.
- **Rate-limit keys** are unsalted SHA-256 prefixes of IPs and e-mail addresses; the IPv4 space can be
  enumerated, so they are pseudonymous for 24 hours, not anonymous.
- **Jobs that hold an idempotency key are never purged by age** (they go with their organisation). Their
  payloads are internal ids only.
- **Job history visible after export expiry**: an expired export answers 410 until its job row is purged
  (90 days), then 404 `job_not_found`.
- **Backups and off-host copies** keep deleted data until they age out; restoring one requires re-applying
  deletions (RUNBOOK §8 and §11).
- **The retention run is per worker process and in-process.** If no worker runs, nothing is purged; the
  `retention run` log line (per-rule counts) is the signal to monitor.
- **Raw-upload retention scans every organisation** each run (one short tenant transaction per organisation).
  This is fine for the expected scale; a much larger deployment should move it to a daily schedule or index
  `uploads(updated_at)`.
- **Admins see members' IP addresses** in their organisation's audit log (`GET /orgs/{org_id}/audit`) until
  the IP is cleared. This helps an organisation investigate misuse of its account; dropping the field from the
  API response would be the minimising alternative.
- **No self-service personal-data report** for individuals (§6.4 is an operator procedure).
- **Server error text can quote values.** Bound parameters are hidden (§8), but PostgreSQL's own message (for
  example a unique violation's `DETAIL: Key (...)=(...) already exists`) reaches the log if such an error is
  ever unhandled. Redacting addresses in the JSON log formatter would close this for logs.
- **Emails at the SMTP provider and logs in the operator's log store** follow those systems' retention,
  outside Stockwright's control.

## 10. Evidence

Commands run on 2026-12-07 against the local test Postgres (synthetic data only):

| Command | Result |
|---|---|
| `HF_HUB_OFFLINE=1 .venv/bin/python -m pytest tests/platform/test_retention.py -q -p no:cacheprovider` | `19 passed` |
| `HF_HUB_OFFLINE=1 .venv/bin/python -m pytest tests/platform/test_exports_deletion.py -q -p no:cacheprovider` | `8 passed` |
| `HF_HUB_OFFLINE=1 .venv/bin/python -m pytest tests/platform -q -p no:cacheprovider` | `291 passed` |
| `.venv/bin/python -c "from stockwright.app.models import TENANT_TABLE_NAMES; print(len(TENANT_TABLE_NAMES))"` | `15` (the tenant tables in §1 item 13 and §6.1) |
| The six §6.4 queries, run by a script through `tests/db_support.py` on a throwaway database, then dropped | `ok 6 queries` |
| Removing the redaction from the `send_email` handler and re-running the SMTP-refusal test (then restoring it) | the test fails, so it detects a leak |
| Running `test_database_errors_never_echo_statement_parameters` without `hide_parameters=True` in `app/db.py` | fails: the traceback ends with the bound address (`'email': 'sqlerror-…@example.com'`); passes with it |
| The six §6.4 queries piped to `psql -v ON_ERROR_STOP=1 -v uid=… -v email=…` in the Postgres container against a throwaway database bootstrapped with `tests/db_support.py`, then dropped | all six ran without error (empty results) |

Defaults quoted in this document are read from `src/stockwright/app/config.py`
(`grep -n "retention_\|session_\|token_\|quarantine_rows_stored" src/stockwright/app/config.py`),
`deploy/docker-compose.yml` (log rotation), `deploy/backup/backup.sh` (`BACKUP_KEEP_DAYS`) and
`migrations/versions/0003_retention.py` (30-day floor).
