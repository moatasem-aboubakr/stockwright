# Observability

What Stockwright exposes for monitoring, the alerts worth having, and the structure of its logs. Operational
procedures for each alert are in [RUNBOOK.md](RUNBOOK.md). Architecture references: §5 (health endpoints), §6
(jobs), §10 (deployment), §11 (failure handling).

## 1. Signals at a glance

| Signal | Source | Where |
|---|---|---|
| Liveness | `GET /api/v1/healthz` (process up, no dependencies) | api container, port 8000 |
| Readiness | `GET /api/v1/readyz`: 200 when the database answers and its Alembic revision equals the code's `MIGRATION_HEAD`; otherwise 503 `database_unavailable` or `migrations_pending` | api container; also the Docker health check of the `api` service |
| HTTP metrics | `GET /api/v1/metrics` (Prometheus text format) | api container only, bearer token required |
| Worker health | `deploy/healthcheck.py worker`: a database round trip within 5 s (the queue lives in Postgres) | Docker health check of the `worker` service |
| Queue, jobs, models, coverage | SQL on the `jobs`, `model_versions`, `gate_decisions` and `monitor_points` tables (section 4) | Postgres |
| Logs | one JSON object per line on stderr (api, worker, seed-demo) and stdout (web); `migrate` writes plain text (`database upgraded to head`, or a traceback on failure) | `docker compose logs` |
| Container health | `docker compose ps` (health column), `docker inspect` | Docker |
| Backups | `deploy/backups/<UTC timestamp>/MANIFEST` and directory age | backup host directory |

## 2. Metrics

### 2.1 Endpoint and access

`GET /api/v1/metrics` is served by every api process and requires `Authorization: Bearer <STOCKWRIGHT_METRICS_TOKEN>`.
With no token configured, or a wrong one, it answers 404, so the endpoint cannot be discovered. The web container
answers 404 for `/api/v1/metrics` before proxying, so metrics are never reachable from the browser-facing port;
scrape `api:8000` from inside the Docker network.

Example Prometheus job (Prometheus attached to the compose project's `edge` network, for example through a
`docker-compose.override.yml`; the token is the value of `STOCKWRIGHT_METRICS_TOKEN` in `deploy/.env`, written to a
file readable by Prometheus only):

```yaml
scrape_configs:
  - job_name: stockwright-api
    metrics_path: /api/v1/metrics
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/stockwright_metrics_token
    # One target per api container. With `--scale api=N`, use docker_sd_configs filtered on the
    # com.docker.compose.service=api label instead of a static target.
    static_configs:
      - targets: ["api:8000"]
```

### 2.2 Series

The registry is per api process (`stockwright.app.metrics.HttpMetrics`):

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `stockwright_http_requests_total` | counter | `method`, `route`, `status` | requests completed, by route template (for example `/api/v1/orgs/{org_id}/backtests`), so label cardinality is bounded; unmatched paths use `route="unmatched"` |
| `stockwright_http_requests_created` | gauge | same | creation time of each counter series (Prometheus client convention) |
| `stockwright_http_request_duration_seconds` | histogram | `method`, `route` | latency; buckets 5 ms to 10 s |

Process metrics (CPU, memory, file descriptors) are not exported, because the registry is application-scoped.
Take container CPU and memory from the Docker host (cAdvisor or `docker stats`).

Caveat: with `API_WORKERS` above 1, each uvicorn process has its own registry and a scrape reaches only one of them.
The compose file therefore defaults to one process per container; scale with more api containers instead.

The worker exposes no metrics endpoint. Queue and job health come from the database (section 4), which is also the
source of truth.

## 3. Alerts

Starting thresholds for a small deployment; tune them once you have a baseline. "SLO" means the internal target
the alert protects, not a contractual commitment.

| Alert | Condition | For | Severity | Playbook |
|---|---|---|---|---|
| API not ready | `api` container health is `unhealthy`, or an external probe of `https://<host>/api/v1/readyz` fails | 2 min | page | RUNBOOK 9.1 / 9.13 |
| API error rate (SLO: 99.5% of requests not 5xx) | `sum(rate(stockwright_http_requests_total{status=~"5.."}[5m])) / sum(rate(stockwright_http_requests_total[5m])) > 0.02` | 10 min | page | RUNBOOK 9.1 |
| Database unavailable responses | `sum(rate(stockwright_http_requests_total{status="503",route!="/api/v1/readyz",route!~".*/(billing\|uploads\|ingest).*"}[5m])) > 0` | 5 min | page | RUNBOOK 9.1 |
| Upload storage errors | `sum(rate(stockwright_http_requests_total{status="503",route=~".*/(uploads\|ingest).*"}[5m])) > 0` | 5 min | page | RUNBOOK 9.14, then 9.1 |
| API latency (SLO: p95 below 1 s outside uploads and ingest) | `histogram_quantile(0.95, sum by (le) (rate(stockwright_http_request_duration_seconds_bucket{route!~".*/(uploads\|ingest).*"}[5m]))) > 1` | 15 min | ticket | RUNBOOK 9.1, 7 |
| Sign-in abuse | `sum(rate(stockwright_http_requests_total{route=~"/api/v1/auth/.*",status="429"}[5m])) > 1` | 10 min | ticket | RUNBOOK 9.15 |
| Worker unhealthy | `worker` container health is `unhealthy` or the container restarts more than 3 times in 15 min | 5 min | page | RUNBOOK 9.2 |
| Queue backlog | oldest queued, runnable job older than 15 min (query 4.1) | 15 min | ticket | RUNBOOK 7, 9.2 |
| Jobs failing | any `failed` job in the last hour (query 4.2); more than 3, or any `delete_org`, pages | immediate | ticket / page | RUNBOOK 9.4, 9.11 |
| Job timeouts | failed jobs whose error starts with `timeout:` (query 4.2) | immediate | ticket | RUNBOOK 9.5 |
| Stale heartbeats | running jobs with `heartbeat_at` older than 5 min (query 4.3); the reaper should have re-queued them within 2 | 5 min | page | RUNBOOK 9.2 |
| Coverage breach / automatic rollback | a rollback audit entry, or a champion whose recent 80% coverage is below the breach threshold (query 4.4) | immediate | ticket | RUNBOOK 9.9 |
| Corrupt artifact | WARNING log line `champion artifact failed verification` (logger `stockwright.app.services.forecasting`), or a new `model.artifact_corrupt` audit entry (query 4.5) | immediate | page | RUNBOOK 9.8 |
| Backup stale | newest finished backup older than 26 h | 1 h | page | RUNBOOK 6 |
| Disk | Docker volume filesystem above 80% | 30 min | ticket | RUNBOOK 9.14 |
| Certificate | TLS certificate of the public origin expires within 14 days | daily | ticket | TLS terminator |

The HTTP metrics carry no error code, so 503s are told apart by route: `readyz` answers 503 for an unreachable
database and for `migrations_pending` (both covered by "API not ready"); billing routes answer 503
`billing_unavailable` when Stripe is not configured, which is configuration, not an incident; upload and ingest
routes also answer 503 `storage_unavailable` when the artifact volume is full or unwritable. A corrupt artifact
fails the forecast job, but the weekly cycle reports it in its result and still succeeds, so the alert uses the
warning and the audit entry that both paths write, not job failures.

Backup freshness check, for cron or a node-exporter textfile collector:

```sh
newest="$(find deploy/backups -mindepth 1 -maxdepth 1 -type d -name '[0-9]*T[0-9]*Z' -mmin -1560 | head -n 1)"
[ -n "$newest" ] || echo "no Stockwright backup in the last 26 hours"
```

## 4. Queries for job, model and coverage health

Run these as the superuser (`docker compose -f deploy/docker-compose.yml exec postgres psql -U postgres -d stockwright`)
or from a read-only monitoring role. A monitoring role needs `BYPASSRLS` for the tenant tables in 4.4, because they
have forced row-level security. Postgres exporters such as `postgres_exporter` can run them as custom queries.

### 4.1 Queue depth and age

```sql
SELECT kind,
       count(*) FILTER (WHERE status = 'queued' AND run_after <= now())            AS runnable,
       count(*) FILTER (WHERE status = 'queued' AND run_after > now())             AS backing_off,
       count(*) FILTER (WHERE status = 'running')                                  AS running,
       coalesce(extract(epoch FROM now() - min(run_after)
                FILTER (WHERE status = 'queued' AND run_after <= now())), 0)::int  AS oldest_runnable_seconds
FROM jobs GROUP BY kind ORDER BY kind;
```

### 4.2 Recent failures and timeouts

```sql
SELECT kind, count(*) AS failed,
       count(*) FILTER (WHERE error LIKE 'timeout:%') AS timed_out,
       max(finished_at) AS last_failure
FROM jobs
WHERE status = 'failed' AND finished_at > now() - interval '1 hour'
GROUP BY kind ORDER BY failed DESC;
```

### 4.3 Running jobs and heartbeats

```sql
SELECT id, org_id, kind, attempts, locked_by, started_at,
       extract(epoch FROM now() - heartbeat_at)::int AS heartbeat_age_seconds
FROM jobs WHERE status = 'running' ORDER BY heartbeat_at;
```

### 4.4 Champions and recent coverage

```sql
SELECT mv.org_id, mv.id AS champion_id, mv.family, mv.promoted_at,
       round(avg(mp.coverage80)::numeric, 3) AS coverage80_recent,
       round(avg(mp.coverage95)::numeric, 3) AS coverage95_recent,
       sum(mp.n) AS observations
FROM model_versions mv
LEFT JOIN monitor_points mp
       ON mp.org_id = mv.org_id AND mp.model_version_id = mv.id AND mp.week > current_date - 28
WHERE mv.stage = 'champion'
GROUP BY mv.org_id, mv.id, mv.family, mv.promoted_at
ORDER BY coverage80_recent NULLS LAST;
```

The application's breach rule (`STOCKWRIGHT_MONITOR_WINDOW_WEEKS`, `STOCKWRIGHT_MONITOR_BREACH_ALPHA`,
`STOCKWRIGHT_MONITOR_MIN_OBSERVATIONS`) decides the automatic rollback. This query is an operator view, not a
second implementation of the rule. Per-organisation views are in the app (Models, Monitoring) and in
`GET /api/v1/orgs/{org_id}/monitoring`.

### 4.5 Champion artifacts that failed verification

```sql
SELECT created_at, org_id, target_id AS model_version_id, details->>'error' AS error
FROM audit_log
WHERE action = 'model.artifact_corrupt' AND created_at > now() - interval '1 day'
ORDER BY created_at DESC;
```

## 5. Logs

### 5.1 Where

Every container logs to Docker's `json-file` driver, rotated at 10 MB with 5 files kept per container
(`deploy/docker-compose.yml`, `x-logging`). Read them with:

```sh
docker compose -f deploy/docker-compose.yml logs -f --tail=200 api worker web
```

On the host they live under `/var/lib/docker/containers/<container id>/<container id>-json.log`. Ship them to a
central store (Loki, CloudWatch, Elasticsearch) by switching the logging driver or by running a collector that
tails that directory. In development, e-mails are written to the data volume (`/var/stockwright/outbox`) instead
of being sent.

### 5.2 Application log format (api, worker, seed-demo)

`STOCKWRIGHT_LOG_JSON=true` (default) writes one JSON object per line (`stockwright.app.logging.JsonFormatter`):

| Field | Always | Meaning |
|---|---|---|
| `ts` | yes | UTC timestamp, ISO 8601 with milliseconds |
| `level` | yes | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `logger` | yes | Python logger name, for example `stockwright.access`, `stockwright.app.worker.runner` |
| `message` | yes | event name, stable and lower-case (for example `request`, `job started`, `job timed out`) |
| `request_id` | in requests | correlation id; also returned to the client in the `X-Request-ID` response header |
| `exc_info` | on exceptions | formatted traceback |
| other keys | per event | the `extra=` fields of the call site, listed below |

Events worth indexing:

| Logger / message | Fields |
|---|---|
| `stockwright.access` / `request` (one per HTTP request) | `method`, `route` (template, never raw ids), `status`, `duration_ms` |
| `stockwright.access` / `unhandled error` | `exc_info`; the client received 500 `internal_error` with the same `request_id` |
| `stockwright.app.main` / `database unavailable` | `error` (exception class); the client received 503 `database_unavailable` |
| `stockwright.app.api.health` / `readiness check: database unavailable` | `error` |
| `stockwright.app.worker.runner` / `worker started`, `worker stopped`, `stop requested` | `worker_id` (`<host>:<pid>:<random>`), `kinds`, `signal` |
| `stockwright.app.worker.runner` / `job started` | `job_id`, `kind`, `attempt` |
| `stockwright.app.worker.runner` / `job succeeded`, `job attempt failed`, `job timed out`, `job released for shutdown` | `job_id`, `kind`, `seconds`, and `error`, `status` on failure |
| `stockwright.app.worker.runner` / `job ownership lost (reaped)`, `job outcome discarded: ...`, `re-queued stale jobs` | `job_id` / `job_ids` |
| `stockwright.app.worker.executors` / `job failed permanently`, `job handler raised` | `job_id`, `kind`, `error`, `exc_info` |
| `stockwright.app.services.stripe` / `stripe request failed`, `stripe returned an error` | `path`, `error` or `status` |
| `stockwright.app.services.billing` / `billing event rejected` | `event_id`, `reason` |

What is never logged: request and response bodies, query strings, cookies, `Authorization` headers, passwords,
tokens, TOTP secrets and database URLs (settings serialise secrets masked). Validation errors do not echo input
values. Job failure messages can contain domain details such as an organisation's file name. Treat logs as
confidential and keep their retention short (see RUNBOOK 11).

### 5.3 Reverse-proxy access log (web)

nginx writes one JSON object per request to stdout (`deploy/static/nginx.conf`, `log_format stockwright_json`):
`ts`, `service` (`"web"`), `request_id`, `remote_addr`, `method`, `uri` (path only, never the query string),
`status`, `bytes`, `duration_s`, `upstream_s`, `user_agent`.

### 5.4 Correlating a request end to end

nginx generates `$request_id` for every request and forwards it as `X-Request-ID`. A client-supplied value is
always replaced, so ids cannot be forged. The API adopts it as `request_id` in its log lines and returns it in the
`X-Request-ID` response header. To trace a user-reported error, ask for the `X-Request-ID` value (browser dev
tools, network tab) and search both services:

```sh
docker compose -f deploy/docker-compose.yml logs api web | grep '<request id>'
```

Jobs are correlated by `job_id`: the API response that enqueued a job returns its id, `GET
/api/v1/orgs/{org_id}/jobs/{job_id}` shows its status and error, and the worker's log lines carry the same id.
