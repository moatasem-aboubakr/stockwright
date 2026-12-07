# Stockwright architecture

This document is the contract between the components. If code and this document disagree, one of them is a bug.
Consequential decisions are recorded as ADRs in [`docs/adr/`](../adr/). The experiment protocol is frozen in
[`docs/experiments/PREREGISTRATION.md`](../experiments/PREREGISTRATION.md); where the implementation departs
from it, the departure is listed in that file's Deviations section.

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
  WK --> SMTP
  STRIPE -- signed webhooks --> API
  API -- "Checkout / Portal" --> STRIPE
```

Why this shape (details in ADR-0001): every workload is either a short request or a CPU-bound batch job on a
single tenant's data. A Postgres-backed queue (`SELECT … FOR UPDATE SKIP LOCKED`) gives durable, transactional job
hand-off without Redis or a broker. The ML library has no web or database imports, so experiments and the product
run exactly the same code (training-serving consistency). E-mail is sent by the worker (`send_email` jobs), never
inside a request.

## 2. Repository layout and ownership

```
src/stockwright/
  ml/                    pure ML/DS library: numpy/pandas/scipy/lightgbm/statsforecast (+ optional torch)
    constants.py         quantile levels, horizon, seed, demand classes, frame helpers
    data/                cleaning.py, cancellations.py, contracts.py, weekly.py, classify.py
    features.py          leakage-safe feature builder for the global model
    models/              base.py (Forecaster), baselines.py, statistical.py, gbm.py, chronos.py; registry
    calibration.py       conformal calibration (none/global/mondrian/tracking)
    metrics.py           probabilistic and point metrics, summarise()
    backtest.py          rolling-origin harness
    stats.py             bootstrap, Wilcoxon-Holm, Clopper-Pearson, DM-HLN
    paths.py             sample paths from calibrated quantiles (Gaussian AR(1) copula)
    decision.py          (R,S) policy, Monte Carlo protection-interval demand, rounding, budget allocation
    simulate.py          vectorised lost-sales inventory replay, frontier and matched-inventory comparison
    gate.py              promotion gate with alpha spending; A/A and power harness
    artifacts.py         content-addressed artifact store (JSON, LightGBM text, parquet)
  app/                   web platform
    main.py              FastAPI app factory create_app(settings=None, *, platform=None, extra_routers=())
    config.py            pydantic-settings; refuses unsafe production configs
    context.py           Platform: settings, database, password service, rate limiter
    db.py                engine, sessions, tenant-scoped transactions, MIGRATION_HEAD
    errors.py            error envelope and typed HTTP errors
    storage.py           per-organisation file layout under ARTIFACT_DIR
    models/              SQLAlchemy ORM tables (platform.py, tenant.py, enums.py)
    security/            passwords, sessions, csrf, api keys, totp, crypto, tokens, rate limiting, CSV escaping
    api/                 routers (health, auth, orgs, api_keys, billing, jobs), deps.py, middleware.py, router.py;
                         product routers (data, backtests, models, forecasts, orders, monitoring) are mounted
                         through create_app(extra_routers=...)
    services/            business logic; routers stay thin
    worker/              queue, executors, runner, handler registry, platform handlers
    email.py             SMTP and dev file-outbox backends
    logging.py           JSON structured logging with request ids
    metrics.py           Prometheus text exposition for HTTP metrics
    migrate.py           Alembic invocation used by `stockwright migrate`
  cli.py                 `stockwright` admin CLI: api, worker, migrate, create-user
migrations/              Alembic (owner role); includes RLS policies and grants
experiments/             offline experiment scripts and configs; outputs to experiments/runs/ (gitignored),
                         curated results to docs/experiments/results/
kaggle/                  scripts that package the library and run experiments as Kaggle kernels
web/                     React + TypeScript (Vite); OpenAPI-generated types
tests/                   ml/ (library), platform/ (Postgres-backed platform tests); later suites add their own
deploy/                  postgres/init.sql + init.sh (roles); Dockerfile, compose file, .env.example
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
DEMAND_CLASSES = ("smooth", "erratic", "intermittent", "lumpy")
```

Helpers: `level_col(q) -> str` (`"q0.01"`, …), `level_cols(levels)`, `quantile_matrix(frame, levels=LEVELS) ->
np.ndarray` (shape `(n, len(levels))`), `week_floor(values)` (Monday 00:00 of the ISO week).

### 3.2 Frames

All frames are pandas DataFrames with these exact columns. `week` values are Monday-start `datetime64[ns]`
normalised to midnight.

| Frame | Columns | Invariants |
|---|---|---|
| `OrderLines` | `order_id: str`, `sku: str`, `ordered_at: datetime64`, `quantity: float`, `unit_price: float`, `customer_id: str \| NA` | output of ingest after contracts |
| `Demand` | `sku: str`, `week: datetime64`, `y: float`, `price: float` (plain mean of the week's line unit prices, NaN if no sale), `closed: bool` (known closure week) | one row per (sku, week) from the SKU's first sale to the panel end, consecutive Mondays; zero-filled; `y >= 0` |
| `Forecast` | `sku`, `origin` (last observed week), `h` (1..H), `week` (= origin + h weeks), `model: str`, and one float column per level named by `level_col(q)` | quantile columns non-decreasing across levels, `>= 0` |
| `Scored` | `Forecast` columns + `y` (actual) + `cls` (Syntetos-Boylan class at origin) + `scale` (per-SKU metric scale at origin, NaN if undefined) | only rows whose target week has an actual |

Calibrated frames carry an extra `variant` column.

### 3.3 Data (`ml/data/`)

- `cleaning.py`: `clean_online_retail(raw) -> tuple[OrderLines, CleaningReport]` applies the pre-registered rules
  in order. `CleaningReport` (frozen dataclass) holds `rows: list[tuple[str, int]]` with the rule names
  `1_letter_invoice_not_cancellation`, `2_non_product_stock_code`, `3_exact_duplicate`,
  `4a_sale_removed_by_cancellation`, `4b_cancellation_line`, `5_non_positive_quantity_or_price`,
  `7_partial_edge_week`, plus `input_rows`, `output_rows`, `matched_cancellations`, `unmatched_cancellations`,
  `large_order_lines` (rule 6: kept lines ≥ 20× the SKU's median line quantity), `panel_start`, `panel_end`,
  `closed_weeks` (weeks without a raw row); `removed(rule)` and `to_dict()`. Cleaning drops the partial edge
  weeks itself; callers run `to_weekly(lines, panel_end=report.panel_end, closures=set(report.closed_weeks))`.
- `cancellations.py`: one-to-one cancellation matching (most recent matching sale within 30 days), shared by
  cleaning and the ingest contract.
- `contracts.py`: the product's ingest contract.
  - `validate_order_lines(df_raw, *, limits=Limits(), reference: IngestReference | None = None, as_of=None,
    thresholds=QualityThresholds(), non_product_codes=NON_PRODUCT_CODE) -> ValidationResult`. Template:
    `order_id, sku, ordered_at, quantity, unit_price[, customer_id]`; headers match ignoring case and surrounding
    spaces; any column outside the template rejects the file (missing columns come with a renamed-column hint).
    Dates must be ISO 8601; offsets are converted to UTC. `as_of` defaults to now (UTC). `Limits` defaults:
    `max_rows=1_000_000`, `max_columns=64`, `max_cell_length=1_000`. `IngestReference(sku_stats,
    known_order_ids)` (build with `IngestReference.from_order_lines`) carries per-SKU median quantity, median
    price and line count from earlier uploads.
  - `ValidationResult`: `accepted: OrderLines`, `quarantined` (`row_number` = 1-based data record, `reason_code`,
    original cells), `flagged` (accepted rows with a warning: `row_number`, `reason_code`), `errors` and
    `warnings` (`list[ContractIssue]`), `rows_total`; `rejected` (any error), `reason_counts()`, `to_report()`
    (JSON summary stored in `uploads.report`). `ContractError` is an alias of `ContractIssue(code: IssueCode,
    message, details)`. File-level `IssueCode`s: `empty_file`, `missing_columns`, `unexpected_columns`,
    `duplicate_columns`, `too_many_rows`, `too_many_columns`, `cell_too_long` (errors, reject the file) and
    `negative_quantity_burst` (warning).
  - Row reason codes (closed enum `ReasonCode`): `missing_value`, `bad_date`, `bad_number`,
    `non_positive_price`, `non_product_code`, `duplicate_line`, `future_date`, `quantity_outlier` (warning only,
    row kept and flagged), `cancellation` (handled, not an error), `unit_scale_jump`, `date_shift_suspected`.
    Each quarantined row gets one reason, the first check it fails, in this order: `missing_value`, `bad_date`,
    `bad_number` (including zero quantity), `non_positive_price`, `non_product_code`, `future_date`,
    `cancellation`, `duplicate_line` (within the file or an order id already ingested), `date_shift_suspected`,
    `unit_scale_jump`.
  - Cancellations: negative-quantity rows are quarantined as `cancellation`; a sale in the same file matched to a
    distinct, newly seen cancellation line (rule 4 matching) is quarantined as `cancellation` too. A cancellation
    row that duplicates an earlier row or whose order id is already known removes no sale. If at least 20 % of
    rows (and at least 10) are negative, the file gets the `negative_quantity_burst` warning and no sale is
    removed.
  - `validate_products(df_raw, *, limits, non_product_codes)`: template `sku[, description, unit_cost,
    unit_price, moq, case_pack, lead_time_mean_weeks, lead_time_cv]`; `active` is not uploaded (managed through
    `PATCH /products`). `validate_inventory(df_raw, *, limits, as_of, thresholds)`: template `sku, as_of,
    on_hand[, on_order]` (`as_of` normalised to midnight, blank `on_order` means 0; a negative `on_hand` or
    `on_order` is quarantined as `bad_number`, although the table column allows negative stock, see §4.2).
- `weekly.py`: `to_weekly(lines, *, panel_end: Timestamp | None = None, closures: Collection[Timestamp] = ()) ->
  Demand`. `panel_end` defaults to the last week with a line. Raises on non-positive quantities and on a
  `panel_end` or closure that is not a Monday.
- `classify.py`: `sb_class(y) -> Literal["smooth","erratic","intermittent","lumpy"]` (ADI cut-off 1.32, CV² cut-off
  0.49, population variance of the non-zero sizes) and `classify(demand, cutoff) -> Series[sku -> class]` using
  every week up to and including `cutoff` (closure weeks included); SKUs with no positive demand by the cutoff
  are absent. `sku_filter(demand, cutoff, min_history_weeks=52, min_nonzero_weeks=12) -> list[str]` keeps a SKU
  whose first sale is at or before `cutoff − min_history_weeks` and that has at least `min_nonzero_weeks`
  positive weeks up to and including `cutoff`.

### 3.4 Forecasters (`ml/models/`)

```python
class Forecaster(ABC):
    name: ClassVar[str]
    native_quantiles: ClassVar[bool]   # False → point model; calibration supplies the distribution
    is_global: ClassVar[bool] = False  # True only for lightgbm: refit on the harness cadence
    stochastic: ClassVar[bool] = False # the harness passes the config seed as the `seed` parameter
    def params(self) -> dict[str, JSONValue]: ...   # JSON-safe constructor kwargs; type(self)(**params()) rebuilds
    def fit(self, demand: Demand, cutoff: Timestamp) -> Self: ...
    def predict(self, demand: Demand, origin: Timestamp, horizon: int, levels: Sequence[float]) -> Forecast: ...
    def save(self, directory: Path) -> None: ...    # model.json {model, format, params, cutoff, state} + safe files
    @classmethod
    def load(cls, directory: Path) -> Self: ...
```

Subclasses implement `_fit` / `_predict` (and optionally `_state`, `_save_files`, `_restore`). The public
`fit`/`predict` truncate the frame themselves (`week <= cutoff` / `week <= origin`), refuse an origin before the
fit cutoff, reject SKU series that end before the origin, then sort quantiles across levels and clip at 0. Point
models return every quantile column equal to the point forecast. All constructors take keyword arguments only.

Registry (`ml/models/__init__.py`): `MODEL_REGISTRY: dict[str, type[Forecaster]]`, `build(name, **params)`,
`load_model(directory)` (dispatches on `model.json`). Ids match the pre-registration: `naive`, `seasonal_naive`,
`moving_average`, `croston_sba`, `tsb`, `ets`, `lightgbm`, `chronos2`, `chronos_bolt_small`. statsforecast,
lightgbm and torch are imported on first use.

- Baselines: `seasonal_naive` treats weeks before the first sale as zero demand; `moving_average(window=8)`
  averages the available weeks when there are fewer than 8; `ets` (AutoETS `ZZN`, season length 1) forecasts the
  history mean for SKUs with fewer than 8 weeks.
- `lightgbm`: one native-API booster per level (pre-registered defaults, `seed`, `deterministic=True`,
  `num_threads=1`); trained per tenant on `features.training_rows`; saved as `booster_q<level>.txt` per level
  plus `model.json`.
- `features.py`: `training_rows(demand, cutoff, horizon)` and `prediction_rows(demand, origin, horizon)` return
  `sku, origin, week`, then `FEATURE_COLUMNS` (`h` first), then `target_scale`; training rows add `y` and
  `target` (`y / target_scale`). `CATEGORICAL_FEATURES = ("cls",)`; `require_dense_panel(demand)` validates the
  Demand invariants; `closure_flags(...)`; horizon must be 1..51. Feature definitions where the
  pre-registration is silent are listed in its Deviations section.
- Chronos (`chronos2`, `chronos_bolt_small`): parameters `model_path` (directory or Hugging Face repo id resolved
  in the local cache only), `device="cpu"`, `batch_size=64`, `cache_dir`, `weights_revision` (recorded at load,
  checked on reload). `fit()` loads the weights so unavailability surfaces before any forecast; missing torch,
  the `tsfm` extra or weights raise `ModelUnavailable`, which callers treat as "family unavailable", never as a
  silent fallback. Weights load with `local_files_only=True` and `use_safetensors=True`, and `HF_HUB_OFFLINE=1`
  is set for the process. Native quantiles are mapped to the requested levels by linear interpolation in
  Φ⁻¹(τ), extrapolating along the outermost segment.

### 3.5 Calibration (`ml/calibration.py`)

```python
class Calibrator:
    def __init__(self, variant: Literal["none","global","mondrian","tracking"] = "mondrian",
                 levels=LEVELS, min_bin_size: int = 50, tracking_step: float = 0.05): ...
    def fit(self, scored: Scored) -> Self                    # residuals from past origins only
    def apply(self, forecast: Forecast, classes: Mapping[str, str]) -> Forecast
    def offsets_for(self, cls: str | None, h: int) -> BinOffsets
    def to_dict(self) -> dict; @classmethod from_dict(d) -> Calibrator   # carries a format version
```

Per level τ and bin b, the offset `c_{τ,b}` is the finite-sample conformal quantile of `y − q̂_τ` (rank
`ceil((n+1)τ)` for τ ≥ 0.5, `floor((n+1)τ)` for τ < 0.5, computed with a 1e-9 tolerance, clamped to [1, n]); the
calibrated quantile is `max(0, q̂_τ + c_{τ,b})`, followed by sorting across levels. `mondrian` bins are
class × horizon; a bin with fewer than `min_bin_size` residuals falls back to the horizon-only bin, then to the
global bin, which is used whatever its size. `tracking` starts from the `mondrian` offsets of the same window
and takes one step per target week in time order, `c ← c + η(τ − mean 1{r ≤ c})`, with
`η = tracking_step × the bin's mean absolute residual`. `fit()` on zero residuals raises `ValueError`.

### 3.6 Backtest (`ml/backtest.py`)

`run_backtest(demand, config: BacktestConfig, *, registry=MODEL_REGISTRY) -> BacktestResult`. One call handles
one tenant's demand (per-tenant LightGBM means one call per tenant).

- `BacktestConfig(models: tuple[ModelSpec, ...], origins, horizon=8, levels=LEVELS, refit_every=4,
  calibration_variants=VARIANTS, calibration_window=8, min_bin_size=50, tracking_step=0.05, seed=SEED)`;
  `ModelSpec(name, params={}, label=None)` (the label, or the name, is the `model` column value).
- Global models are refit at origin indices `k` with `k % refit_every == 0`; other models at every origin. The
  harness truncates `demand` to `week <= origin` before every `fit` and `predict`; leakage tests rely on this.
- `calibration_window(scored, origin, prior_origins, window)` (public): rows from the last `window` origins
  before `origin` whose target week is `<= origin`. Fitted variants have no rows for an origin without such
  residuals (the first origin); `none` covers every origin.
- `BacktestResult`: `raw: Scored`, `calibrated: dict[variant, Scored]` (with `variant` column),
  `timing: dict[label, ModelTiming(fit_seconds, predict_seconds, n_fits, n_predicts)]`,
  `unavailable: dict[label, reason]`. A model raising `ModelUnavailable` contributes no rows.

### 3.7 Metrics and statistics (`ml/metrics.py`, `ml/stats.py`)

Conventions follow fev-bench (quantile loss = 2 × pinball). Per-observation arrays: `pinball(y, Q, levels)`,
`scaled_quantile_loss(y, Q, levels, scale)`, `crps_from_quantiles(y, Q, levels)` (trapezoid between the outermost
levels, no tail extrapolation), `coverage(y, lo, hi)` (closed interval), `interval_score(y, lo, hi, alpha)`,
`mase(y, point, scale)`, `pit_values(y, Q, levels, rng)` (randomised over ties: a tie with j quantiles below and m
at or below the actual draws from (τ_j, τ_m)). `wql` and `wape` return one number (NaN when every actual is 0).
`metric_scale(demand, cutoff)` is the per-SKU mean absolute one-step naive error over weeks `<= cutoff` (NaN for a
zero or undefined scale). `summarise(scored, levels)` returns `[model, variant?]`, `by` ∈ {`overall`, `h`, `cls`,
`tenant`?}, `group`, `metric`, `value`, `n` for `sql`, `wql`, `scaled_crps`, `mase`, `wape`,
`coverage_{80,90,95,98}`, `scaled_interval_score_{80,90,95,98}`; scaled metrics average rows with a finite scale.

`stats.paired_bootstrap(diff_by_unit, n=10_000, seed=SEED, confidence=0.95) -> BootstrapResult(estimate, ci_low,
ci_high, confidence, n_units, n_resamples; excludes_zero)` (percentile interval); `holm(p)`;
`wilcoxon_holm(table, alpha=0.05)` (every pair of columns, rows where both are present) → `model_a, model_b, n,
median_diff, statistic, p_value, p_holm, reject`; `clopper_pearson(k, n, confidence=0.95)` (two-sided; a one-sided
95 % upper bound uses `confidence=0.90`); `dm_hln(d, h, alternative="two-sided") -> DMResult` (falls back to the
lag-0 variance and sets `variance_truncated=True` when the long-run variance is not positive).

### 3.8 Decisions and simulation (`ml/paths.py`, `ml/decision.py`, `ml/simulate.py`)

Timing convention shared by decision and simulation: an order placed at the end of week t with lead time L is
available from week t + L + 1, so the protection interval is horizons 1..R+L.

- `quantile_function(Q, levels, u)`: linear between levels, exponential tails fitted to the two outermost
  spacings, floored at 0. `sample_paths(Q: (n, H, L), levels, rho: (n,), n_paths, rng) -> (n, n_paths, H)` via a
  Gaussian AR(1) copula across horizons. `lag1_autocorrelation(history: (n, T) with NaN for missing weeks, *,
  shrinkage=10.0) -> (n,)`: sample ACF shrunk by k/(k + shrinkage), k = positive weeks (`shrinkage=0` gives the
  plain estimate).
- `LeadTime(mean_weeks, cv, max_weeks=6)`: discretised gamma; week w ≥ 2 gets the mass in [w − 0.5, w + 0.5),
  week 1 also absorbs the mass below 0.5; mass above `max_weeks + 0.5` is removed and the rest renormalised;
  `cv=0` is deterministic. Methods `pmf()`, `mean()` (of the discretised distribution), `sample(size, rng)`. `sample_lead_times(...)`.
  `CostParameters(unit_cost, unit_price, holding_rate=0.25, weeks_per_year=52.0)`.
- `protection_demand(paths, lead_time, review_period, rng) -> ProtectionDemand(lead, protection, lead_times,
  review_period, extrapolated)`. When R + L > H each missing week is an independent draw from the SKU's
  horizon-H marginal and the SKU is flagged `extrapolated`.
- `order_up_to(paths, lead_time, review_period, service_level, rng) -> OrderUpTo(level: (n,), demand:
  ProtectionDemand)` (inverse empirical CDF; `lead_time` one profile or one per SKU; `service_level` scalar or
  `(n,)`). `merchant_order_up_to(history: (n, T) with NaN padding, cover_weeks, lookback_weeks=8)` (S = 0 for a
  SKU with no observed week in the window).
- `propose_orders(order_up_to_level, inventory_position, demand: ProtectionDemand, *, costs, moq=0, case_pack=1,
  budget=None) -> OrderPlan(quantity, unconstrained_quantity, order_cost, expected_fill_rate,
  expected_holding_cost, expected_lost_sales_cost, budget; total_cost, budget_binding)`. Whole units, MOQ and
  case-pack rounding; a budget is allocated greedily over the upper concave hull of each SKU's (cost, expected
  units served) curve, and when a hull segment does not fit, the largest affordable order inside it is still
  considered at its own slope. Expected fill and costs use a one-review-cycle backorder approximation.
- `simulate.replay(policy: (n, W) array | Callable[[PolicyState], (n,)], demand_actual, lead_time, rng, *, costs,
  initial_on_hand=None) -> ReplayResult` (lost sales, R = 1, lead times drawn up front for common random
  numbers; default start `ceil(S[:, 0])`, `initial_on_hand` required for callbacks): per-SKU demanded, served,
  lost, fill rate, cycle service level, stockout weeks, average on-hand, holding and lost-margin cost, plus weekly
  traces. `frontier(parameters, results, *, sku_index=None) -> Frontier(parameter, average_on_hand, fill_rate)`
  (pooled fill rate, mean per-SKU on-hand; `efficient()` drops dominated points).
  `compare_at_matched_inventory(policy, reference) -> MatchedComparison`: linear interpolation of the policy's
  efficient frontier, held at the last efficient fill rate up to the largest inventory any swept point reached;
  NaN outside that range (never extrapolated).

### 3.9 Promotion gate (`ml/gate.py`)

`gate_test(loss_champion: (T, n), loss_challenger: (T, n), *, look: int, alpha=0.05, block=3, n_boot=5000,
seed=SEED) -> GateResult(statistic, p_value, alpha_k, ci, decision: "promote" | "keep" | "insufficient_data",
n_origins)`. NaN marks an unscored SKU-origin. The statistic is the mean of the per-origin SKU-mean loss
difference (champion − challenger). The test is a one-sided **studentised** moving-block bootstrap (bootstrap-t;
ADR-0013): k = T // block blocks per resample, overlapping-block standard error, centre = mean of the overlapping
block means; resamples without a studentiser count as ±∞ pivots (conservative). `ci` is the bootstrap-t
interval at confidence 1 − 2α_k. Looks are numbered from 1: `alpha_at_look(alpha, look) = alpha · 2^-look`, so
the spent alphas sum to at most `alpha`. Fewer than `2 · block` origins → `insufficient_data`.

`aa_replay(loss_a, loss_b, n_replays, rng, *, look=1, alpha=0.05, block=3, n_boot=5000) -> AAResult(n_replays,
promotions, ci, p_values; rate)` swaps the arms of each SKU independently with probability 1/2 per replay.
`power_curve(loss_a, loss_b, improvements, n_replays, rng, ...)` scales the challenger's losses by
`1 − improvement` with the same swaps and bootstrap streams; improvement 0 reproduces `aa_replay`.

### 3.10 Artifacts (`ml/artifacts.py`)

`ArtifactStore(root)`: `put_dir(path) -> digest` stores a model directory as `root/sha256/<digest>/content/…` plus
`root/sha256/<digest>/manifest.json` (file paths, sizes, per-file SHA-256); the digest is the SHA-256 of the
canonical manifest JSON. `get_dir(digest) -> Path` verifies the manifest and content before returning; `has(digest)`.
Only `.json` (must parse), `.txt` (UTF-8 without NUL bytes) and `.parquet` (PAR1 magic) files are accepted;
symlinks and file-less trees are refused. Errors: `ArtifactRefused` (put), `ArtifactCorrupt` (verification,
including disallowed files planted in the store; `put_dir` raises rather than overwrite a corrupt copy),
`ArtifactNotFound` (a `KeyError`); a malformed digest raises `ValueError`. Also `scan_dir`, `tree_digest`.

## 4. Data model

PostgreSQL 17. All primary keys are UUIDv4 unless noted; all timestamps are `timestamptz` (UTC). Enumerated text
columns have CHECK constraints listing their values. References to acting users (`created_by`, `decided_by`,
`approved_by`, `updated_by`) are `ON DELETE SET NULL`.

### 4.1 Platform (global) tables

These carry no RLS; services scope every query explicitly.

| Table | Key columns and constraints |
|---|---|
| `users` | `email citext unique`, `password_hash`, `display_name` (1–100 chars), `email_verified_at`, `mfa_secret_enc bytea`, `mfa_enabled_at` (requires a secret), `mfa_last_step bigint` (last accepted TOTP step; replay protection), `failed_logins int`, `locked_until`, `is_platform_admin bool default false`, `created_at`, `deleted_at` (tombstone after account deletion; personal data scrubbed) |
| `sessions` | `user_id fk`, `token_hash bytea unique` (SHA-256 of a 32-byte random token), `csrf_hash` (SHA-256 of the CSRF token), `mfa_satisfied bool`, `created_at`, `last_seen_at`, `expires_at`, `idle_expires_at` (≤ `expires_at`), `ip inet`, `user_agent`, `revoked_at` |
| `one_time_tokens` | `user_id fk null` (required unless `purpose = 'invite'`), `purpose` (`verify_email` \| `reset_password` \| `invite`), `token_hash unique`, `expires_at`, `used_at`, `org_id null`, `role null`, `email null` (all three required for invites), `created_by` (inviter), `created_at`; partial unique index on (`org_id`, `email`) where `purpose = 'invite' AND used_at IS NULL` |
| `mfa_recovery_codes` | `user_id fk`, `code_hash` (SHA-256), `used_at`, `created_at`; unique (`user_id`, `code_hash`) |
| `organizations` | `name` (1–100 chars), `slug unique` (lower-case, digits, hyphens), `plan` (`free` \| `team` \| `business`), `created_at`, `deleted_at` (set when deletion is requested; the org is hidden) |
| `memberships` | PK (`org_id`, `user_id`), `role` (`owner` \| `admin` \| `analyst` \| `viewer`), `created_at`. "At least one owner" is enforced in `services/members.py` under `SELECT … FOR UPDATE` on the organisation row (it cannot be expressed as an index) |
| `api_keys` | `org_id fk`, `name`, `prefix` (unique, `^[a-z0-9]{8}$`, shown in UI), `key_hash` (SHA-256 of the secret), `scopes text[]` (non-empty subset of `read`, `ingest:write`), `created_by`, `created_at`, `last_used_at`, `revoked_at` |
| `subscriptions` | PK `org_id`, `plan`, `status` (`active` \| `trialing` \| `past_due` \| `canceled`), `provider_customer_id unique`, `provider_subscription_id unique`, `current_period_end`, `cancel_at_period_end`, `last_event_at` (creation time of the newest applied provider event; older events are ignored), `updated_at` |
| `billing_events` | PK `provider_event_id`, `type`, `payload jsonb`, `received_at`, `processed_at`, `error` — idempotency for webhooks |
| `usage` | PK (`org_id`, `period` date = first day of the month, `metric`), `value bigint ≥ 0` — metered: `backtest_runs`, `forecast_runs`, `rows_ingested` |
| `jobs` | `org_id fk null` (NULL for system jobs: account e-mails, and `delete_org`, whose target org is in the payload so the row survives the cascade it triggers), `kind`, `status` (`queued` \| `running` \| `succeeded` \| `failed` \| `cancelled`), `heavy bool`, `payload jsonb`, `result jsonb`, `error text`, `attempts` (failed attempts), `max_attempts` (default 3), `run_after`, `locked_by`, `heartbeat_at`, `idempotency_key`, `created_by`, `created_at`, `started_at`, `finished_at`, `updated_at`; unique (`org_id`, `idempotency_key`); partial index on (`run_after`) where `status = 'queued'`; partial index on (`heartbeat_at`) where `status = 'running'`; **partial unique index on (`org_id`) where `status = 'running' AND heavy`** (one heavy job per org, enforced by the database) |
| `rate_limits` | PK `key text`, `tokens double precision`, `updated_at` — token buckets |
| `audit_log` | `id bigint GENERATED ALWAYS AS IDENTITY`, `org_id null`, `actor_user_id null`, `actor_api_key_id null` (deliberately no foreign keys, so entries outlive deleted orgs and users), `action`, `target_type`, `target_id`, `ip inet`, `details jsonb`, `created_at`; append-only (the app role holds INSERT and SELECT only) |

### 4.2 Tenant tables (RLS)

Every tenant table carries `org_id uuid not null references organizations(id) on delete cascade`. References
**between tenant tables are composite** `(org_id, <id>)` foreign keys onto `UNIQUE (org_id, id)` of the parent
(ADR-0012): foreign-key checks bypass RLS, so a single-column reference would let one tenant attach rows to
another tenant's parent.

| Table | Purpose / key columns |
|---|---|
| `uploads` | `kind` (`orders` \| `products` \| `inventory`), `filename`, `sha256` (hex), `size_bytes`, `rows_total`, `rows_accepted`, `rows_quarantined`, `status` (`pending` \| `processing` \| `accepted` \| `rejected`), `report jsonb`, `created_by`, `created_at`, `updated_at`; unique (`org_id`, `sha256`, `kind`) → re-upload is idempotent; unique (`org_id`, `id`) |
| `quarantine_rows` | (`org_id`, `upload_id`) → `uploads` cascade, `row_number ≥ 1`, `reason_code` (ReasonCode enum), `raw jsonb` (capped at 1,000 rows per upload by the ingest service) |
| `order_lines` | (`org_id`, `upload_id`) → `uploads` cascade, `order_id`, `sku`, `ordered_at`, `quantity`, `unit_price > 0`, `customer_ref` (hashed); index (`org_id`, `sku`, `ordered_at`) |
| `products` | PK (`org_id`, `sku`), `description`, `unit_cost`, `unit_price`, `moq ≥ 1` (default 1), `case_pack ≥ 1` (default 1), `lead_time_mean_weeks`, `lead_time_cv`, `active` (default true), `updated_at` |
| `demand_weekly` | PK (`org_id`, `sku`, `week`), `quantity ≥ 0`, `mean_price`, `closed` — `week` is a Monday; rebuilt from `order_lines` |
| `inventory_snapshots` | PK (`org_id`, `sku`, `as_of`), `on_hand` (the column allows negative values for recorded back-orders; the stage-1 upload contract `validate_inventory` quarantines them), `on_order ≥ 0` |
| `supply_settings` | PK `org_id`, `review_period_weeks` (1–52, default 1), `service_level` (0–1 exclusive, default 0.95), `holding_cost_rate` (default 0.25), `default_lead_time_mean_weeks` (default 2), `default_lead_time_cv` (default 0.4), `budget_cap`, `currency` (ISO 4217, default GBP), `rule_cover_weeks` (merchant's N-weeks rule, default 4), `rule_lookback_weeks` (default 8), `updated_by`, `updated_at` |
| `model_versions` | `family`, `params jsonb`, `calibration jsonb`, `stage` (`candidate` \| `shadow` \| `champion` \| `archived` \| `rejected`), `data_hash`, `code_version`, `artifact_digest` (hex), `metrics jsonb`, `parent_id` (composite self-reference), `created_at`, `promoted_at`; partial unique index: one `champion` per org |
| `backtests` | `job_id` → `jobs` (`SET NULL`; partial unique when not null), `status` (`queued` \| `running` \| `succeeded` \| `failed`), `config jsonb`, `summary jsonb` (headline metrics with CIs), `artifact_digest`, `created_by`, `created_at`, `finished_at` |
| `forecast_runs` | (`org_id`, `model_version_id`) → `model_versions`, `origin` date, `created_at`, `job_id` → `jobs` (`SET NULL`; partial unique when not null) |
| `forecast_values` | PK (`run_id`, `sku`, `h`), (`org_id`, `run_id`) → `forecast_runs` cascade, `week`, `quantiles float8[]` (exactly `len(LEVELS)` values, LEVELS order), `h ≥ 1` |
| `order_proposals` | (`org_id`, `forecast_run_id`) → `forecast_runs`, `status` (`draft` \| `approved` \| `rejected` \| `exported`), `created_by`, `decided_by`, `decided_at` (required unless draft), `totals jsonb`, `created_at`; approval requires `decided_by <> created_by` unless the org has a single member (service rule) |
| `order_lines_proposed` | PK (`proposal_id`, `sku`), (`org_id`, `proposal_id`) → `order_proposals` cascade, `quantity ≥ 0`, `order_week`, `order_up_to`, `inventory_position`, `expected_fill_rate` (0–1), `expected_cost`, `details jsonb` |
| `gate_decisions` | (`org_id`, `champion_id` null) and (`org_id`, `challenger_id`) → `model_versions`, `look` (the gate's look number, ≥ 1; the column CHECK only enforces ≥ 0), `statistic`, `p_value`, `alpha_k`, `ci_low`, `ci_high`, `outcome` (`promote` \| `keep` \| `insufficient_data`), `approved_by`, `created_at` |
| `monitor_points` | PK (`org_id`, `model_version_id`, `week`), (`org_id`, `model_version_id`) → `model_versions` cascade, `coverage80`, `coverage95` (0–1), `sql`, `n ≥ 0` |

RLS on every tenant table (all 15 above):

```sql
ALTER TABLE t ENABLE ROW LEVEL SECURITY; ALTER TABLE t FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON t
  USING (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
  WITH CHECK (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid);
```

`current_setting('app.org_id', true)` is NULL before the setting was ever used on a connection but `''` after a
transaction-local `set_config` has ended (pooled connections); `NULLIF` maps both to NULL, so an unbound query
returns zero rows and writes nothing (fail closed) instead of raising. `Database.tenant_tx(org_id)` opens a
transaction and calls `bind_tenant(session, org_id)`, which runs `SELECT set_config('app.org_id', :id, true)`
(transaction-local).

Roles (`deploy/postgres/init.sql`): `stockwright_owner` (LOGIN) owns the database and schema and runs migrations;
`stockwright_app` (NOLOGIN group) holds DML grants; `stockwright_api` (LOGIN, used by API and worker) inherits
`stockwright_app` without `SET ROLE`. None is superuser or `BYPASSRLS`. The `0001` migration grants DML to
`stockwright_app` (audit_log: INSERT/SELECT only; `alembic_version`: SELECT only) and sets `ALTER DEFAULT
PRIVILEGES` so tables later created by `stockwright_owner` get DML grants automatically. RLS is never implicit:
`tests/platform/test_schema.py` fails if a table with `org_id` is neither in `TENANT_TABLE_NAMES` with forced RLS
nor a known platform table. `db.MIGRATION_HEAD` must equal the Alembic head (a test enforces it; `/readyz` uses it).

### 4.3 Files

Everything an organisation owns on disk lives below `ARTIFACT_DIR/orgs/<org_id>/` (`storage.org_root(settings,
org_id)`): model artifacts in `ArtifactStore(org_root(settings, org_id) / "models")`, exports in
`exports/<job_id>.zip`. The `delete_org` job removes this directory, then runs the hooks added with
`services.deletion.register_org_deletion_hook`.

## 5. HTTP API

Base path `/api/v1` for every route, health included. JSON everywhere except uploads (multipart) and exports
(CSV/ZIP). Errors use one envelope: `{"error": {"code": "snake_case", "message": "human readable", "details":
{...}?}}` with the right status code. OpenAPI is served at `/api/v1/openapi.json` outside production, and in
production only with `EXPOSE_OPENAPI=true`. Path parameter for the organisation is `{org_id}` (UUID).

The platform areas (Health, Auth, Orgs, API keys, Billing, Jobs) are implemented; the remaining rows are the
contract for the product backend.

| Area | Endpoints |
|---|---|
| Health | `GET /healthz` (process up), `GET /readyz` (DB reachable and migrations at `MIGRATION_HEAD`; 503 `database_unavailable` or `migrations_pending`), `GET /metrics` (Prometheus; requires `Authorization: Bearer <STOCKWRIGHT_METRICS_TOKEN>`; 404 when no token is configured or the token is wrong) |
| Auth | `POST /auth/register`, `POST /auth/login`, `POST /auth/login/mfa`, `POST /auth/logout`, `GET /auth/me`, `POST /auth/verify-email`, `POST /auth/verify-email/resend`, `POST /auth/password/forgot`, `POST /auth/password/reset`, `POST /auth/password/change`, `GET /auth/sessions`, `DELETE /auth/sessions/{id}`, `POST /auth/mfa/setup`, `POST /auth/mfa/enable`, `POST /auth/mfa/disable` (`{password, code? \| recovery_code?}`), `POST /auth/mfa/recovery-codes`, `DELETE /auth/account` (`{password, code?, recovery_code?}`) |
| Orgs | `GET /orgs`, `POST /orgs`, `GET /orgs/{org_id}`, `PATCH /orgs/{org_id}`, `DELETE /orgs/{org_id}` (`{confirm_slug}`; 202 with the `delete_org` job), `GET /orgs/{org_id}/members`, `PATCH /orgs/{org_id}/members/{user_id}`, `DELETE /orgs/{org_id}/members/{user_id}`, `POST /orgs/{org_id}/invitations`, `GET /orgs/{org_id}/invitations`, `DELETE /orgs/{org_id}/invitations/{id}`, `POST /invitations/accept`, `GET /orgs/{org_id}/audit`, `POST /orgs/{org_id}/export` (job), `GET /orgs/{org_id}/exports/{job_id}` (ZIP) |
| API keys | `GET/POST /orgs/{org_id}/api-keys`, `DELETE /orgs/{org_id}/api-keys/{id}` |
| Billing | `GET /orgs/{org_id}/billing` (plan, entitlements, usage), `POST /orgs/{org_id}/billing/checkout` (409 `subscription_exists` while the org has a provider subscription that is not canceled; plan changes for a live subscription go through the portal), `POST /orgs/{org_id}/billing/portal`, `POST /billing/webhook` (Stripe signature, no session) |
| Data | `POST /orgs/{org_id}/uploads` (multipart; kind), `GET /orgs/{org_id}/uploads`, `GET /orgs/{org_id}/uploads/{id}`, `GET /orgs/{org_id}/uploads/{id}/quarantine`, `GET /orgs/{org_id}/catalog` (SKUs with class, history stats, paging/search), `GET /orgs/{org_id}/catalog/{sku}` (weekly history), `PATCH /orgs/{org_id}/products/{sku}`, `GET/PUT /orgs/{org_id}/settings/supply` |
| Ingest (API key) | `POST /ingest/orders` (CSV body, `ingest:write` scope) |
| Backtests | `POST /orgs/{org_id}/backtests` (job), `GET /orgs/{org_id}/backtests`, `GET /orgs/{org_id}/backtests/{id}`, `GET /orgs/{org_id}/backtests/{id}/skus/{sku}` |
| Models | `GET /orgs/{org_id}/models`, `POST /orgs/{org_id}/models/{id}/promote`, `POST /orgs/{org_id}/models/{id}/rollback`, `GET /orgs/{org_id}/gate-decisions` |
| Forecasts | `POST /orgs/{org_id}/forecasts` (job, champion), `GET /orgs/{org_id}/forecasts/latest`, `GET /orgs/{org_id}/forecasts/{run}/skus/{sku}` |
| Orders | `POST /orgs/{org_id}/order-proposals`, `GET /orgs/{org_id}/order-proposals`, `GET /orgs/{org_id}/order-proposals/{id}`, `POST …/{id}/approve`, `POST …/{id}/reject`, `GET …/{id}/export.csv` |
| Monitoring | `GET /orgs/{org_id}/monitoring` (coverage/loss series, breaches), `POST /orgs/{org_id}/cycles` (run weekly cycle job) |
| Jobs | `GET /orgs/{org_id}/jobs/{id}` (also accepts API keys with the `read` scope) |

Cross-cutting error codes: 401 `not_authenticated`, 403 `forbidden`, 403 `insufficient_scope` (API key), 401
`session_required` (API key on a session-only endpoint), 404 `org_not_found`, 403 `csrf_failed`, 403
`email_not_verified`, 403 `plan_limit_exceeded` (`details: {entitlement, limit, current, requested}`), 409
`ownership_transfer_required`, 409 `subscription_exists`, 413 `payload_too_large`, 429 `rate_limited` (with
`Retry-After`), 503 `billing_unavailable`, 503 `database_unavailable`.

### 5.1 Authorisation matrix

| Action | owner | admin | analyst | viewer |
|---|---|---|---|---|
| read data, forecasts, reports, models; list members; leave the org (remove self) | ✓ | ✓ | ✓ | ✓ |
| upload data, run backtests/forecasts, create proposals | ✓ | ✓ | ✓ | |
| approve/reject proposals, promote/rollback models, edit supply settings | ✓ | ✓ | | |
| manage members, invitations, API keys; view audit log; view billing; rename org | ✓ | ✓ | | |
| billing checkout and portal, data export, org deletion, ownership transfer | ✓ | | | |

Ownership transfer is `PATCH /orgs/{org_id}/members/{user_id}` with `role=owner`, by an owner only. Enforced in
one dependency, `app.api.deps.require_role(minimum, api_key_scope=None)` (aliases `ViewerAccess`,
`AnalystAccess`, `AdminAccess`, `OwnerAccess`), and again by RLS for row visibility. Non-members get 404
`org_not_found` (existence is not revealed); members below the minimum get 403 `forbidden`. API keys pass only
where `api_key_scope` is set (`ApiKeyScope.READ` = `read`, `ApiKeyScope.INGEST_WRITE` = `ingest:write`) and
only for their own organisation. Entitlements (plan limits: SKUs, members including pending invitations,
backtests per month, API keys) are checked in services with `services.billing.check_entitlement` /
`ensure_within_limit` before work is enqueued; plan entitlements apply while the subscription is `active`,
`trialing` or `past_due`.

## 6. Jobs

`jobs` rows are claimed with:

```sql
UPDATE jobs SET status='running', locked_by=:worker, heartbeat_at=now(), started_at=now(), updated_at=now()
 WHERE id = (SELECT j.id FROM jobs j
              WHERE j.status='queued' AND j.run_after <= now() AND j.kind = ANY(:kinds)
                AND (NOT j.heavy OR j.org_id IS NULL OR NOT EXISTS (
                     SELECT 1 FROM jobs r WHERE r.org_id = j.org_id AND r.heavy AND r.status='running'))
              ORDER BY j.run_after, j.created_at FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING id, org_id, kind, payload, attempts, max_attempts
```

A worker claims only kinds it has handlers for. At most one heavy job per org runs at a time (claim predicate
plus the partial unique index). The heartbeat (`JOB_HEARTBEAT_SECONDS`, 15 s) updates `heartbeat_at` only while
the row is still `running` and locked by this worker; a transient database error is logged and retried on the
next tick. Maintenance (every `JOB_STALE_SECONDS / 2`) reaps `running` jobs whose heartbeat is older than
`JOB_STALE_SECONDS` (120 s), prunes rate-limit buckets and deletes sessions expired more than 30 days ago.

Outcomes (`worker/executors.py`; `Executor.run(job, *, timeout_seconds, stop: threading.Event, abandon:
threading.Event) -> Outcome`):

| Outcome | Recorded as |
|---|---|
| `Succeeded(result)` | `succeeded`, `result` stored |
| `Failed(error, retryable)` and reaped jobs | `attempts + 1`; re-queued with `run_after = now() + base · 2^attempts` (`JOB_BACKOFF_BASE_SECONDS`, 30 s; `attempts` before the increment) while `attempts + 1 < max_attempts`, otherwise `failed`. A handler raising `PermanentJobError` fails without retry |
| `TimedOut` | child killed; `failed` with `timeout: exceeded … wall-clock limit`, no retry |
| `Released` | SIGTERM: claiming stops; after `WORKER_SHUTDOWN_GRACE_SECONDS` the child is killed and the job re-queued without counting an attempt |
| `Abandoned` | the heartbeat found the job no longer ours (reaped and re-queued): the heartbeat sets `abandon`, the child is killed and nothing is recorded, so a reaped job never keeps running beside its requeued copy |

`ProcessExecutor` (production) runs each job in a child process (`WORKER_START_METHOD`, default `spawn`) and
enforces the per-kind wall-clock limit; `JobContext(job_id: UUID, org_id: UUID | None, kind, payload, attempt,
settings, database)`. `InlineExecutor` (tests, tooling) cannot enforce limits or abandon. Handlers are idempotent:
they write results in one tenant transaction keyed by the job id. Worker connections share the API's database
timeouts (`statement_timeout`, `lock_timeout`, `idle_in_transaction_session_timeout = 60 s`): handlers must not
hold a transaction open across long computation.

| Kind | Heavy | Time limit | Max attempts |
|---|---|---|---|
| `send_email` | no | 60 s | 5 |
| `export_org` | no | 30 min | 3 |
| `delete_org` | no | 30 min | 5 |
| `ingest_upload` | no | 30 min | 3 |
| `rebuild_demand` | no | 30 min | 3 |
| `backtest` | yes | 6 h | 2 |
| `forecast` | yes | 2 h | 2 |
| `weekly_cycle` | yes | 6 h | 2 |

Extension points: kinds are declared with `services.jobs.register_job_kind(JobKind(name, heavy, timeout_seconds,
max_attempts))` (enqueue metadata only, no handler import); handlers with `worker.registry.register(kind, fn)` as
module-level functions (re-imported in the child process). The platform handlers (`send_email`, `export_org`,
`delete_org`, in `stockwright.app.worker.handlers`) are always loaded first; `STOCKWRIGHT_WORKER_HANDLER_MODULES`
lists only the additional product modules.

## 7. Security model (summary; full threat model in [`docs/security/THREAT_MODEL.md`](../security/THREAT_MODEL.md))

- Passwords: argon2id (defaults at the RFC 9106 low-memory profile; production refuses lower parameters), NFKC
  normalised, 12–128 chars, rejected if in the bundled blocklist (1,000 generated common patterns) or equal to the
  email.
- Sessions: opaque 256-bit token in `__Host-sw_session` (HttpOnly, Secure, SameSite=Lax, Path=/; the cookie is
  `sw_session` without the prefix when `COOKIE_SECURE=false` in development); only its SHA-256 is stored. 12-hour
  idle and 7-day absolute expiry. Token rotated on login, MFA completion and password change; a password change revokes
  the user's other sessions and a password reset revokes all of them. A login with MFA enabled creates a pending session (10 minutes) accepted only by
  `/auth/login/mfa` and `/auth/logout`. Login requires a verified e-mail: 403 `email_not_verified`, returned only
  after a correct password.
- CSRF: token = base64url(HMAC-SHA256(key = session token, `stockwright/csrf/v1`)); only its SHA-256 is stored. It
  is returned by `/auth/login`, `/auth/login/mfa`, `/auth/password/change` and `/auth/me` and required in
  `X-CSRF-Token` on every unsafe cookie-authenticated request (constant-time comparison). `Origin` (or `Referer`)
  must equal `APP_ORIGIN` on all unsafe requests, login and register included. Exempt: requests carrying an
  `Authorization` header, and the Stripe webhook.
- MFA: TOTP (RFC 6238, 30 s, ±1 step) with the secret encrypted by AES-256-GCM under `SECRET_ENCRYPTION_KEY` and
  bound to the user; 10 single-use recovery codes hashed with SHA-256; a used time step is rejected
  (`users.mfa_last_step`).
- Account enumeration: login, register, forgot-password and resend respond identically whether or not the account
  exists; timing is equalised by hashing a dummy password.
- Rate limits (Postgres token buckets; 429 `rate_limited` with `Retry-After`): login per IP and per account,
  register per IP, verification and reset e-mails per address, second-factor checks per user, uploads per org
  (`rate_limit_upload_org`, to be enforced by the product upload endpoint). Re-authentication by a signed-in user
  (`/auth/password/change`, `/auth/mfa/enable`, `/auth/mfa/recovery-codes`, `/auth/mfa/disable`,
  `DELETE /auth/account`) draws from the same buckets: `mfa_user` for codes and `login_account` for passwords.
  Progressive account lockout after repeated failures.
- API keys: `sw_<prefix>_<secret>`; SHA-256 of the secret stored; scopes checked per endpoint; usable only on
  endpoints that opt in through `require_role(..., api_key_scope=...)`.
- E-mail links carry tokens in the URL fragment (`#token=…`), which browsers never send to servers or in
  `Referer`.
- Deletion: `DELETE /auth/account` scrubs personal data and keeps a tombstone; organisations where the user is the
  only member get `delete_org` jobs; 409 `ownership_transfer_required` if the user is the sole owner of an org
  with other members. `DELETE /orgs/{org_id}` hides the org and revokes its API keys immediately and queues
  `delete_org`, which also cancels the Stripe subscription when Stripe is configured.
- Billing: Stripe webhooks are verified (HMAC-SHA256 over `t.payload`, 300 s tolerance), idempotent per event id
  and ordered by `last_event_at`. State machine: `canceled` is terminal per subscription id; `incomplete` is
  ignored; `paused` and `incomplete_expired` map to `canceled`; `unpaid` maps to `past_due`.
- Request bodies: `MAX_REQUEST_BODY_BYTES` (1 MiB) by default, `MAX_UPLOAD_BYTES` (25 MiB) for
  `/api/v1/orgs/{id}/uploads` and `/api/v1/ingest/*`; checked by `Content-Length` and by counting streamed bytes.
- Uploads: max rows 1,000,000, max columns 64, max cell length 1,000 (`ml.data.contracts.Limits`), UTF-8 only,
  `.csv` or gzip with a decompressed-size cap; parsed with pandas in a worker job, never executed or stored with
  user-supplied names.
- CSV exports: text cells beginning with `=`, `+`, `-`, `@`, tab or CR are prefixed with `'` (formula injection);
  numbers are written as numbers.
- Headers: CSP `default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src
  'none'`, HSTS (production), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy:
  no-referrer`, `Permissions-Policy`, `Cross-Origin-Opener-Policy` and `Cross-Origin-Resource-Policy:
  same-origin`, `Cache-Control: no-store`. CORS disabled (same origin).
- Model artifacts: only JSON / LightGBM text / parquet, content-addressed and verified on load; foundation-model
  weights load from a local directory or the local Hugging Face cache with `local_files_only=True`,
  `use_safetensors=True` and `HF_HUB_OFFLINE=1`.

## 8. Configuration

`app/config.py` (pydantic-settings, env prefix `STOCKWRIGHT_`, frozen). `ENVIRONMENT` ∈ {`development`, `test`,
`production`}. Notable settings: `DATABASE_URL` (runtime role), `MIGRATION_DATABASE_URL` (owner role, used only by
`stockwright migrate`), `MIGRATIONS_DIR`, database pool and timeout settings (`DATABASE_STATEMENT_TIMEOUT_MS`
15,000, `DATABASE_LOCK_TIMEOUT_MS` 5,000), `APP_ORIGIN`, `COOKIE_SECURE`, `EXPOSE_OPENAPI`, `TRUSTED_PROXY_COUNT`
(number of proxies whose `X-Forwarded-For` entries are trusted), `MAX_REQUEST_BODY_BYTES`, `MAX_UPLOAD_BYTES`,
`METRICS_TOKEN`, session and token lifetimes, `SECRET_ENCRYPTION_KEY` (base64, 32 bytes), argon2 parameters,
lockout parameters, rate-limit rules (`RATE_LIMIT_*`), e-mail backend and SMTP settings, Stripe keys and price
ids (`STRIPE_PRICE_TEAM`, `STRIPE_PRICE_BUSINESS`), `ARTIFACT_DIR`, worker settings (`WORKER_POLL_INTERVAL_SECONDS`,
`JOB_HEARTBEAT_SECONDS`, `JOB_STALE_SECONDS`, `JOB_BACKOFF_BASE_SECONDS`, `WORKER_SHUTDOWN_GRACE_SECONDS`,
`WORKER_START_METHOD`, `WORKER_HANDLER_MODULES`).

In `production` the app refuses to start if: `SECRET_ENCRYPTION_KEY` is missing or weak, the email backend is the
file outbox, `COOKIE_SECURE` is false, `APP_ORIGIN` is not https, the database URL user is `stockwright_owner` or
`postgres`, `DEBUG=true`, or the argon2 parameters are below the RFC 9106 low-memory profile. Outside production,
a missing `SECRET_ENCRYPTION_KEY` means a random per-process key (MFA secrets do not survive a restart).
`.env.example` documents every variable.

## 9. Frontend

React 19 + TypeScript (strict) + Vite, React Router, TanStack Query, `openapi-typescript` types with `openapi-fetch`.
Charts are small SVG components built on `d3-scale`/`d3-shape` (fan charts, coverage over time, frontier).
A single CSS design-token file (type scale, spacing, colours, radii) and component CSS; no UI kit. Screens:
sign-in/up, verify, reset, MFA; onboarding; Data (uploads, quarantine, catalogue); Evidence (backtest report);
Forecasts (SKU drill-down); Orders (proposal, approve, export); Models (registry, gate decisions, monitoring,
rollback); Settings (organisation, members, API keys, billing, security, data export and deletion, audit log).

Routes the backend links to (e-mail links read the token from the URL fragment): `/verify-email`,
`/reset-password`, `/invitations/accept`, `/sign-in`, `/forgot-password`, `/settings/security`,
`/orgs/{id}/settings/billing?checkout=success|canceled`.

## 10. Deployment

This section is the target for the deployment stage. In the committed stage-1 code only
`deploy/postgres/init.sql` and `deploy/postgres/init.sh` exist; the image, compose file, backup tooling and
`docs/operations/RUNBOOK.md` are delivered later.

One image (`deploy/Dockerfile`, multi-stage, non-root user, read-only root filesystem except `/var/stockwright`)
runs `stockwright api` or `stockwright worker`. `deploy/docker-compose.yml` runs Postgres, a one-shot migration
container (owner role, `stockwright migrate`; needs `migrations/` from the source tree or `MIGRATIONS_DIR`), API,
worker and a static file server for the SPA behind the API origin. Database bootstrap: `deploy/postgres/init.sql`
is plain SQL that reads the role passwords from the session settings `stockwright.owner_password` and
`stockwright.api_password`; `deploy/postgres/init.sh` is the `docker-entrypoint-initdb.d` wrapper that sets them
from `STOCKWRIGHT_OWNER_PASSWORD` and `STOCKWRIGHT_API_PASSWORD`. `init.sql` is mounted outside
`/docker-entrypoint-initdb.d` (default `/opt/stockwright/init.sql`). Health checks use `/api/v1/readyz`. Backups:
`pg_dump` custom format nightly plus the artifact directory; restore is documented and tested in
`docs/operations/RUNBOOK.md`.

## 11. Failure handling

Rows about product behaviour (foundation model missing, corrupt artifact in a forecast job, coverage breach,
upload idempotency) are the contract for the product backend; the others describe implemented platform code.

| Failure | Behaviour |
|---|---|
| DB unavailable | `/api/v1/readyz` 503; requests fail fast with 503 `database_unavailable`; pool pre-ping and bounded timeouts |
| Worker crash mid-job | heartbeat expiry → reaper re-queues with backoff; handlers are idempotent |
| Job reaped while its worker is still alive | heartbeat sees the lost lock → child killed (`Abandoned`), nothing recorded |
| Transient DB error during a heartbeat | logged, retried on the next tick; only the reaper declares a job lost |
| Job exceeds time limit | child process killed, job `failed` with `timeout`, user sees the error |
| Foundation model missing | family reported `unavailable` in backtests; champion selection ignores it |
| Corrupt artifact | digest mismatch → `ArtifactCorrupt`; forecast job fails; champion stays in place; alert in monitoring |
| Coverage breach after go-live | automatic rollback to the previous champion, audit entry, and monitoring flag |
| Duplicate webhook / upload / job submit | idempotency keys (`billing_events`, upload sha256, job idempotency key) |
| Late or out-of-order Stripe event | ignored if older than `subscriptions.last_event_at` |
| Second Checkout while subscribed | 409 `subscription_exists` |
| Stripe not configured | billing endpoints return 503 `billing_unavailable`; plan limits still enforced |
