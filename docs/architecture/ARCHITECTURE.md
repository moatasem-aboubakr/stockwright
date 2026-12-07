# Stockwright architecture

This document is the contract between the components. If code and this document disagree, one of them is a bug.
Consequential decisions are recorded as ADRs in [`docs/adr/`](../adr/).

## 1. System overview

Stockwright is a **modular monolith**: one Python package, one PostgreSQL database, two process types started from
the same image (the HTTP API and the job worker), and a static React single-page app.

```mermaid
flowchart LR
  subgraph Browser
    SPA[React SPA]
  end
  subgraph Server["Python package: stockwright"]
    API["API process<br/>FastAPI + uvicorn"]
    WK["Worker process<br/>job runner"]
    ML["stockwright.ml<br/>pure library"]
  end
  PG[("PostgreSQL 17<br/>RLS per tenant")]
  FS[("Artifact store<br/>content-addressed files")]
  SMTP[(SMTP)]
  STRIPE[(Stripe, optional)]
  SPA -- "JSON over HTTPS<br/>session cookie + CSRF" --> API
  EXT[Merchant scripts] -- "API key" --> API
  API --> PG
  WK --> PG
  API -. enqueue jobs .-> PG
  WK --> ML
  API --> ML
  WK --> FS
  API --> FS
  API --> SMTP
  STRIPE -- signed webhooks --> API
```

Why this shape (details in ADR-0001): every workload is either a short request or a CPU-bound batch job on a
single tenant's data. A Postgres-backed queue (`SELECT … FOR UPDATE SKIP LOCKED`) gives durable, transactional job
hand-off without Redis or a broker. The ML library has no web or database imports, so experiments and the product
run exactly the same code (training-serving consistency).

## 2. Repository layout and ownership

```
src/stockwright/
  ml/                    pure ML/DS library: numpy/pandas/scipy/lightgbm/statsforecast (+ optional torch)
    constants.py         quantile levels, horizon, seeds
    data/                cleaning rules, data contracts, weekly aggregation, demand classification
    features.py          leakage-safe feature builder for global models
    models/              forecasters: baselines, intermittent, ets, lightgbm, chronos; registry of specs
    calibration.py       conformal calibration (none/global/mondrian/tracking)
    metrics.py           probabilistic and point metrics
    backtest.py          rolling-origin harness
    stats.py             bootstrap, Wilcoxon-Holm, Clopper-Pearson, DM-HLN
    paths.py             sample paths from calibrated quantiles (Gaussian copula)
    decision.py          (R,S) policy, Monte Carlo protection-interval demand, rounding, budget allocation
    simulate.py          vectorised lost-sales inventory replay, frontier and matched-inventory comparison
    gate.py              promotion gate with alpha spending; A/A and power harness
    artifacts.py         safe serialisation (LightGBM text, JSON) with SHA-256 content addressing
  app/                   web platform
    main.py              FastAPI app factory
    config.py            pydantic-settings; refuses unsafe production configs
    db.py                engine, session, tenant-scoped transactions (SET LOCAL app.org_id)
    models/              SQLAlchemy ORM tables
    security/            passwords, sessions, csrf, api keys, totp, crypto, rate limiting
    api/                 routers (auth, orgs, members, api_keys, billing, data, backtests, models, forecasts,
                         orders, monitoring, jobs, health)
    services/            business logic; routers stay thin
    worker/              queue claim/heartbeat/retry loop and job handlers
    email.py             SMTP and dev file-outbox backends
    logging.py           JSON structured logging with request ids
  cli.py                 `stockwright` admin CLI (migrate, worker, seed-demo, create-admin)
migrations/              Alembic (owner role); includes RLS policies and grants
experiments/             offline experiment scripts and configs; outputs to experiments/runs/ (gitignored),
                         curated results to docs/experiments/results/
kaggle/                  scripts that package the library and run experiments as Kaggle kernels
web/                     React + TypeScript (Vite); OpenAPI-generated types
tests/                   unit/, integration/ (Postgres), security/, ml/, e2e/ (Playwright, under web/)
deploy/                  Dockerfile, docker-compose.yml, .env.example, Postgres init SQL
docs/                    product, architecture, adr, security, experiments, operations
```

Dependency rule: `ml` imports nothing from `app`. `app.api` → `app.services` → (`app.models`, `ml`). Routers never
issue SQL directly.

## 3. ML library contracts

### 3.1 Constants (`ml/constants.py`)

```python
LEVELS: tuple[float, ...] = (0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.975, 0.99)
SQL_LEVELS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)   # primary metric levels
INTERVALS = {80: (0.1, 0.9), 90: (0.05, 0.95), 95: (0.025, 0.975), 98: (0.01, 0.99)}
HORIZON = 8
SEED = 20261207
```

### 3.2 Frames

All frames are pandas DataFrames with these exact columns. `week` values are Monday-start `datetime64[ns]`
normalised to midnight.

| Frame | Columns | Invariants |
|---|---|---|
| `OrderLines` | `order_id: str`, `sku: str`, `ordered_at: datetime64`, `quantity: float`, `unit_price: float`, `customer_id: str \| NA` | output of ingest after contracts |
| `Demand` | `sku: str`, `week: datetime64`, `y: float`, `price: float` (mean unit price that week, NaN if no sale), `closed: bool` (known closure week) | one row per (sku, week) from the SKU's first sale to the panel end; zero-filled; `y >= 0` |
| `Forecast` | `sku`, `origin` (last observed week), `h` (1..H), `week` (= origin + h weeks), `model: str`, and one float column per level named by `level_col(q)` → `"q0.01"`, …, `"q0.99"` | quantile columns non-decreasing across levels, `>= 0` |
| `Scored` | `Forecast` columns + `y` (actual) + `cls` (Syntetos-Boylan class at origin) + `scale` (per-SKU metric scale at origin) | |

Helpers in `ml/constants.py`: `level_col(q) -> str`, `quantile_matrix(frame, levels=LEVELS) -> np.ndarray`
(shape `(n, len(levels))`).

### 3.3 Data (`ml/data/`)

- `cleaning.py`: `clean_online_retail(raw: DataFrame) -> tuple[OrderLines, CleaningReport]` implements the
  pre-registered rules in order and counts rows removed by each rule (`CleaningReport` is a frozen dataclass with
  a `rows: list[tuple[str, int]]` and `to_dict()`).
- `contracts.py`: the product's ingest contract. `validate_order_lines(df_raw: DataFrame, *, limits) ->
  ValidationResult` with `accepted: OrderLines`, `quarantined: DataFrame` (original row number + `reason_code`),
  `errors: list[ContractError]` (file-level problems such as missing columns, which reject the whole file).
  Reason codes are a closed enum: `missing_value`, `bad_date`, `bad_number`, `non_positive_price`,
  `non_product_code`, `duplicate_line`, `future_date`, `quantity_outlier` (warning only, row kept), `cancellation`
  (handled, not an error), `unit_scale_jump`, `date_shift_suspected`. Similar validators for products and
  inventory snapshots.
- `weekly.py`: `to_weekly(lines: OrderLines, *, panel_end: Timestamp | None, closures: set[Timestamp]) -> Demand`.
- `classify.py`: `sb_class(y: np.ndarray) -> Literal["smooth","erratic","intermittent","lumpy"]` and
  `classify(demand, cutoff) -> Series[sku -> class]` (uses only weeks ≤ cutoff). `sku_filter(demand, cutoff,
  min_history_weeks=52, min_nonzero_weeks=12) -> list[str]`.

### 3.4 Forecasters (`ml/models/`)

```python
class Forecaster(ABC):
    name: ClassVar[str]
    native_quantiles: ClassVar[bool]          # False → point model; calibration supplies the distribution
    def fit(self, demand: Demand, cutoff: Timestamp) -> Self: ...   # may only read rows with week <= cutoff
    def predict(self, demand: Demand, origin: Timestamp, horizon: int, levels: Sequence[float]) -> Forecast: ...
        # may only read rows with week <= origin (enforced by the harness, which passes a truncated frame)
    def save(self, directory: Path) -> None: ...      # safe formats only: JSON, LightGBM text; never pickle
    @classmethod
    def load(cls, directory: Path) -> Self: ...
```

Point models return every quantile column equal to the point forecast. Registry: `ml/models/__init__.py` exposes
`MODEL_REGISTRY: dict[str, type[Forecaster]]` and `build(name, **params)`. Ids match the pre-registration:
`naive`, `seasonal_naive`, `moving_average`, `croston_sba`, `tsb`, `ets`, `lightgbm`, `chronos2`,
`chronos_bolt_small`. Chronos classes import torch lazily and raise `ModelUnavailable` when the `tsfm` extra or the
weights are missing; callers treat that as "family unavailable", never as a silent fallback.

### 3.5 Calibration (`ml/calibration.py`)

```python
class Calibrator:
    variant: Literal["none", "global", "mondrian", "tracking"]
    def fit(self, scored: Scored) -> Self                         # residuals from past origins only
    def apply(self, forecast: Forecast, classes: Mapping[str, str]) -> Forecast
    def to_dict(self) -> dict; @classmethod from_dict(d) -> Calibrator
```

Per level τ and bin b, the offset `c_{τ,b}` is the finite-sample conformal quantile of `y − q̂_τ` (rank
`ceil((n+1)τ)` for τ ≥ 0.5, `floor((n+1)τ)` for τ < 0.5, clamped to [1, n]); the calibrated quantile is
`max(0, q̂_τ + c_{τ,b})`, followed by sorting across levels. Bins with fewer than `min_bin_size` (default 50)
residuals fall back to the horizon-only bin, then to global. For point models this produces the empirical
residual distribution around the point forecast.

### 3.6 Backtest (`ml/backtest.py`)

`run_backtest(demand, config: BacktestConfig) -> BacktestResult`. `BacktestConfig` holds model specs, origins,
horizon, levels, `refit_every`, calibration variants, `calibration_window` (origins) and the seed.
`BacktestResult` holds `raw: Forecast` and `calibrated: dict[variant, Forecast]` (both joined with actuals as
`Scored`), plus timing per model. The harness truncates `demand` to `week <= origin` before every `predict` and
to `week <= refit origin` before every `fit`; leakage tests rely on this.

### 3.7 Metrics and statistics (`ml/metrics.py`, `ml/stats.py`)

Vectorised functions over arrays: `pinball(y, Q, levels)`, `scaled_quantile_loss`, `wql`, `crps_from_quantiles`
(trapezoid over levels), `coverage(y, lo, hi)`, `interval_score(y, lo, hi, alpha)`, `mase`, `wape`, `pit_values`.
`metric_scale(demand, cutoff)` returns the per-SKU mean absolute one-step naive error before the cutoff.
`stats.paired_bootstrap(diff_by_unit, n=10_000, seed)`, `stats.wilcoxon_holm(table)`, `stats.clopper_pearson(k, n)`,
`stats.dm_hln(d, h)`.

### 3.8 Decisions and simulation (`ml/paths.py`, `ml/decision.py`, `ml/simulate.py`)

- `sample_paths(Q: (n, H, L) calibrated quantiles, levels, rho: (n,), n_paths, rng) -> (n, n_paths, H)` via a
  Gaussian AR(1) copula across horizons and inverse-CDF interpolation of the quantile function (linear between
  levels, exponential tails beyond the outer levels, floored at 0).
- `LeadTime` (discretised gamma on 1..6 weeks; `pmf`, `sample`).
- `order_up_to(paths, lead_time, review_period, service_level, rng) -> S: (n,)`: Monte Carlo quantile of demand over
  the protection interval (review period + sampled lead time).
- `propose_orders(S, inventory_position, moq, case_pack, unit_cost, budget) -> OrderPlan` with greedy budget
  allocation by marginal expected fill.
- `simulate.replay(policy, demand_actual, lead_time, rng, ...)` (lost sales) → fill rate, average on-hand, stockout
  weeks, simulated holding and lost-margin cost per SKU; `frontier(...)` and `compare_at_matched_inventory(...)`.

### 3.9 Promotion gate (`ml/gate.py`)

`gate_test(loss_champion: (T, n), loss_challenger: (T, n), *, look: int, alpha=0.05, block=3, n_boot=5000, seed)
-> GateResult(statistic, p_value, alpha_k, ci, decision: "promote" | "keep" | "insufficient_data")`. One-sided
moving-block bootstrap on the per-origin SKU-mean SQL difference; `alpha_k = alpha * 2**-look`. `aa_replay` and
`power_curve` run the harness on precomputed loss matrices.

### 3.10 Artifacts (`ml/artifacts.py`)

`ArtifactStore(root)`: `put_dir(path) -> digest` stores a model directory as `root/sha256/<digest>/…` with a
manifest (file names, sizes, per-file SHA-256); `get_dir(digest) -> Path` verifies the manifest before returning.
Only `.json`, `.txt` (LightGBM model text) and `.parquet` files are accepted; anything else is refused.

## 4. Data model

PostgreSQL 17. All primary keys are UUIDv4 unless noted; all timestamps are `timestamptz` (UTC). Tenant-owned
tables carry `org_id uuid not null references organizations(id) on delete cascade` and are protected by RLS.

### 4.1 Platform (global) tables

| Table | Key columns and constraints |
|---|---|
| `users` | `email citext unique`, `password_hash`, `display_name`, `email_verified_at`, `mfa_secret_enc bytea`, `mfa_enabled_at`, `failed_logins int`, `locked_until`, `is_platform_admin bool default false`, `created_at`, `deleted_at` |
| `sessions` | `user_id fk`, `token_hash bytea unique` (SHA-256 of a 32-byte random token), `csrf_hash`, `mfa_satisfied bool`, `created_at`, `last_seen_at`, `expires_at`, `idle_expires_at`, `ip inet`, `user_agent`, `revoked_at` |
| `one_time_tokens` | `user_id fk`, `purpose` (`verify_email` \| `reset_password` \| `invite`), `token_hash unique`, `expires_at`, `used_at`, `org_id null`, `role null`, `email null` |
| `mfa_recovery_codes` | `user_id fk`, `code_hash`, `used_at` |
| `organizations` | `name`, `slug unique`, `plan` (`free` \| `team` \| `business`), `created_at`, `deleted_at` |
| `memberships` | PK (`org_id`, `user_id`), `role` (`owner` \| `admin` \| `analyst` \| `viewer`), `created_at`; a partial unique index guarantees ≥1 owner is enforced in the service layer inside the same transaction |
| `api_keys` | `org_id fk`, `name`, `prefix` (unique, 8 chars, shown in UI), `key_hash` (SHA-256 of the 32-byte secret), `scopes text[]`, `created_by`, `last_used_at`, `revoked_at` |
| `subscriptions` | PK `org_id`, `plan`, `status` (`active` \| `trialing` \| `past_due` \| `canceled`), `provider_customer_id`, `provider_subscription_id`, `current_period_end`, `cancel_at_period_end`, `updated_at` |
| `billing_events` | PK `provider_event_id`, `type`, `payload jsonb`, `received_at`, `processed_at`, `error` — idempotency for webhooks |
| `usage` | PK (`org_id`, `period` date, `metric`), `value bigint` — metered: `backtest_runs`, `forecast_runs`, `rows_ingested` |
| `jobs` | `org_id fk`, `kind`, `status` (`queued` \| `running` \| `succeeded` \| `failed` \| `cancelled`), `payload jsonb`, `result jsonb`, `error text`, `attempts`, `max_attempts`, `run_after`, `locked_by`, `heartbeat_at`, `idempotency_key`, `created_by`, timestamps; unique (`org_id`, `idempotency_key`); partial index on (`run_after`) where status = 'queued' |
| `rate_limits` | PK `key text`, `tokens double precision`, `updated_at` — token buckets for login, signup, reset, upload |
| `audit_log` | `bigserial id`, `org_id null`, `actor_user_id null`, `actor_api_key_id null`, `action`, `target_type`, `target_id`, `ip`, `details jsonb`, `created_at`; append-only (UPDATE/DELETE revoked from the app role) |

### 4.2 Tenant tables (RLS)

| Table | Purpose / key columns |
|---|---|
| `uploads` | `kind` (`orders` \| `products` \| `inventory`), `filename`, `sha256`, `size_bytes`, `rows_total`, `rows_accepted`, `rows_quarantined`, `status` (`pending` \| `processing` \| `accepted` \| `rejected`), `report jsonb`, `created_by`; unique (`org_id`, `sha256`, `kind`) → re-upload is idempotent |
| `quarantine_rows` | `upload_id fk`, `row_number`, `reason_code`, `raw jsonb` (capped at 1,000 rows per upload) |
| `order_lines` | `upload_id fk`, `order_id`, `sku`, `ordered_at`, `quantity`, `unit_price`, `customer_ref` (hashed) ; index (`org_id`, `sku`, `ordered_at`) |
| `products` | PK (`org_id`, `sku`), `description`, `unit_cost`, `unit_price`, `moq`, `case_pack`, `lead_time_mean_weeks`, `lead_time_cv`, `active` |
| `demand_weekly` | PK (`org_id`, `sku`, `week`), `quantity`, `mean_price`, `closed` — rebuilt from `order_lines` |
| `inventory_snapshots` | PK (`org_id`, `sku`, `as_of`), `on_hand`, `on_order` |
| `supply_settings` | PK `org_id`, `review_period_weeks`, `service_level`, `holding_cost_rate`, `default_lead_time_mean_weeks`, `default_lead_time_cv`, `budget_cap`, `currency`, `rule_cover_weeks` (merchant's current N-weeks rule), `rule_lookback_weeks` |
| `model_versions` | `family`, `params jsonb`, `calibration jsonb`, `stage` (`candidate` \| `shadow` \| `champion` \| `archived` \| `rejected`), `data_hash`, `code_version`, `artifact_digest`, `metrics jsonb`, `parent_id`, `created_at`, `promoted_at`; partial unique index: one `champion` per org |
| `backtests` | `job_id`, `status`, `config jsonb`, `summary jsonb` (headline metrics with CIs), `artifact_digest`, `created_by`, `created_at` |
| `forecast_runs` | `model_version_id`, `origin`, `created_at`, `job_id` |
| `forecast_values` | PK (`run_id`, `sku`, `h`), `org_id`, `week`, `quantiles float8[]` (LEVELS order) |
| `order_proposals` | `forecast_run_id`, `status` (`draft` \| `approved` \| `rejected` \| `exported`), `created_by`, `decided_by`, `decided_at`, `totals jsonb`; approval requires `decided_by <> created_by` unless the org has a single member |
| `order_lines_proposed` | PK (`proposal_id`, `sku`), `org_id`, `quantity`, `order_week`, `order_up_to`, `inventory_position`, `expected_fill_rate`, `expected_cost`, `details jsonb` |
| `gate_decisions` | `champion_id`, `challenger_id`, `look`, `statistic`, `p_value`, `alpha_k`, `ci_low`, `ci_high`, `outcome`, `approved_by`, `created_at` |
| `monitor_points` | PK (`org_id`, `model_version_id`, `week`), `coverage80`, `coverage95`, `sql`, `n` |

RLS on every tenant table:

```sql
ALTER TABLE t ENABLE ROW LEVEL SECURITY; ALTER TABLE t FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON t
  USING (org_id = current_setting('app.org_id', true)::uuid)
  WITH CHECK (org_id = current_setting('app.org_id', true)::uuid);
```

Roles: `stockwright_owner` owns the schema and runs migrations; `stockwright_app` (NOLOGIN group granted to the
login role used by API and worker) has DML on tables but is neither owner nor `BYPASSRLS`. If `app.org_id` is not
set, `current_setting(..., true)` is NULL and every tenant query returns zero rows (fail closed). `db.tenant_tx(org_id)`
opens a transaction and runs `SELECT set_config('app.org_id', :id, true)` (transaction-local).

## 5. HTTP API

Base path `/api/v1`. JSON everywhere except uploads (multipart) and exports (CSV/ZIP). Errors use one envelope:
`{"error": {"code": "snake_case", "message": "human readable", "details": {...}?}}` with the right status code.
OpenAPI is served at `/api/v1/openapi.json` (disabled in production unless `EXPOSE_OPENAPI=true`).

| Area | Endpoints |
|---|---|
| Health | `GET /healthz` (process up), `GET /readyz` (DB reachable and migrations at head), `GET /metrics` (Prometheus, bound to an internal token) |
| Auth | `POST /auth/register`, `POST /auth/login`, `POST /auth/login/mfa`, `POST /auth/logout`, `GET /auth/me`, `POST /auth/verify-email`, `POST /auth/verify-email/resend`, `POST /auth/password/forgot`, `POST /auth/password/reset`, `POST /auth/password/change`, `GET /auth/sessions`, `DELETE /auth/sessions/{id}`, `POST /auth/mfa/setup`, `POST /auth/mfa/enable`, `POST /auth/mfa/disable`, `POST /auth/mfa/recovery-codes`, `DELETE /auth/account` |
| Orgs | `GET /orgs`, `POST /orgs`, `GET /orgs/{org}`, `PATCH /orgs/{org}`, `DELETE /orgs/{org}`, `GET /orgs/{org}/members`, `PATCH /orgs/{org}/members/{user}`, `DELETE /orgs/{org}/members/{user}`, `POST /orgs/{org}/invitations`, `GET /orgs/{org}/invitations`, `DELETE /orgs/{org}/invitations/{id}`, `POST /invitations/accept`, `GET /orgs/{org}/audit`, `POST /orgs/{org}/export` (job), `GET /orgs/{org}/exports/{job}` |
| API keys | `GET/POST /orgs/{org}/api-keys`, `DELETE /orgs/{org}/api-keys/{id}` |
| Billing | `GET /orgs/{org}/billing` (plan, entitlements, usage), `POST /orgs/{org}/billing/checkout`, `POST /orgs/{org}/billing/portal`, `POST /billing/webhook` (Stripe signature, no session) |
| Data | `POST /orgs/{org}/uploads` (multipart; kind), `GET /orgs/{org}/uploads`, `GET /orgs/{org}/uploads/{id}`, `GET /orgs/{org}/uploads/{id}/quarantine`, `GET /orgs/{org}/catalog` (SKUs with class, history stats, paging/search), `GET /orgs/{org}/catalog/{sku}` (weekly history), `PATCH /orgs/{org}/products/{sku}`, `GET/PUT /orgs/{org}/settings/supply` |
| Ingest (API key) | `POST /ingest/orders` (CSV body, `ingest:write` scope) |
| Backtests | `POST /orgs/{org}/backtests` (job), `GET /orgs/{org}/backtests`, `GET /orgs/{org}/backtests/{id}`, `GET /orgs/{org}/backtests/{id}/skus/{sku}` |
| Models | `GET /orgs/{org}/models`, `POST /orgs/{org}/models/{id}/promote`, `POST /orgs/{org}/models/{id}/rollback`, `GET /orgs/{org}/gate-decisions` |
| Forecasts | `POST /orgs/{org}/forecasts` (job, champion), `GET /orgs/{org}/forecasts/latest`, `GET /orgs/{org}/forecasts/{run}/skus/{sku}` |
| Orders | `POST /orgs/{org}/order-proposals`, `GET /orgs/{org}/order-proposals`, `GET /orgs/{org}/order-proposals/{id}`, `POST …/{id}/approve`, `POST …/{id}/reject`, `GET …/{id}/export.csv` |
| Monitoring | `GET /orgs/{org}/monitoring` (coverage/loss series, breaches), `POST /orgs/{org}/cycles` (run weekly cycle job) |
| Jobs | `GET /orgs/{org}/jobs/{id}` |

### 5.1 Authorisation matrix

| Action | owner | admin | analyst | viewer |
|---|---|---|---|---|
| read data, forecasts, reports, models | ✓ | ✓ | ✓ | ✓ |
| upload data, run backtests/forecasts, create proposals | ✓ | ✓ | ✓ | |
| approve/reject proposals, promote/rollback models, edit supply settings | ✓ | ✓ | | |
| manage members, invitations, API keys, view audit log | ✓ | ✓ | | |
| billing, org deletion, ownership transfer | ✓ | | | |

Enforced in one dependency (`require_role(org, minimum)`) and again by RLS for row visibility. Entitlements
(plan limits: SKUs, members, backtests per month, API keys) are checked in services before work is enqueued.

## 6. Jobs

`jobs` rows are claimed with `UPDATE jobs SET status='running', locked_by=…, heartbeat_at=now() WHERE id = (SELECT id
FROM jobs WHERE status='queued' AND run_after <= now() ORDER BY run_after FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *`.
A worker heartbeats every 15 s; a reaper re-queues `running` jobs whose heartbeat is older than 2 minutes
(attempts + 1, exponential backoff `30 s · 2^attempts`, capped by `max_attempts`, then `failed`). Each kind has a
wall-clock limit enforced by running the handler in a child process. At most one heavy job (backtest, forecast,
cycle) runs per org at a time. Handlers are idempotent: they write results in one tenant transaction keyed by the
job id. SIGTERM stops claiming, finishes or releases the current job, then exits.

Kinds: `ingest_upload`, `rebuild_demand`, `backtest`, `forecast`, `weekly_cycle`, `export_org`, `delete_org`,
`send_email`.

## 7. Security model (summary; full threat model in `docs/security/THREAT_MODEL.md`)

- Passwords: argon2id (argon2-cffi defaults, RFC 9106 low-memory profile), 12–128 chars, rejected if in the bundled
  common-password list or equal to the email.
- Sessions: opaque 256-bit token in `__Host-sw_session` (HttpOnly, Secure, SameSite=Lax, Path=/); only its SHA-256 is
  stored. 12-hour idle and 7-day absolute expiry. Token rotated on login, MFA completion and password change; all
  sessions revoked on password reset.
- CSRF: per-session token returned by `/auth/me`, required in `X-CSRF-Token` on every unsafe cookie-authenticated
  request, compared in constant time; `Origin` must match `APP_ORIGIN`.
- MFA: TOTP (RFC 6238, 30 s, ±1 step) with the secret encrypted by AES-256-GCM under `SECRET_ENCRYPTION_KEY`;
  10 single-use recovery codes hashed with SHA-256; replay of a used time step is rejected.
- Account enumeration: login, register, forgot-password and resend respond identically whether or not the account
  exists; timing is equalised by hashing a dummy password.
- Rate limits (Postgres token buckets): login per IP and per account, register per IP, forgot-password per email,
  uploads per org. Progressive account lockout after repeated failures.
- API keys: `sw_<prefix>_<secret>`; SHA-256 of the secret stored; scopes checked per endpoint; usable only on the
  ingest and read endpoints listed as API-key capable.
- Uploads: max size (default 25 MB), max rows (default 1,000,000), max columns 64, UTF-8 only, `.csv` or gzip with
  a decompressed-size cap; parsed with pandas in a worker job, never executed or stored with user-supplied names.
- CSV exports: cells beginning with `=`, `+`, `-`, `@`, tab or CR are prefixed with `'` (formula injection).
- Headers: CSP (`default-src 'self'`), HSTS (production), `X-Content-Type-Options`, `Referrer-Policy`,
  `Permissions-Policy`, `frame-ancestors 'none'`. CORS disabled (same origin).
- Model artifacts: only JSON / LightGBM text / parquet, content-addressed and verified on load; foundation-model
  weights load from a configured local directory with `HF_HUB_OFFLINE=1` and `use_safetensors`.

## 8. Configuration

`app/config.py` (pydantic-settings, env prefix `STOCKWRIGHT_`). `ENVIRONMENT` ∈ {`development`, `test`,
`production`}. In `production` the app refuses to start if: `SECRET_ENCRYPTION_KEY` is missing or weak, the email
backend is the file outbox, `COOKIE_SECURE` is false, `APP_ORIGIN` is not https, the database URL uses the owner role,
or debug features are enabled. `.env.example` documents every variable.

## 9. Frontend

React 19 + TypeScript (strict) + Vite, React Router, TanStack Query, `openapi-typescript` types with `openapi-fetch`.
Charts are small SVG components built on `d3-scale`/`d3-shape` (fan charts, coverage over time, frontier).
A single CSS design-token file (type scale, spacing, colours, radii) and component CSS; no UI kit. Screens:
sign-in/up, verify, reset, MFA; onboarding; Data (uploads, quarantine, catalogue); Evidence (backtest report);
Forecasts (SKU drill-down); Orders (proposal, approve, export); Models (registry, gate decisions, monitoring,
rollback); Settings (organisation, members, API keys, billing, security, data export and deletion, audit log).

## 10. Deployment

One image (`deploy/Dockerfile`, multi-stage, non-root user, read-only root filesystem except `/var/stockwright`)
runs `stockwright api` or `stockwright worker`. `deploy/docker-compose.yml` runs Postgres, a one-shot migration
container (owner role), API, worker and a static file server for the SPA behind the API origin. Health checks use
`/readyz`. Backups: `pg_dump` custom format nightly plus the artifact directory; restore is documented and tested in
`docs/operations/RUNBOOK.md`.

## 11. Failure handling

| Failure | Behaviour |
|---|---|
| DB unavailable | `/readyz` 503; requests fail fast with 503 `database_unavailable`; pool pre-ping and bounded timeouts |
| Worker crash mid-job | heartbeat expiry → reaper re-queues with backoff; handlers are idempotent |
| Job exceeds time limit | child process killed, job `failed` with `timeout`, user sees the error |
| Foundation model missing | family reported `unavailable` in backtests; champion selection ignores it |
| Corrupt artifact | digest mismatch → `ArtifactCorrupt`; forecast job fails; champion stays in place; alert in monitoring |
| Coverage breach after go-live | automatic rollback to the previous champion, audit entry, and monitoring flag |
| Duplicate webhook / upload / job submit | idempotency keys (`billing_events`, upload sha256, job idempotency key) |
| Stripe not configured | billing endpoints return 503 `billing_unavailable`; plan limits still enforced |
