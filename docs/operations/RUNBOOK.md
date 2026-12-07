# Stockwright operations runbook

How to deploy, configure, back up, restore, scale and troubleshoot Stockwright on a single Docker host
(ARCHITECTURE §10–11). Monitoring signals, alerts and log fields are in [OBSERVABILITY.md](OBSERVABILITY.md).
Every command runs from the repository root unless stated otherwise. `compose` stands for
`docker compose -f deploy/docker-compose.yml`, and the `make` targets wrap the same commands (`make help`).

## 1. Topology

| Service | Image | Role | State |
|---|---|---|---|
| `postgres` | `postgres:17-alpine` (pinned by digest) | the only database; RLS isolates tenants | volume `postgres-data` |
| `migrate` | `stockwright` runtime image | one-shot `stockwright migrate` as `stockwright_owner`, runs before api and worker on every `up` | none |
| `api` | `stockwright` | `stockwright api` (uvicorn, port 8000, internal only) | volume `stockwright-data` (artifacts, exports) |
| `worker` | `stockwright` | `stockwright worker`: Postgres job queue, one child process per job | volume `stockwright-data` |
| `web` | `stockwright-web` (nginx-unprivileged) | serves the SPA and proxies `/api/` to `api`. The only published port, bound to `127.0.0.1:${WEB_PORT:-8080}` | none |
| `seed-demo` (profile `demo`) | `stockwright` | loads the demo tenant | none |
| `backup`, `restore` (profile `ops`) | `postgres:17-alpine` | `deploy/backup/backup.sh` and `restore.sh` | host directory `${BACKUP_DIR:-deploy/backups}` |

Networks: `db` is internal, with no route out (postgres, migrate, api, worker, jobs). `edge` carries web, api and
worker, so the api and worker can reach SMTP and Stripe.

Hardening on every container: read-only root filesystem, a tmpfs `/tmp`, all capabilities dropped
(postgres gets back only what its entrypoint needs to hand PGDATA to the postgres user), `no-new-privileges`,
resource limits and rotated logs. Application containers run as uid/gid 10001, web as 101.

Database roles (created by `deploy/postgres/init.sql`):
- `stockwright_owner`: owns the schema and runs migrations.
- `stockwright_app`: NOLOGIN group holding the DML grants.
- `stockwright_api`: the runtime login, a member of `stockwright_app`, never `BYPASSRLS`.
- `postgres`: the superuser, used only by the image entrypoint, backups and restores.

## 2. First deployment

Requirements: Docker Engine 24+ with the Compose v2 plugin, 4 vCPU and 8 GB RAM for the default limits, and
about 20 GB of disk for images, the database and artifacts. For a public deployment you also need a DNS name, a TLS
terminator and an SMTP account.

1. **Get the code** at the release tag you are deploying: `git clone … && git checkout vX.Y.Z`.
2. **Generate configuration with fresh secrets.** This writes `deploy/.env`, `deploy/.env.postgres` and
   `deploy/.env.migrate` (mode 0600, git-ignored) from the documented examples:
   ```sh
   python3 deploy/generate_env.py --origin https://stock.example.com     # or omit --origin for a local trial
   ```
   With an https origin the script switches to production settings. Then edit `deploy/.env` to set
   `STOCKWRIGHT_SMTP_HOST`, `_PORT`, `_USERNAME`, `_PASSWORD`, `_SECURITY` and `STOCKWRIGHT_EMAIL_FROM`. Production
   refuses to start with the file outbox or any other unsafe setting (ARCHITECTURE §8). The error message names
   every problem.
3. **Put TLS in front.** The web container listens on `127.0.0.1:8080` only. Example with Caddy on the same host,
   which issues certificates automatically:
   ```
   stock.example.com {
       reverse_proxy 127.0.0.1:8080
   }
   ```
   Caddy adds one `X-Forwarded-For` hop and the web container adds another, so keep
   `STOCKWRIGHT_TRUSTED_PROXY_COUNT=2` (the generator's value for https origins). A wrong count makes rate limits
   key on the proxy address (too low) or lets clients spoof their address (too high).
4. **Build and start**, waiting until every service is healthy:
   ```sh
   make up            # = compose up -d --build --wait
   make ps
   ```
   `make ps` runs `compose ps -a`, so it also lists exited one-shot jobs: `migrate` must show `Exited (0)`, and
   api, worker and web `healthy`.
5. **Create the first account** (the password is read from stdin and never shown):
   ```sh
   compose run --rm -T api create-user --email owner@example.com --display-name "Owner" \
       --verified --password-stdin < /path/to/password-file
   ```
   Then sign in at the origin, create the organisation and invite colleagues.
6. **Schedule backups** (section 6) and **monitoring** (OBSERVABILITY.md) before real data arrives.
7. Optional, for evaluation instances only: `make seed-demo DEMO_EMAIL=you@example.com` creates a verified demo
   user and loads the demo tenant (`demo` profile). It prompts for that user's password (or reads it from stdin)
   and passes it to `stockwright seed-demo --password-stdin`. A bare `compose --profile demo run --rm seed-demo`
   exits with status 2 because it has no e-mail or password.

Local trial without TLS: run `python3 deploy/generate_env.py` without `--origin`, then `make up`, then open
http://localhost:8080. Use that exact origin: `127.0.0.1` would fail the Origin check. E-mails (verification
links) are written to `/var/stockwright/outbox` in the data volume:
`compose exec api sh -c 'ls -t /var/stockwright/outbox | head'`.

## 3. Configuration

Each container receives only the env file it needs (least privilege; `tests/ops/test_compose.py` enforces the
mapping):

| File | Contents | Received by |
|---|---|---|
| `deploy/.env` | runtime settings (runtime-role database URL, encryption key, metrics token, SMTP, Stripe, …) plus compose interpolation variables (`WEB_PORT`, `API_WORKERS`, resource limits, `BACKUP_DIR`) | api, worker, seed-demo; compose itself for `${...}` |
| `deploy/.env.postgres` | `POSTGRES_PASSWORD` (superuser), `STOCKWRIGHT_OWNER_PASSWORD`, `STOCKWRIGHT_API_PASSWORD` | postgres (entrypoint and `init.sh`), backup, restore |
| `deploy/.env.migrate` | `STOCKWRIGHT_MIGRATION_DATABASE_URL` (owner role) and nothing else | migrate |

- Every `STOCKWRIGHT_*` setting is documented in `deploy/.env.example` (the migration URL in
  `deploy/.env.migrate.example`), and `tests/ops/test_env_example.py` fails when a setting is missing.
- `migrate` gets neither the runtime secrets nor the superuser or api-role passwords: a compromised migration
  run can change the schema (it has to), but cannot read the encryption key or act as the superuser.
- **Upgrading from the two-file layout** (before `deploy/.env.migrate` existed, the migration URL sat in
  `deploy/.env.postgres` and compose refuses to start `migrate` without the new file). Move the line once:
  ```sh
  (umask 077 && grep '^STOCKWRIGHT_MIGRATION_DATABASE_URL=' deploy/.env.postgres > deploy/.env.migrate)
  (umask 077 && grep -v '^STOCKWRIGHT_MIGRATION_DATABASE_URL=' deploy/.env.postgres > deploy/.env.postgres.new)
  mv deploy/.env.postgres.new deploy/.env.postgres
  ```
- Paths inside containers are fixed by the image: `STOCKWRIGHT_ARTIFACT_DIR=/var/stockwright/artifacts`,
  `STOCKWRIGHT_EMAIL_OUTBOX_DIR=/var/stockwright/outbox`, `STOCKWRIGHT_MIGRATIONS_DIR=/app/migrations`.
- Applying a change: `compose up -d` recreates only the containers whose configuration changed.
  `compose config --quiet` validates the files first.
- Optional foundation models: build with `INSTALL_TSFM=true` in `deploy/.env` (a much larger image). Place the
  Chronos weights in the data volume (for example `/var/stockwright/models/chronos-2`) and set
  `STOCKWRIGHT_CHRONOS_MODEL_PATH`. The image sets `HF_HUB_OFFLINE=1`, so nothing is downloaded at run time.

## 4. Secrets

| Secret | Lives in | Generated by | Effect of rotation |
|---|---|---|---|
| `POSTGRES_PASSWORD` (superuser) | `.env.postgres` | `generate_env.py` | none for users; update `.env.postgres` and the role together |
| `STOCKWRIGHT_OWNER_PASSWORD` / `STOCKWRIGHT_MIGRATION_DATABASE_URL` | `.env.postgres` / `.env.migrate` (must match) | `generate_env.py` | none for users |
| `STOCKWRIGHT_API_PASSWORD` / `STOCKWRIGHT_DATABASE_URL` | `.env.postgres` / `.env` (must match) | `generate_env.py` | api and worker restart |
| `STOCKWRIGHT_SECRET_ENCRYPTION_KEY` | `.env` | `generate_env.py`, or `python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"` | **every enrolled TOTP secret becomes undecryptable** (see below) |
| `STOCKWRIGHT_METRICS_TOKEN` | `.env` | `generate_env.py`, or `python -c "import secrets; print(secrets.token_urlsafe(32))"` | update the Prometheus credentials file at the same time |
| `STOCKWRIGHT_SMTP_PASSWORD` | `.env` | your mail provider | none |
| `STOCKWRIGHT_STRIPE_SECRET_KEY`, `STOCKWRIGHT_STRIPE_WEBHOOK_SECRET` | `.env` | Stripe dashboard | roll the webhook secret in Stripe first, then update `.env` and restart api |

Storage rules: the env files stay on the host with mode 0600 and owned by the deploy user. They are never
committed (`deploy/.gitignore`) and never put in an image (`.dockerignore`). Keep an offline copy of
`SECRET_ENCRYPTION_KEY` in the team's password manager: losing it has the same effect as rotating it. Backups
contain encrypted TOTP secrets but never the key.

**Database role passwords** (no downtime for the owner and superuser; a short restart for the api role).
Enter the new password with `\password`, which hashes it on the client so it never appears in server logs.
Rotate the owner and api passwords once on any deployment first started with an `init.sh` older than the fix
of 2026-12-07: that version printed both passwords to the postgres container log (`compose logs postgres`),
and log retention or a log shipper may still hold them.

```sh
compose exec postgres psql -U postgres -d stockwright
stockwright=# \password stockwright_api        -- or stockwright_owner / postgres
```

Then write the same value into the env files (`STOCKWRIGHT_API_PASSWORD` and the password inside
`STOCKWRIGHT_DATABASE_URL`; `STOCKWRIGHT_OWNER_PASSWORD` and the migration URL in `.env.migrate`; or
`POSTGRES_PASSWORD`) and run
`compose up -d`. Passwords must be URL-safe (`secrets.token_urlsafe`), because they are embedded in URLs. The
`POSTGRES_PASSWORD`, `STOCKWRIGHT_OWNER_PASSWORD` and `STOCKWRIGHT_API_PASSWORD` variables are read by the postgres
container only when the data volume is first initialised. Changing them afterwards without `\password` does
nothing.

**`SECRET_ENCRYPTION_KEY`** encrypts TOTP secrets (AES-256-GCM, bound to the user). Sessions, API keys,
recovery codes and passwords are hashes and do not depend on it. The application has no dual-key decryption, so
a new key means:
- Users with MFA cannot pass the TOTP step: decryption fails, and they are refused as if the code were wrong
  (`invalid_mfa_code`, not a 5xx). Each attempt logs the warning `mfa secret could not be decrypted`.
  Recovery codes still work, because they are hashed. Users sign in with a recovery code, disable MFA and enrol again.
- Users without MFA are unaffected.

Rotate only on suspected compromise. Announce it first, so users have their recovery codes ready. Then set the
new value in `.env` and run `compose up -d api worker`. If the key is lost without a compromise, restore it from
the password manager instead. In development and test, an unset key means a random per-process key, and MFA does
not survive restarts. Production refuses to start without a key.

Rotating everything at once (for example after a host compromise): `python3 deploy/generate_env.py --force`
writes new files. The database still has the old role passwords, so apply the three new ones with `\password`
as above before `compose up -d`, and treat the new encryption key as described.

## 5. Migrations

- Every `compose up` runs the `migrate` service first, as `stockwright_owner`. api and worker start only after it
  exits 0 (`service_completed_successfully`). Run it alone with `make migrate`.
- `GET /api/v1/readyz` answers 503 `migrations_pending` while the database revision differs from the code's
  `MIGRATION_HEAD`, so a half-applied deployment never takes traffic.
- Migrations are forward-only in operations. Take a backup immediately before any release that contains a
  migration (section 10); restoring that backup is the rollback.
- Inspect the current revision with `compose exec postgres psql -U postgres -d stockwright -c 'TABLE alembic_version'`.
- A failed migration leaves `migrate` exited non-zero and api and worker not started. Read `compose logs migrate`,
  fix, and run `make up` again. Each Alembic revision runs in a transaction, so a failure does not leave a partial
  schema.

## 6. Backups

What a backup contains (`deploy/backup/backup.sh`, run by the `backup` service in the `ops` profile):

| File | Content |
|---|---|
| `database.dump` | `pg_dump --format=custom --compress=6` of the whole database (schema, data, grants, RLS policies) |
| `artifacts.tar.gz` | the artifact directory (`/var/stockwright/artifacts`: model artifacts and exports per organisation) |
| `MANIFEST` | format, timestamp, database, server and `pg_dump` versions, Alembic revision, archive entry count |
| `SHA256SUMS` | checksums of the three files above |

Each backup is written to `${BACKUP_DIR}/<UTC timestamp>/` (default `deploy/backups/`, git-ignored). It goes
through a `.partial-*` directory first, so a directory with a timestamp name is always complete. Backups older than
`BACKUP_KEEP_DAYS` (default 14) are deleted after a successful run. A failed run deletes its own partial directory
and leaves older backups untouched.

```sh
make backup          # = make backup-dir, then compose --profile ops run --rm backup; prints the backup directory
```

Run it nightly from the host's cron or a systemd timer, as the deploy user:

```
15 2 * * *  cd /srv/stockwright && make backup >> /var/log/stockwright-backup.log 2>&1
```

Notes:
- It connects as the superuser on purpose. Tenant tables have `FORCE ROW LEVEL SECURITY`, so the owner role would
  dump them empty, or `pg_dump` would refuse.
- The database dump is a consistent snapshot, and the artifact archive is taken right after it. Artifacts are
  content-addressed and only added (except on organisation deletion), so the archive covers everything the dump
  references, plus possibly a few newer files.
- The backup container runs as uid 10001 and must be able to write `BACKUP_DIR`. `make backup` first runs
  `make backup-dir`, which resolves `BACKUP_DIR` the way compose does (environment, then `deploy/.env`, else
  `./backups`, relative to `deploy/`). On macOS and Windows (Docker Desktop, colima) it only creates a missing
  directory. On Linux, run as root, it creates the directory with mode 0700 and gives it to uid 10001; run as
  another user, it stops before the job starts unless uid 10001 already owns the directory, and prints the fix.
  Create the directory once: `sudo install -d -o 10001 -g 10001 -m 0700 deploy/backups`. A bare
  `compose --profile ops run --rm backup` skips this check, and Docker then creates a missing directory owned by
  root, so the job fails with "permission denied".
- **Off-host copies are your responsibility.** Encrypt before copying, for example
  `tar -C deploy/backups -cf - <stamp> | age -r <recipient> > <stamp>.tar.age`, and keep at least one copy in another
  location. A backup on the same disk as the database protects against operator error, not against losing the host.
- Verify regularly: `sha256sum -c SHA256SUMS` inside a backup directory. Once a month, run the restore check
  below. The same round trip runs in CI (`tests/ops/test_backup_restore.py` and the `docker` job).

### Monthly restore check

This check restores the latest backup into a scratch database while the deployment keeps running. Do not use
section 8 for it. Section 8 renames the production database and moves the live artifact directory aside, so the
api and worker would lose every champion artifact. The restore job always uses the live artifact directory
(`/var/stockwright/artifacts` on the `stockwright-data` volume), and it refuses to extract into a non-empty
directory. The check therefore restores the database with `--no-artifacts` and only reads the artifact archive,
without extracting it.

1. **Verify the files and the artifact archive** without extracting anything. The commands run in the restore
   image as uid 10001, which can read `BACKUP_DIR` even when it is mode 0700:
   ```sh
   compose --profile ops run --rm --entrypoint ls restore /backups        # pick the newest; hidden .partial-* are incomplete
   stamp=20261207T021500Z
   compose --profile ops run --rm --entrypoint sh restore -c \
       'cd "/backups/$1" && sha256sum -c SHA256SUMS && cat MANIFEST &&
        grep -qx artifacts=artifacts.tar.gz MANIFEST && tar -tzf artifacts.tar.gz > /dev/null && echo "artifact archive readable"' \
       sh "${stamp}"
   ```
   The check fails if `artifacts=absent`, which means the backup was taken with `--no-artifacts` and cannot
   restore models. Find out why.
2. **Create an empty, bootstrapped scratch database.** `init.sh` makes `stockwright_owner` its owner and grants
   access the same way as for the production database. Role passwords are re-applied unchanged from
   `.env.postgres`:
   ```sh
   compose exec postgres psql -U postgres -d postgres -v ON_ERROR_STOP=1 \
       -c "DROP DATABASE IF EXISTS stockwright_restore_check" -c "CREATE DATABASE stockwright_restore_check"
   compose exec -e POSTGRES_DB=stockwright_restore_check postgres bash /docker-entrypoint-initdb.d/10-stockwright.sh
   ```
3. **Restore the database only.** `RESTORE_ARGS=--no-artifacts` leaves the live artifact directory untouched.
   The job still checks the checksums, the roles and the Alembic revision:
   ```sh
   make restore BACKUP="${stamp}" RESTORE_DATABASE=stockwright_restore_check RESTORE_ARGS=--no-artifacts
   ```
   The output ends with `artifacts: skipped`.
4. **Check it.** Compare row counts with production, which should be equal or a little higher. Then run the
   integrity check (section 8, step 6) against the scratch database:
   ```sh
   for db in stockwright stockwright_restore_check; do
       compose exec -T postgres psql -X -U postgres -d "$db" -c \
           "SELECT (SELECT count(*) FROM organizations) AS orgs, (SELECT count(*) FROM model_versions) AS models"
   done
   compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U postgres -d stockwright_restore_check < scripts/db_integrity.sql
   ```
5. **Drop it:** `compose exec postgres psql -U postgres -d postgres -c "DROP DATABASE stockwright_restore_check"`.

## 7. Scaling

- **Workers:** `compose up -d --scale worker=3`. Jobs are claimed with `SKIP LOCKED`, and the database enforces at
  most one heavy job (backtest, forecast, weekly cycle) per organisation, so more workers add throughput across
  organisations, not within one. Each worker runs one job at a time in a child process, under the worker
  container's CPU and memory limit (`WORKER_CPUS`, `WORKER_MEMORY`). Backtests are the memory-heavy part: raise
  the memory limit before adding replicas if heavy jobs fail with exit code 137 (out of memory).
- **API:** `compose up -d --scale api=2`. nginx re-resolves `api` every 10 s and balances across replicas. Keep
  `API_WORKERS=1` and scale containers instead, so each container's metrics are complete (OBSERVABILITY 2.2).
- **Database connections:** each api process may open `DATABASE_POOL_SIZE + DATABASE_MAX_OVERFLOW` (default 20)
  connections. Each worker opens a small pool plus one engine per running job child. Keep the total below
  Postgres `max_connections` (100) minus about 10 for maintenance. Raise it with
  `command: ["postgres", "-c", "max_connections=200"]` on the postgres service if needed.
- **Vertical:** raise `API_CPUS`, `API_MEMORY`, `WORKER_CPUS` and `WORKER_MEMORY` in `deploy/.env` and the
  postgres limits in the compose file. Postgres memory settings (`shared_buffers`) can be passed the same way as
  `max_connections`.
- Beyond one host: the containers are stateless apart from the `stockwright-data` volume. A multi-host deployment
  needs shared storage for that volume (or an object-store artifact backend, which does not exist yet) and a
  managed Postgres. Both are outside this runbook.

## 8. Restore

Use this procedure for disaster recovery or after data corruption. It never overwrites data in place: the
current database is renamed and kept until you drop it.

1. **Stop traffic and jobs** (postgres keeps running):
   ```sh
   compose stop web api worker
   ```
2. **Keep the current database and prepare an empty one.** Roles are cluster-wide and survive. `init.sh`
   re-applies the role passwords from `.env.postgres` and the database grants:
   ```sh
   stamp=$(date -u +%Y%m%dT%H%M%SZ)
   compose exec postgres psql -U postgres -d postgres -v ON_ERROR_STOP=1 \
       -c "ALTER DATABASE stockwright RENAME TO stockwright_before_restore_${stamp}" \
       -c "CREATE DATABASE stockwright"
   compose exec -e POSTGRES_DB=stockwright postgres bash /docker-entrypoint-initdb.d/10-stockwright.sh
   ```
   If the rename fails because of open connections, check that api and worker are stopped.
3. **Set the artifact directory aside** (the restore refuses to write into a non-empty directory):
   ```sh
   compose run --rm --no-deps --entrypoint sh api -c \
       "mv /var/stockwright/artifacts /var/stockwright/artifacts.before-restore-${stamp} && mkdir /var/stockwright/artifacts"
   ```
4. **Restore** a backup by its directory name. The script verifies the checksums, checks that the target is empty
   and that the roles exist, restores in a single transaction, then extracts the artifacts and compares the
   Alembic revision with the manifest:
   ```sh
   ls deploy/backups/
   make restore BACKUP=20261207T021500Z
   ```
   The job always extracts into the live artifact directory, which is why step 3 moves it aside. To restore into
   another database while the deployment keeps running, follow the
   [monthly restore check](#monthly-restore-check) instead (`RESTORE_DATABASE=<name> RESTORE_ARGS=--no-artifacts`).
5. **Start again.** `migrate` brings an older backup up to the current code's schema:
   ```sh
   make up && make ps
   curl -fsS https://stock.example.com/api/v1/readyz
   ```
6. **Verify:** sign in, open an organisation's latest forecast and order proposal, and check
   `GET /api/v1/orgs/{org_id}/models`. Compare row counts with the old database if it is still readable. Run the
   read-only integrity check (row-level security, keys, constraints, champion and job invariants; any `FAIL` makes
   psql exit 3; details in [RELIABILITY.md](RELIABILITY.md) §4):
   ```sh
   compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U postgres -d stockwright < scripts/db_integrity.sql
   ```
7. **Re-apply deletions made after the backup was taken** (section 11). The restored database does not know about
   organisations or accounts deleted after the backup's timestamp. Get the list from the old database's
   `audit_log`, if readable:
   ```sql
   SELECT created_at, action, target_type, target_id FROM audit_log
   WHERE action IN ('org.deleted', 'org.deletion_requested', 'user.account_deleted')
     AND created_at > '<backup timestamp>' ORDER BY created_at;
   ```
8. When you are satisfied, drop the old database and artifacts (`DROP DATABASE stockwright_before_restore_<stamp>`,
   and remove `artifacts.before-restore-<stamp>` from the volume).

On a new host: install Docker, check out the same release, copy `deploy/.env`, `deploy/.env.postgres` and
`deploy/.env.migrate`
(including the same `SECRET_ENCRYPTION_KEY`, or MFA breaks as in section 4) and the backup directory, then run
`compose up -d postgres` (init.sh creates the roles and an empty `stockwright` database). Then initialise the
data volume from the application image, which creates `/var/stockwright/artifacts` owned by uid 10001, with
`compose run --rm --no-deps --entrypoint true api`, and continue from step 4.

## 9. Incident playbooks

Each entry starts from the symptom an alert or a user reports. The ARCHITECTURE §11 behaviour is the designed
response; the steps are what the operator does.

### 9.1 Database unavailable
- *Symptoms:* `readyz` 503 `database_unavailable`, API 503s with code `database_unavailable`, api unhealthy,
  worker unhealthy and logging `database unavailable; worker retrying`.
- *Designed behaviour:* requests fail fast (pool pre-ping, 5 s connect and pool timeouts, 15 s statement timeout).
  Workers stay up, stop claiming and retry with a backoff capped at 30 s. No data is written half-way. Measured
  behaviour: [RELIABILITY.md](RELIABILITY.md).
- *Do:* `compose ps postgres` and `compose logs --tail=200 postgres`. Common causes are a full disk (9.14), the out-
  of-memory killer (`docker inspect -f '{{.State.OOMKilled}}' <container>`) and a too-low `max_connections`
  (`FATAL: sorry, too many clients`; see 7). `compose restart postgres` once the cause is fixed; api and worker
  recover on their own. If the data directory is damaged, restore (section 8).

### 9.2 Worker crashed mid-job, or unhealthy
- *Designed behaviour:* the job's heartbeat stops. After `JOB_STALE_SECONDS` (120 s) the reaper in any live worker
  re-queues it with backoff `30 s · 2^attempts`, up to `max_attempts`, then marks it `failed`. Handlers are
  idempotent, so a retry does not duplicate results.
- *Do:* `compose logs --tail=200 worker`. Restart loops at start-up usually mean a configuration error or a missing
  handler module (`ModuleNotFoundError` for a `STOCKWRIGHT_WORKER_HANDLER_MODULES` entry). Exit code 137 means out of
  memory (see 7). No worker running at all means nothing reaps stale jobs: start one. Check stale heartbeats with
  OBSERVABILITY query 4.3.

### 9.3 Job reaped while its worker is still alive; transient database error during a heartbeat
- *Designed behaviour:* if a worker finds that its job has been re-queued, it kills the child (`Abandoned`) and
  records nothing, so only the new attempt counts. A single failed heartbeat write is logged and retried on the
  next tick; only the reaper declares a job lost.
- *Do:* nothing for isolated events (`job ownership lost (reaped)`, `job outcome discarded`). If they repeat, the
  worker is starved (CPU limit too low, host overloaded) or the database is slow. Check `docker stats` and raise
  `WORKER_CPUS`, or `JOB_STALE_SECONDS` together with `JOB_HEARTBEAT_SECONDS`.

### 9.4 Job failed
- *Do:* find the error in `GET /api/v1/orgs/{org_id}/jobs/{job_id}` (the user sees the same text) or in OBSERVABILITY
  query 4.2, then the worker log lines with that `job_id`. Data errors (a rejected upload) are user-facing and need
  no action. For code errors (`job handler raised` with a traceback), file a bug. Once the cause is fixed, the user
  can resubmit: idempotency keys prevent duplicates.

### 9.5 Job exceeded its time limit
- *Designed behaviour:* the child process is killed and the job is `failed` with `timeout: exceeded … s wall-clock
  limit`, without retry. Limits: backtest and weekly cycle 6 h, forecast 2 h, ingest, export and delete 30 min,
  e-mail 60 s.
- *Do:* check whether the worker was CPU-starved (`docker stats`, host load) or the organisation is unusually
  large (number of SKUs, `STOCKWRIGHT_BACKTEST_SCORED_ORIGINS`). Give the worker more CPU, or reduce the backtest
  scope for that tenant's plan.

### 9.6 Foundation model missing
- *Designed behaviour:* the Chronos family is reported `unavailable` in backtests, and champion selection ignores
  it. Everything else works.
- *Do:* nothing, unless foundation models are part of your offering. If they are, the image must be built with
  `INSTALL_TSFM=true` and the weights must sit at `STOCKWRIGHT_CHRONOS_MODEL_PATH` in the data volume
  (section 3). The container never downloads weights.

### 9.7 Duplicate webhook, upload or job submission; late or out-of-order Stripe event; second checkout
- *Designed behaviour:* `billing_events` deduplicates webhooks. Uploads are deduplicated by sha256 and job submits
  by idempotency key. Stripe events older than `subscriptions.last_event_at` are ignored. A checkout while a
  subscription is live answers 409 `subscription_exists`.
- *Do:* nothing. These are normal, and the log line `billing event rejected` says why. Plan changes go through
  the Customer Portal.
- *Exception:* the log line `billing event for a deleted organization` means a Checkout opened before an
  organisation's deletion was paid afterwards; a `cancel_orphaned_subscription` job cancels that subscription.
  If that job ends `failed` (e.g. Stripe unreachable five times, or no `STOCKWRIGHT_STRIPE_SECRET_KEY`), cancel the
  subscription named in its payload in the Stripe dashboard and refund the first invoice.
- *Exception:* the log line `billing event for a second live subscription; it is canceled` means an
  organisation paid a second Checkout session (an abandoned one paid later, or two owners paying). The first
  subscription stays; a `cancel_orphaned_subscription` job cancels the second. Refund the second subscription's
  first invoice in the Stripe dashboard; if the job ends `failed`, cancel that subscription there too.

### 9.8 Corrupt artifact
- *Designed behaviour:* loading verifies the SHA-256 content address. A mismatch raises `ArtifactCorrupt` (a missing
  file `ArtifactNotFound`), the forecast job fails (a weekly cycle finishes its other steps and reports the failed
  forecast in its job result, `forecast.error`), the champion stays in place, a `model.artifact_corrupt`
  monitoring event is recorded and the worker logs the warning `champion artifact failed verification` with
  the organisation and model ids (OBSERVABILITY query 4.5 lists recent ones).
- *Do:* this is disk corruption or tampering, never a normal state. Identify the organisation and model from the
  warning or query 4.5. Check the host's disk health (`dmesg`, SMART). Restore that organisation's file from the most recent
  backup that contains it: extract `artifacts.tar.gz` to a scratch directory, verify the file's SHA-256 against its
  name, and copy it back into `/var/stockwright/artifacts/orgs/<org_id>/` in the data volume. If no good copy
  exists, an admin can retrain: run a new backtest and promote a new champion. Treat repeated corruption as a
  security incident.

### 9.9 Coverage breach after go-live
- *Designed behaviour:* the weekly cycle scores the champion's past forecasts. When coverage breaches the rule
  (`STOCKWRIGHT_MONITOR_*`), it rolls back to the previous champion automatically, writes an audit entry, flags
  monitoring, and queues one `send_email` job (template `model_rolled_back`) per owner and admin in the same
  transaction as the rollback; the job queue retries a failed delivery with backoff.
- *Do:* the tenant's admins own the decision. As operator, check that the rollback happened (the organisation's
  audit log and Models page; OBSERVABILITY query 4.4) and that the cycle's forecast and draft proposal were
  produced. If breaches hit many tenants in the same week, suspect a data problem (a late or partial upload, a
  closure week, a pipeline bug) rather than many models failing at once. Look at the uploads of that week first.

### 9.10 Stripe not configured or unreachable
- *Designed behaviour:* billing endpoints answer 503 `billing_unavailable`, and plan limits are still enforced.
- *Do:* set both `STOCKWRIGHT_STRIPE_SECRET_KEY` and `STOCKWRIGHT_STRIPE_WEBHOOK_SECRET` and the price ids, then run
  `compose up -d api worker`. For outages, check `stripe request failed` lines (network errors) and Stripe's status
  page. The api needs egress through the `edge` network.

### 9.11 Organisation deletion job failed
- *Do:* `delete_org` retries up to 5 times. If it ends `failed`, the organisation is already hidden and its API keys
  revoked, but data may remain. Read the error (OBSERVABILITY query 4.2). A known risk is the 15 s statement timeout
  on very large tenants. Fix the cause, then re-queue the same job as superuser:
  `UPDATE jobs SET status='queued', run_after=now(), attempts=0, error=NULL WHERE id='<job id>' AND status='failed';`.
  The handler is idempotent.

### 9.12 Service refuses to start: "unsafe production configuration"
- The message lists every problem: missing or weak `SECRET_ENCRYPTION_KEY`, file e-mail backend,
  `COOKIE_SECURE=false`, a non-https `APP_ORIGIN`, a database URL using the owner or superuser role, `DEBUG=true`,
  or weak argon2 parameters. Fix `deploy/.env` and run `compose up -d`. Never work around it by switching to
  `development` on a public host.

### 9.13 readyz reports `migrations_pending`
- The database revision differs from the code. After a deploy, check that `migrate` exited 0 (`compose ps -a`,
  `compose logs migrate`). After a rollback to an older image, the database is ahead of the code: see section 10.

### 9.14 Disk full
- *Symptoms:* Postgres `PANIC: could not write`, failed uploads, a failed backup.
- *Do:* `docker system df -v` and `df -h /var/lib/docker`. Free space safely by removing old images
  (`docker image prune`), lowering `BACKUP_KEEP_DAYS`, and moving backups off-host. Never delete files inside the
  Postgres volume. Export ZIPs in the data volume under `orgs/<org_id>/exports/` are deleted automatically by
  the worker's retention job (`STOCKWRIGHT_RETENTION_EXPORT_DAYS`, default 7 days after the export job finished;
  PRIVACY_REVIEW §5), so they only pile up when the worker's maintenance is not running: check the worker
  (`compose logs worker`) before deleting anything by hand.

### 9.15 Sign-in abuse (credential stuffing, MFA brute force)
- *Designed behaviour:* Postgres token buckets per IP and per account, progressive lockout, and identical responses
  for existing and unknown accounts.
- *Do:* confirm that `STOCKWRIGHT_TRUSTED_PROXY_COUNT` matches the proxy chain (section 2, step 3); otherwise every
  request appears to come from the proxy. Block abusive networks at the TLS terminator. Tighten
  `STOCKWRIGHT_RATE_LIMIT_LOGIN_IP` temporarily if needed. Review `auth.login_failed` and `auth.account_locked`
  entries in the audit log.

### 9.16 Postgres never becomes healthy after first start
- *Symptoms:* `compose ps postgres` stays `starting` or `unhealthy`; migrate, api and worker never start (they wait
  for a healthy database). `compose logs postgres` shows an error from `10-stockwright.sh` (for example
  `STOCKWRIGHT_OWNER_PASSWORD must be set`), then `Skipping initialization` after the restart.
- *Designed behaviour:* the postgres image runs `init.sh` only while the data directory is empty, so a failed
  bootstrap is not retried. The healthcheck requires the `stockwright_api` role, so a database whose bootstrap
  failed is never reported healthy and nothing connects to it.
- *Do:* on a first deployment, where the database has never held data: `compose down`, fix `deploy/.env.postgres`,
  remove the empty volume (`docker volume rm <project>_postgres-data`) and `compose up -d`. Never remove the
  volume of a deployment that holds data: restore instead (section 8).

## 10. Releases and rollback

Release (keep the previous image tag at hand):

1. Read the release notes for migrations and new settings. `tests/ops/test_env_example.py` guarantees that new
   settings appear in `deploy/.env.example`; diff it against your `deploy/.env`.
2. `make backup`, and note the directory name.
3. Deploy: `git checkout vX.Y.Z && make up`. With prebuilt images, set `STOCKWRIGHT_IMAGE` and
   `STOCKWRIGHT_WEB_IMAGE` in `deploy/.env` to the new registry tags, then run `compose pull && compose up -d --wait`.
4. Check `make ps`, `readyz`, a sign-in, and the error-rate and latency alerts for 15 minutes.

Rollback:
- **The release contained no migration:** set the previous tags (or check out the previous tag) and run
  `make up`. Nothing else is needed.
- **The release contained a migration:** the older code refuses the newer schema (`readyz` 503
  `migrations_pending`), on purpose. Choose one:
  1. *Roll forward* with a fix. Preferred when the bug is small, because no data is lost.
  2. *Restore* the backup from step 2 with the previous release (section 8). Everything written since the deploy
     is lost: uploads, approvals, audit entries. Tell the affected organisations.
- The `worker` drains gracefully on `compose up` / `stop`: SIGTERM stops claiming, and the current job finishes or
  is released within `WORKER_SHUTDOWN_GRACE_SECONDS` (30 s) before the 60 s stop grace period ends. A released job
  is retried by the new worker.

## 11. Data deletion requests

Deletion paths in the product:
- **Organisation:** an owner deletes it in Settings → Organisation (`DELETE /api/v1/orgs/{org_id}` with
  `confirm_slug`, the owner's password and, with MFA on, a code or recovery code). The organisation is hidden and its API keys revoked at once. The `delete_org` job then removes
  every tenant row (cascade) and the organisation's directory in the data volume, and cancels the Stripe
  subscription when Stripe is configured.
- **Account:** the user deletes it in Settings → Security (`DELETE /api/v1/auth/account`). Personal data is scrubbed
  and a tombstone row is kept. Organisations where the user was the only member are deleted. The request is refused
  (409 `ownership_transfer_required`) while the user is the sole owner of an organisation that has other members.
- **Data export before deletion:** owners can export everything (`POST /api/v1/orgs/{org_id}/export`).

Operator procedure for a request received out of band (e-mail, support ticket):
1. Verify that the requester controls the account (reply from the account's address, or a signed-in request). Never
   act on an unverified request.
2. Ask the user to use the in-app deletion. If they cannot sign in, restore their access through password reset
   first. There is deliberately no operator back door that deletes tenants without the owner. Record the request
   and the date in your ticketing system.
3. Data that outlives the deletion, which the reply to the requester must mention. The worker's retention job
   applies the periods below automatically (no operator action); they are the defaults and each is configurable
   (`STOCKWRIGHT_RETENTION_*`). PRIVACY_REVIEW §5 and §6.3 have the full list.
   - **Backups** keep the data until they age out (`BACKUP_KEEP_DAYS`, default 14 days, plus your off-host
     retention). If a backup from before the deletion is ever restored, re-apply the deletion (section 8, step 7).
   - **Audit log** entries are kept for the life of the deployment, for accountability. Each holds the actor's
     user or API-key id, the action and its target, the client IP address and free-text details (for example an
     organisation's old and new names after a rename). Account deletion does not change them; the user id then
     points at the tombstone row. The IP is cleared after a year (`STOCKWRIGHT_RETENTION_AUDIT_IP_DAYS`, default
     365 days; the database refuses less than 30). The details are replaced only when the organisation itself is
     deleted (PRIVACY_REVIEW §6.2).
   - **Container logs** may contain e-mail addresses in job error messages. They rotate at 50 MB per container.
     Ship them to a store with a retention of 30 days or less.
   - **`send_email` jobs:** account deletion at once redacts every job addressed to the user (by user id or
     address) and cancels queued ones. A job that was running at that moment keeps the address until the payload
     is reduced to the template name (`STOCKWRIGHT_RETENTION_EMAIL_PAYLOAD_DAYS`, default 30 days after the job
     finished), like every other finished `send_email` job. Finished jobs are deleted later (`STOCKWRIGHT_RETENTION_JOB_DAYS`,
     default 90 days), except jobs with an idempotency key, jobs another row refers to, and failed `delete_org`
     jobs.
   - **Export archives** built before the deletion include members' e-mail addresses and names. Organisation
     deletion removes them with the organisation's directory; otherwise they are deleted automatically
     (`STOCKWRIGHT_RETENTION_EXPORT_DAYS`, default 7 days after the export job finished).
   - **Invitations** other organisations sent to the address are their data and are deleted 7 days after they
     are used or expire. **Rate-limit buckets** hold only a hash of the address or IP and go after 24 hours idle.

## 12. Where things are

| What | Where |
|---|---|
| Configuration | `deploy/.env`, `deploy/.env.postgres`, `deploy/.env.migrate` (host, mode 0600) |
| Database files | Docker volume `stockwright_postgres-data` |
| Artifacts, exports, dev outbox, model weights | Docker volume `stockwright_stockwright-data`, mounted at `/var/stockwright` |
| Backups | `${BACKUP_DIR}` (default `deploy/backups/`) |
| Logs | `compose logs <service>`; host `/var/lib/docker/containers/*/*-json.log`; format in OBSERVABILITY 5 |
| Metrics | `http://api:8000/api/v1/metrics` inside the Docker network (bearer token), OBSERVABILITY 2 |
| Health | `compose ps`; `GET /api/v1/healthz`, `GET /api/v1/readyz`; `python /app/deploy/healthcheck.py api\|worker` in a container |
| Database shell | `compose exec postgres psql -U postgres -d stockwright` |
| Application shell | `compose run --rm --no-deps --entrypoint sh api` (read-only image; the data volume is writable) |
