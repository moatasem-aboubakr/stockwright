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
    api/                 platform routers (health, auth, orgs, api_keys, billing, jobs) and product routers (data,
                         ingest, backtests, models, forecasts, orders, monitoring); router.py mounts both groups
                         (PLATFORM_ROUTERS, PRODUCT_ROUTERS) and any create_app(extra_routers=...); deps.py
                         (require_role), product_deps.py (ReadAccess, paging), middleware.py
    services/            business logic; routers stay thin
    worker/              queue, executors, runner, handler registry, platform handlers (handlers.py) and product
                         handlers (product_handlers.py)
    demo/                bundled demo sample (data/, README.md with source, licence and derivation) and
                         build_sample.py, the maintainer script that cut it
    email.py             SMTP and dev file-outbox backends
    logging.py           JSON structured logging with request ids
    metrics.py           Prometheus text exposition for HTTP metrics
    migrate.py           Alembic invocation used by `stockwright migrate`
  cli.py                 `stockwright` admin CLI: api, worker, migrate, create-user, seed-demo, openapi
migrations/              Alembic (owner role); includes RLS policies and grants; revisions in migrations/versions/
scripts/                 export_openapi.py: the OpenAPI document for the web client's generated types
experiments/             offline experiment scripts and configs; outputs to experiments/runs/ (gitignored),
                         curated results to docs/experiments/results/
kaggle/                  scripts that package the library and run experiments as Kaggle kernels
web/                     React + TypeScript (Vite); OpenAPI-generated types
tests/                   ml/ (library), platform/ and product/ (Postgres-backed, throwaway databases from
                         tests/db_support.py), ops/ (deployment, CI, configuration and docs checks), experiments/
deploy/                  Dockerfile, docker-compose.yml, env examples (.env, .env.postgres, .env.migrate) and
                         generate_env.py, healthcheck.py, postgres/ (init.sql + init.sh: roles), backup/
                         (backup.sh, restore.sh), static/ (nginx for the SPA and the /api/ proxy)
docs/                    product, architecture, adr, security, experiments, operations, data (DATA_CARD.md),
                         models (MODEL_CARD.md)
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
| `Scored` | `Forecast` columns + `y` (actual) + `cls` (Syntetos-Boylan class at origin) + `scale` (per-SKU metric scale at origin, NaN if undefined) + `cal_scale` (per-SKU calibration scale at origin, NaN if undefined) | only rows whose target week has an actual |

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
    `bad_number` (including zero quantity and a quantity or price above 10^9 in absolute value),
    `non_positive_price`, `non_product_code`, `future_date`, `cancellation`, `duplicate_line` (within the file or
    an order id already ingested), `date_shift_suspected`, `unit_scale_jump`.
  - Cancellations: negative-quantity rows are quarantined as `cancellation`; a sale in the same file matched to a
    distinct, newly seen cancellation line (rule 4 matching) is quarantined as `cancellation` too. A cancellation
    row that duplicates an earlier row or whose order id is already known removes no sale. If at least 20 % of
    rows (and at least 10) are negative, the file gets the `negative_quantity_burst` warning and no sale is
    removed.
  - `validate_products(df_raw, *, limits, non_product_codes, stored_prices)`: template `sku[, description,
    unit_cost, unit_price, moq, case_pack, lead_time_mean_weeks, lead_time_cv]`; `active` is not uploaded
    (managed through `PATCH /products`). A row whose unit price is below its unit cost is quarantined as
    `bad_number`; a blank cell keeps the stored value, so the ingest passes the stored cost and price of the
    file's SKUs (`stored_prices`) and the rule is checked on the merged pair. `PATCH /products` applies the same
    rule (`price_below_cost`) only when the request sets a cost or a price. `validate_inventory(df_raw, *, limits, as_of, thresholds)`: template `sku, as_of,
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
                 levels=LEVELS, min_bin_size: int = 50, tracking_step: float = 0.05,
                 normalise: bool = True): ...
    def fit(self, scored: Scored) -> Self                    # residuals from past origins only
    def apply(self, forecast: Forecast, classes: Mapping[str, str],
              scales: Mapping[str, float] | None = None) -> Forecast
    def offsets_for(self, cls: str | None, h: int) -> BinOffsets
    def to_dict(self) -> dict; @classmethod from_dict(d) -> Calibrator   # carries a format version
```

Per level τ and bin b, the offset `c_{τ,b}` is the finite-sample conformal quantile of the normalised residual
`(y − q̂_τ) / s` (rank `ceil((n+1)τ)` for τ ≥ 0.5, `floor((n+1)τ)` for τ < 0.5, computed with a 1e-9 tolerance,
clamped to [1, n]); the calibrated quantile is `max(0, q̂_τ + c_{τ,b} · s)`, followed by sorting across levels.
`s` is the SKU's calibration scale at the origin (`normalising_scale`: the mean absolute one-step naive error
with each step winsorised at 3x the SKU's median non-zero step; the `cal_scale` column when fitting, the
`scales` mapping when applying); a missing or zero scale counts as 1. Normalising keeps a bin that pools SKUs of
very different volume from giving a slow seller the residual spread of a fast one (which made orders for
low-volume lumpy SKUs many times too large); winsorising keeps one wholesale-sized week from multiplying a SKU's
offsets (the unwinsorised `metric_scale` still scales the metrics). Calibrators stored in format 1 hold offsets
in demand units and are still applied that way (`normalise=False`); format 2 (normalised by the unwinsorised
scale) was never released and is refused; new ones are written in format 3. `mondrian` bins are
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
| `organizations` | `name` (1–100 chars), `slug unique` (lower-case, digits, hyphens), `plan` (`free` \| `team` \| `business`), `created_at`, `deleted_at` (set when deletion is requested; the org is hidden), `demo_dataset` (text, NULL for every real organisation; CHECK `^[a-z0-9_]{1,64}$`; set only by `stockwright seed-demo`, migration `0002_demo_dataset`) |
| `memberships` | PK (`org_id`, `user_id`), `role` (`owner` \| `admin` \| `analyst` \| `viewer`), `created_at`. "At least one owner" is enforced in `services/members.py` under `SELECT … FOR UPDATE` on the organisation row (it cannot be expressed as an index) |
| `api_keys` | `org_id fk`, `name`, `prefix` (unique, `^[a-z0-9]{8}$`, shown in UI), `key_hash` (SHA-256 of the secret), `scopes text[]` (non-empty subset of `read`, `ingest:write`), `created_by`, `created_at`, `last_used_at`, `revoked_at` |
| `subscriptions` | PK `org_id`, `plan`, `status` (`active` \| `trialing` \| `past_due` \| `canceled`), `provider_customer_id unique`, `provider_subscription_id unique`, `current_period_end`, `cancel_at_period_end`, `last_event_at` (creation time of the newest applied provider event; older events are ignored), `updated_at` |
| `billing_events` | PK `provider_event_id`, `type`, `payload jsonb`, `received_at`, `processed_at`, `error` — idempotency for webhooks |
| `usage` | PK (`org_id`, `period` date = first day of the month, `metric`), `value bigint ≥ 0` — metered: `backtest_runs`, `forecast_runs`, `rows_ingested` |
| `jobs` | `org_id fk null` (NULL for system jobs: account e-mails, and `delete_org`, whose target org is in the payload so the row survives the cascade it triggers), `kind`, `status` (`queued` \| `running` \| `succeeded` \| `failed` \| `cancelled`), `heavy bool`, `payload jsonb`, `result jsonb`, `error text`, `attempts` (failed attempts), `max_attempts` (default 3), `run_after`, `locked_by`, `heartbeat_at`, `idempotency_key`, `created_by`, `created_at`, `started_at`, `finished_at`, `updated_at`; unique (`org_id`, `idempotency_key`); partial index on (`run_after`) where `status = 'queued'`; partial index on (`heartbeat_at`) where `status = 'running'`; **partial unique index on (`org_id`) where `status = 'running' AND heavy`** (one heavy job per org, enforced by the database) |
| `rate_limits` | PK `key text`, `tokens double precision`, `updated_at` — token buckets |
| `audit_log` | `id bigint GENERATED ALWAYS AS IDENTITY`, `org_id null`, `actor_user_id null`, `actor_api_key_id null` (deliberately no foreign keys, so entries outlive deleted orgs and users), `action`, `target_type`, `target_id`, `ip inet`, `details jsonb`, `created_at`; append-only for the app role (INSERT and SELECT only). Retention changes it only through two `SECURITY DEFINER` functions owned by `stockwright_owner` and executable by `stockwright_app` (migration `0003_retention`): `stockwright_redact_audit_ips(cutoff, batch)` clears `ip` on entries older than the cutoff and refuses cutoffs younger than 30 days; `stockwright_scrub_deleted_org_audit(org_id, batch)` replaces `details` of a deleted organisation's entries with a marker and refuses while the organisation still exists |

### 4.2 Tenant tables (RLS)

Every tenant table carries `org_id uuid not null references organizations(id) on delete cascade`. References
**between tenant tables are composite** `(org_id, <id>)` foreign keys onto `UNIQUE (org_id, id)` of the parent
(ADR-0012): foreign-key checks bypass RLS, so a single-column reference would let one tenant attach rows to
another tenant's parent.

| Table | Purpose / key columns |
|---|---|
| `uploads` | `kind` (`orders` \| `products` \| `inventory`), `filename`, `sha256` (hex), `size_bytes`, `rows_total`, `rows_accepted`, `rows_quarantined`, `status` (`pending` \| `processing` \| `accepted` \| `rejected`), `report jsonb`, `created_by`, `created_at`, `updated_at`; unique (`org_id`, `sha256`, `kind`) → re-upload is idempotent (re-sent bytes of a `rejected` upload are re-ingested under the same id); unique (`org_id`, `id`) |
| `quarantine_rows` | (`org_id`, `upload_id`) → `uploads` cascade, `row_number ≥ 1`, `reason_code` (ReasonCode enum), `raw jsonb` (capped at 1,000 rows per upload by the ingest service) |
| `order_lines` | (`org_id`, `upload_id`) → `uploads` cascade, `order_id`, `sku`, `ordered_at`, `0 < quantity ≤ 10^9`, `0 < unit_price ≤ 10^9` (migration `0004_order_line_bounds`), `customer_ref` (hashed); index (`org_id`, `sku`, `ordered_at`) |
| `products` | PK (`org_id`, `sku`), `description`, `unit_cost`, `unit_price`, `moq ≥ 1` (default 1), `case_pack ≥ 1` (default 1), `lead_time_mean_weeks`, `lead_time_cv`, `active` (default true), `updated_at` |
| `demand_weekly` | PK (`org_id`, `sku`, `week`), `quantity ≥ 0`, `mean_price`, `closed` — `week` is a Monday; rebuilt from `order_lines` |
| `inventory_snapshots` | PK (`org_id`, `sku`, `as_of`), `on_hand` (the column allows negative values for recorded back-orders; the stage-1 upload contract `validate_inventory` quarantines them), `on_order ≥ 0` |
| `supply_settings` | PK `org_id`, `review_period_weeks` (1–52, default 1), `service_level` (0–1 exclusive, default 0.95), `holding_cost_rate` (default 0.25), `default_lead_time_mean_weeks` (default 2), `default_lead_time_cv` (default 0.4), `budget_cap`, `currency` (ISO 4217, default GBP), `rule_cover_weeks` (merchant's N-weeks rule, default 4), `rule_lookback_weeks` (default 8), `updated_by`, `updated_at` |
| `model_versions` | `family`, `params jsonb`, `calibration jsonb`, `stage` (`candidate` \| `shadow` \| `champion` \| `archived` \| `rejected`), `data_hash`, `code_version`, `artifact_digest` (hex), `metrics jsonb`, `parent_id` (composite self-reference), `created_at`, `promoted_at`; partial unique index: one `champion` per org |
| `backtests` | `job_id` → `jobs` (`SET NULL`; partial unique when not null), `status` (`queued` \| `running` \| `succeeded` \| `failed`), `config jsonb`, `summary jsonb` (headline metrics with CIs), `artifact_digest`, `created_by`, `created_at`, `finished_at` |
| `forecast_runs` | (`org_id`, `model_version_id`) → `model_versions`, `origin` date, `created_at`, `job_id` → `jobs` (`SET NULL`; partial unique when not null) |
| `forecast_values` | PK (`run_id`, `sku`, `h`), (`org_id`, `run_id`) → `forecast_runs` cascade, `week`, `quantiles float8[]` (exactly `len(LEVELS)` values, LEVELS order), `h ≥ 1` |
| `order_proposals` | (`org_id`, `forecast_run_id`) → `forecast_runs`, `status` (`draft` \| `approved` \| `rejected` \| `exported`), `created_by`, `decided_by`, `decided_at` (required unless draft), `totals jsonb`, `created_at`; the creator may not approve or reject their own proposal while another non-deleted owner or admin exists (403 `self_approval_forbidden`; service rule in `services/orders.py`) |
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
The revisions themselves are in [`migrations/versions/`](../../migrations/versions/); this document does not
repeat the current head, which changes with every migration.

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

Every route below is implemented and mounted by `app/api/router.py` (`PLATFORM_ROUTERS` then `PRODUCT_ROUTERS`);
the OpenAPI document (`stockwright openapi`, `scripts/export_openapi.py`) is the field-level reference and the
source of the web client's types.

**Platform** (role rules in §5.1):

| Area | Endpoints |
|---|---|
| Health | `GET /healthz` (process up), `GET /readyz` (DB reachable and migrations at `MIGRATION_HEAD`; 503 `database_unavailable` or `migrations_pending`), `GET /metrics` (Prometheus; requires `Authorization: Bearer <STOCKWRIGHT_METRICS_TOKEN>`; 404 when no token is configured or the token is wrong) |
| Auth | `POST /auth/register`, `POST /auth/login`, `POST /auth/login/mfa`, `POST /auth/logout`, `GET /auth/me`, `POST /auth/verify-email`, `POST /auth/verify-email/resend`, `POST /auth/password/forgot`, `POST /auth/password/reset`, `POST /auth/password/change`, `GET /auth/sessions`, `DELETE /auth/sessions/{id}`, `POST /auth/mfa/setup`, `POST /auth/mfa/enable` (`{password, code}`), `POST /auth/mfa/disable` (`{password, code? \| recovery_code?}`), `POST /auth/mfa/recovery-codes`, `DELETE /auth/account` (`{password, code?, recovery_code?}`) |
| Orgs | `GET /orgs`, `POST /orgs`, `GET /orgs/{org_id}`, `PATCH /orgs/{org_id}`, `DELETE /orgs/{org_id}` (`{confirm_slug, password, code?|recovery_code?}`; 202 with the `delete_org` job), `GET /orgs/{org_id}/members`, `PATCH /orgs/{org_id}/members/{user_id}`, `DELETE /orgs/{org_id}/members/{user_id}`, `POST /orgs/{org_id}/invitations`, `GET /orgs/{org_id}/invitations`, `DELETE /orgs/{org_id}/invitations/{id}`, `POST /invitations/accept`, `GET /orgs/{org_id}/audit`, `POST /orgs/{org_id}/export` (job), `GET /orgs/{org_id}/exports/{job_id}` (ZIP; 410 `export_expired` once retention deleted it) |
| API keys | `GET/POST /orgs/{org_id}/api-keys`, `DELETE /orgs/{org_id}/api-keys/{id}` |
| Billing | `GET /orgs/{org_id}/billing` (plan, entitlements, usage), `POST /orgs/{org_id}/billing/checkout` (409 `subscription_exists` while the org has a provider subscription that is not canceled; plan changes for a live subscription go through the portal), `POST /orgs/{org_id}/billing/portal`, `POST /billing/webhook` (Stripe signature, no session) |
| Jobs | `GET /orgs/{org_id}/jobs/{id}` (viewer, or an API key with the `read` scope) |

**Product.** Paths are below `/api/v1/orgs/{org_id}` except `/ingest/orders`. "Role" is the minimum membership
role for a signed-in user; "API key" is the scope an API key of the same organisation needs, and "—" means the
endpoint refuses API keys with 401 `session_required`. Every read endpoint accepts `read` keys; every endpoint that
changes state needs a session. `{sku}` parameters use the path converter, so a SKU containing `/` is sent as `%2F`.
List endpoints take `offset` and `limit` (1–200) and return `{items, total, offset, limit}`.

| Method and path | Role | API key | Notes |
|---|---|---|---|
| `POST /uploads` | analyst | — | multipart `file` (CSV or gzip CSV, ≤ `MAX_UPLOAD_BYTES`) and `kind` (`orders` \| `products` \| `inventory`); 201 with the queued `ingest_upload` job id; 200 with the existing upload for bytes already uploaded (a rejected upload is re-ingested); `upload_org` rate limit |
| `GET /uploads`, `GET /uploads/{id}` | viewer | `read` | upload status, row counts, validation report, latest ingest job id |
| `GET /uploads/{id}/quarantine` | viewer | `read` | quarantined rows, filter `reason` |
| `GET /catalog`, `GET /catalog/{sku}` | viewer | `read` | SKUs with class and history statistics (paging, search, sort); one SKU's weekly history |
| `PATCH /products/{sku}` | analyst | — | `description`, `unit_cost`, `unit_price`, `moq`, `case_pack`, lead time, `active` |
| `GET /settings/supply`, `PUT /settings/supply` | viewer / admin | `read` / — | review period, service level, holding cost rate, default lead time, budget cap, currency, the merchant's N-weeks rule |
| `POST /ingest/orders` | API key only | `ingest:write` | the CSV is the body (`text/csv`, or gzip detected from its first bytes), optional `filename` query; the key's own organisation, so no `{org_id}`; same checks, storage, rate limit and job as `POST /uploads` (401 `api_key_required` / `invalid_api_key`, 403 `insufficient_scope`) |
| `POST /backtests` | analyst | — | optional `{families}`; 202 with the backtest and its `backtest` job; plan limit `backtests per month` |
| `GET /backtests`, `GET /backtests/{id}` | viewer | `read` | status, protocol, summary (held-out metrics, family table, decision replay) |
| `GET /backtests/{id}/skus/{sku}` | viewer | `read` | one SKU's per-origin detail from the verified artifact (409 `artifact_corrupt` if verification fails) |
| `GET /models` | viewer | `read` | model versions with stage, family, metrics, lineage |
| `GET /models/{id}/gate-preview` | viewer | `read` | what the promotion gate would decide now (statistic, p-value, `alpha_k`, CI, outcome, `would_promote`); writes nothing, spends no alpha |
| `POST /models/{id}/promote` | admin | — | the human approval: runs the gate and records a `gate_decisions` row; the candidate becomes champion only if the gate says `promote` |
| `POST /models/{id}/rollback` | admin | — | restores the champion's parent; the rolled-back version becomes `rejected` |
| `GET /gate-decisions` | viewer | `read` | recorded gate decisions |
| `POST /forecasts` | analyst | — | 202 with the `forecast` job (champion; 409 `no_champion` / `no_demand`) |
| `GET /forecasts/latest`, `GET /forecasts/{run_id}/skus/{sku}` | viewer | `read` | latest run summary; one SKU's fan chart |
| `POST /order-proposals` | analyst | — | optional `{forecast_run_id}` (default: latest run); computed in the request; 201 with the draft; 409 `stale_forecast` if the run's model has since been rolled back (`rejected`) |
| `GET /order-proposals`, `GET /order-proposals/{id}` | viewer | `read` | proposals; one proposal with its lines |
| `POST /order-proposals/{id}/approve`, `…/reject` | admin | — | draft only (409 `proposal_not_draft`); approval refused with 409 `stale_forecast` once the forecast's model has been rolled back (rejecting stays possible); not by the creator while another owner or admin exists (403 `self_approval_forbidden`) |
| `GET /order-proposals/{id}/export.csv` | viewer | `read` | approved proposals only (409 `proposal_not_approved`); formula-safe CSV; a `cost_source` column, with `unit_cost` and `line_cost` left blank where the cost was simulated; audit-logged; does not change the proposal's status |
| `GET /monitoring` | viewer | `read` | coverage and loss series per model version (`model_version_id` filter), breach check, sanitised model events |
| `POST /cycles` | analyst | — | 202 with the `weekly_cycle` job (an already queued or running cycle is returned instead) |

Cross-cutting error codes: 401 `not_authenticated`, 403 `forbidden`, 403 `insufficient_scope` (API key), 401
`session_required` (API key on a session-only endpoint), 404 `org_not_found`, 403 `csrf_failed`, 403
`email_not_verified`, 403 `plan_limit_exceeded` (`details: {entitlement, limit, current, requested}`), 409
`ownership_transfer_required`, 409 `subscription_exists`, 413 `payload_too_large`, 429 `rate_limited` (with
`Retry-After`), 400 `invalid_input` (a request value the database cannot store, such as a NUL character in
text), 503 `billing_unavailable`, 503 `database_unavailable`.

Product error codes (all in the same envelope): 400 for unusable files (`unsupported_file_type`, `bad_encoding`,
`malformed_csv`, `malformed_gzip`, `empty_file`, `file_too_large`, `decompressed_too_large`; a file with NUL
bytes is `bad_encoding`; the ingest report can also reject a file before parsing with `too_many_columns` or
`header_too_long`) and invalid
requests (`unknown_family`, `invalid_fields`, `invalid_sort`, `no_changes`, `price_below_cost`); 409 for state
conflicts (`backtest_in_progress`, `backtest_not_ready`, `insufficient_history`, `artifact_corrupt`,
`no_champion`, `no_demand`, `no_forecast`, `stale_forecast`, `no_evidence`, `stale_evidence`, `gate_already_decided`,
`invalid_stage`, `not_champion`, `no_previous_champion`, `proposal_not_draft`, `proposal_not_approved`); 403
`self_approval_forbidden`; 404 `<thing>_not_found`.

### 5.1 Authorisation matrix

| Action | owner | admin | analyst | viewer |
|---|---|---|---|---|
| read data, forecasts, reports, models, gate previews, monitoring; export approved proposals; list members; leave the org (remove self) | ✓ | ✓ | ✓ | ✓ |
| upload data, edit products, run backtests/forecasts/weekly cycles, create proposals | ✓ | ✓ | ✓ | |
| approve/reject proposals, promote/rollback models, edit supply settings | ✓ | ✓ | | |
| manage members, invitations, API keys; view audit log; view billing; rename org | ✓ | ✓ | | |
| billing checkout and portal, data export, org deletion, ownership transfer | ✓ | | | |

Ownership transfer is `PATCH /orgs/{org_id}/members/{user_id}` with `role=owner`, by an owner only. Enforced in
one dependency, `app.api.deps.require_role(minimum, api_key_scope=None)` (aliases `ViewerAccess`,
`AnalystAccess`, `AdminAccess`, `OwnerAccess`), and again by RLS for row visibility. Non-members get 404
`org_not_found` (existence is not revealed); members below the minimum get 403 `forbidden`. API keys pass only
where `api_key_scope` is set (`ApiKeyScope.READ` = `read`, `ApiKeyScope.INGEST_WRITE` = `ingest:write`) and
only for their own organisation: `read` opens every product read endpoint of §5 and `GET /jobs/{id}`
(`app.api.product_deps.ReadAccess`); `ingest:write` opens only `POST /ingest/orders`, which accepts nothing but
API keys (`app.api.ingest.ingest_access`). No API key can change state through any other endpoint. Entitlements (plan limits: SKUs, members including pending invitations,
backtests per month, API keys) are checked in services with `services.billing.check_entitlement` /
`ensure_within_limit` before work is enqueued; plan entitlements apply while the subscription is `active`,
`trialing` or `past_due`.

### 5.2 Product rules: backtest, promotion, monitoring

These rules live in the services named; ADR-0006 (gate) and ADR-0013 (bootstrap) give the reasons.

- **In-app backtest** (`services/backtests.py`, a bounded version of PREREGISTRATION §3): horizon 8, the last
  `BACKTEST_WARMUP_ORIGINS + BACKTEST_SELECTION_ORIGINS + BACKTEST_SCORED_ORIGINS` (4 + 6 + 12) weekly origins
  whose full horizon is observed, LightGBM refit every 4 origins and local models at every origin, `mondrian`
  conformal calibration from the last 8 earlier origins. The origins form three consecutive windows:
  *warm-up* (calibration residuals only, never scored), *selection* (the family with the lowest mean SQL wins,
  counting only target weeks observed by the first evaluation origin) and *evaluation* (`scored_origins`,
  held out: every reported metric, the decision replay and the gate's per-origin losses). The calibration
  variant is fixed, so the family is the only choice made on the data. SKUs need `BACKTEST_MIN_HISTORY_WEEKS`
  of history and `BACKTEST_MIN_NONZERO_WEEKS` positive weeks at the first origin. The selected family is
  stored as a `candidate` model version (fitted on the whole panel) with its calibration and an artifact
  holding the model files and the evaluation losses.
- **Promotion** (`services/registry.py`): `GET …/gate-preview` runs the gate on the stored evidence and writes
  nothing. `POST …/promote` is the admin's approval: the gate runs again under the organisation lock on the same
  evidence and its decision is recorded; the candidate becomes champion only on `promote` (an admin cannot
  override a `keep`). The champion's own family is replayed in the same backtest, so the gate pairs losses on the
  same origins and SKUs; with no champion the reference is the seasonal-naive benchmark (naive for a
  seasonal-naive candidate). Look k against one champion is tested at `GATE_ALPHA · 2^-k`; a pair is decided
  once (`gate_already_decided`); evidence from a backtest against an earlier champion is `stale_evidence`. The
  gate needs at least `2 · GATE_BLOCK` evaluation origins to decide at all.
- **Monitoring and rollback** (`services/monitoring.py`, `services/cycles.py`): each weekly cycle scores earlier
  forecasts against new actuals (80 % and 95 % coverage, mean SQL; known closure weeks excluded). Breach rule:
  over the last `MONITOR_WINDOW_WEEKS` scored weeks, pooling SKU-weeks, the champion breaches when the one-sided
  `1 − MONITOR_BREACH_ALPHA` Clopper-Pearson upper bound of its 80 % coverage is below 0.80 (at least
  `MONITOR_MIN_OBSERVATIONS` SKU-weeks). A breach rolls back to the previous champion; it never promotes.
- **Orders** (`services/orders.py`): a proposal is computed in the request from the forecast's sample paths, the
  latest inventory snapshots, supply settings, MOQ, case packs and the budget cap. Nothing is ordered by the
  product: an admin approves, then exports the CSV.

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
`JOB_STALE_SECONDS` (120 s) and, at most once per `RETENTION_INTERVAL_SECONDS` (3,600 s), runs the retention pass
(`services/retention.py`): one run at a time across workers (a session advisory lock), each rule in short batches
(`RETENTION_BATCH_SIZE` rows, at most `RETENTION_MAX_BATCHES` statements per rule per run), tenant tables only
inside `tenant_tx`. A failing pass is logged and retried at the next interval; it never stops job processing.
The rules and their ages are the `RETENTION_*` settings (§8).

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

| Kind | Heavy | Time limit | Max attempts | Enqueued by | Handler module |
|---|---|---|---|---|---|
| `send_email` | no | 60 s | 5 | account e-mails, invitations, rollback notices (`services/notifications.py`, `services/cycles.py`) | `worker.handlers` |
| `export_org` | no | 30 min | 3 | `POST /orgs/{org_id}/export` | `worker.handlers` |
| `delete_org` | no | 30 min | 5 | `DELETE /orgs/{org_id}`, account deletion | `worker.handlers` |
| `cancel_orphaned_subscription` | no | 120 s | 5 | Stripe webhook naming a deleted organisation, or a second live subscription of one organisation (`services/billing.py`) | `worker.handlers` |
| `ingest_upload` | no | 30 min | 3 | `POST /uploads`, `POST /ingest/orders` (key `ingest:<upload_id>[:<n>]`) | `worker.product_handlers` |
| `rebuild_demand` | no | 30 min | 3 | an accepted orders upload (key `rebuild:<upload_id>`) | `worker.product_handlers` |
| `backtest` | yes | 6 h | 2 | `POST /backtests` | `worker.product_handlers` |
| `forecast` | yes | 2 h | 2 | `POST /forecasts` | `worker.product_handlers` |
| `weekly_cycle` | yes | 6 h | 2 | `POST /cycles` | `worker.product_handlers` |

There is no built-in scheduler: a weekly cycle runs when an analyst or higher requests it (`POST /cycles`,
session only; an already queued or running cycle is returned instead of a second one). The cycle, in order:
for demo organisations, ingest the next week of the bundled sample; rebuild the demand panel; score earlier
forecasts into `monitor_points`; apply the coverage breach rule (§11) and roll back on a breach; forecast with
the (possibly restored) champion; draft an order proposal from that forecast. Each step is idempotent.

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
  idle and 7-day absolute expiry. Token rotated on login, MFA completion, enabling MFA and password change; a
  password change or enabling MFA revokes the user's other sessions and a password reset revokes all of them. A login with MFA enabled creates a pending session (10 minutes) accepted only by
  `/auth/login/mfa` and `/auth/logout`. Login requires a verified e-mail: 403 `email_not_verified`, returned only
  after a correct password.
- CSRF: token = base64url(HMAC-SHA256(key = session token, `stockwright/csrf/v1`)); only its SHA-256 is stored. It
  is returned by `/auth/login`, `/auth/login/mfa`, `/auth/password/change`, `/auth/mfa/enable` and `/auth/me` and
  required in
  `X-CSRF-Token` on every unsafe cookie-authenticated request (constant-time comparison). `Origin` (or `Referer`)
  must equal `APP_ORIGIN` on all unsafe requests, login and register included. Exempt: requests carrying an
  `Authorization` header, and the Stripe webhook.
- MFA: TOTP (RFC 6238, 30 s, ±1 step) with the secret encrypted by AES-256-GCM under `SECRET_ENCRYPTION_KEY` and
  bound to the user; 10 single-use recovery codes hashed with SHA-256; a used time step is rejected
  (`users.mfa_last_step`). Enabling MFA requires the current password and a first code, so the holder of a
  stolen session cannot enrol an authenticator of their own and lock the owner out.
- Account enumeration: login, register, forgot-password and resend respond identically whether or not the account
  exists; timing is equalised by hashing a dummy password.
- Rate limits (Postgres token buckets; 429 `rate_limited` with `Retry-After`): login per IP and per account,
  register per IP, verification and reset e-mails per address, second-factor checks per user, uploads per org
  (`rate_limit_upload_org`, enforced in `services.uploads.create_upload` for `POST /uploads` and
  `POST /ingest/orders` alike), member-requested order proposals per org (`rate_limit_proposal_org`, in
  `services.orders.create_proposal`; the weekly cycle's drafts are not limited). Re-authentication by a signed-in user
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
  ignored; `paused` and `incomplete_expired` map to `canceled`; `unpaid` maps to `past_due`. One live
  subscription per organisation: the first one linked is kept, and a second live subscription (an abandoned
  Checkout paid later, or two owners paying) is rejected with `duplicate subscription` and canceled by a
  `cancel_orphaned_subscription` job. After a cancellation, `checkout.session.completed` does not link the new
  subscription; its own `customer.subscription.*` events do, so it never inherits the old one's `canceled`.
- Request bodies: `MAX_REQUEST_BODY_BYTES` (1 MiB) by default, `MAX_UPLOAD_BYTES` (25 MiB) for
  `/api/v1/orgs/{id}/uploads` and `/api/v1/ingest/*`; checked by `Content-Length` and by counting streamed bytes.
- Uploads: max rows, columns and cell length from `UPLOAD_MAX_ROWS` / `_COLUMNS` / `_CELL_LENGTH` (defaults
  1,000,000 / 64 / 1,000, passed to `ml.data.contracts.Limits`), UTF-8 only, `.csv` or gzip with a
  decompressed-size cap (`UPLOAD_MAX_DECOMPRESSED_BYTES`); parsed with pandas in a worker job, never executed or
  stored with user-supplied names.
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

`app/config.py` (pydantic-settings, env prefix `STOCKWRIGHT_`, frozen; unknown variables are ignored). Every
setting, with its default and meaning, is documented in [`deploy/.env.example`](../../deploy/.env.example)
(`STOCKWRIGHT_MIGRATION_DATABASE_URL` in `deploy/.env.migrate.example`); `tests/ops/test_env_example.py` enumerates
`Settings.model_fields` and fails on any field missing there or here. Groups (names without the prefix):

| Group | Settings |
|---|---|
| Environment and logging | `ENVIRONMENT` (`development` \| `test` \| `production`), `DEBUG`, `LOG_LEVEL`, `LOG_JSON` |
| Database | `DATABASE_URL` (runtime role), `MIGRATION_DATABASE_URL` (owner role, used only by `stockwright migrate`), `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW`, `DATABASE_POOL_TIMEOUT_SECONDS`, `DATABASE_CONNECT_TIMEOUT_SECONDS`, `DATABASE_STATEMENT_TIMEOUT_MS` (15,000), `DATABASE_LOCK_TIMEOUT_MS` (5,000), `MIGRATIONS_DIR` |
| Web | `APP_ORIGIN`, `COOKIE_SECURE`, `EXPOSE_OPENAPI`, `TRUSTED_PROXY_COUNT` (proxies whose `X-Forwarded-For` entries are trusted), `MAX_REQUEST_BODY_BYTES`, `MAX_UPLOAD_BYTES`, `METRICS_TOKEN` |
| Sessions and authentication | `SESSION_IDLE_HOURS`, `SESSION_ABSOLUTE_DAYS`, `MFA_PENDING_MINUTES`, `SECRET_ENCRYPTION_KEY` (base64, 32 bytes), `PASSWORD_HASH_TIME_COST`, `PASSWORD_HASH_MEMORY_KIB`, `PASSWORD_HASH_PARALLELISM`, `LOCKOUT_THRESHOLD`, `LOCKOUT_BASE_SECONDS`, `LOCKOUT_MAX_SECONDS`, `VERIFY_EMAIL_TOKEN_HOURS`, `RESET_PASSWORD_TOKEN_MINUTES`, `INVITATION_TOKEN_DAYS` |
| Rate limits (JSON `{capacity, refill_per_second}`) | `RATE_LIMIT_LOGIN_IP`, `RATE_LIMIT_LOGIN_ACCOUNT`, `RATE_LIMIT_REGISTER_IP`, `RATE_LIMIT_EMAIL_SEND`, `RATE_LIMIT_MFA_SESSION`, `RATE_LIMIT_UPLOAD_ORG`, `RATE_LIMIT_PROPOSAL_ORG` |
| E-mail | `EMAIL_BACKEND` (`smtp` \| `file`), `EMAIL_OUTBOX_DIR`, `EMAIL_FROM`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_SECURITY` (`starttls` \| `tls` \| `none`), `SMTP_TIMEOUT_SECONDS` |
| Billing (optional) | `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_TEAM`, `STRIPE_PRICE_BUSINESS`, `STRIPE_API_BASE`, `STRIPE_WEBHOOK_TOLERANCE_SECONDS`, `STRIPE_TIMEOUT_SECONDS` |
| Storage | `ARTIFACT_DIR` |
| Worker (§6) | `WORKER_POLL_INTERVAL_SECONDS`, `JOB_HEARTBEAT_SECONDS`, `JOB_STALE_SECONDS`, `JOB_BACKOFF_BASE_SECONDS`, `WORKER_SHUTDOWN_GRACE_SECONDS`, `WORKER_START_METHOD`, `WORKER_HANDLER_MODULES` (default `["stockwright.app.worker.product_handlers"]`; imported after the platform handlers) |
| Uploads (§7) | `UPLOAD_MAX_ROWS` (1,000,000), `UPLOAD_MAX_COLUMNS` (64), `UPLOAD_MAX_CELL_LENGTH` (1,000), `UPLOAD_MAX_DECOMPRESSED_BYTES` (200 MiB), `UPLOAD_QUARANTINE_ROWS_STORED` (1,000) |
| Backtests and decisions | `BACKTEST_FAMILIES` (the seven in-app families: `naive`, `seasonal_naive`, `moving_average`, `croston_sba`, `tsb`, `ets`, `lightgbm`), `BACKTEST_WARMUP_ORIGINS` (4), `BACKTEST_SELECTION_ORIGINS` (6), `BACKTEST_SCORED_ORIGINS` (12; the held-out evaluation window), `BACKTEST_MIN_HISTORY_WEEKS` (13), `BACKTEST_MIN_NONZERO_WEEKS` (3), `BACKTEST_BOOTSTRAP_RESAMPLES` (2,000), `DECISION_SAMPLE_PATHS` (500), `DECISION_SKU_CHUNK` (250), `CHRONOS_MODEL_PATH` (unset: Chronos reported unavailable) |
| Promotion gate and monitoring | `GATE_ALPHA` (0.05), `GATE_BLOCK` (3), `GATE_BOOTSTRAP_RESAMPLES` (5,000), `MONITOR_WINDOW_WEEKS` (4), `MONITOR_BREACH_ALPHA` (0.01), `MONITOR_MIN_OBSERVATIONS` (30) |
| Demo | `DEMO_ENABLED` (unset: demo replay on outside production only) |
| Retention (§6 maintenance) | `RETENTION_INTERVAL_SECONDS` (3,600), `RETENTION_BATCH_SIZE` (1,000), `RETENTION_MAX_BATCHES` (20), `RETENTION_EMAIL_PAYLOAD_DAYS` (30), `RETENTION_JOB_DAYS` (90), `RETENTION_EXPORT_DAYS` (7), `RETENTION_TOKEN_DAYS` (7), `RETENTION_SESSION_DAYS` (30), `RETENTION_RATE_LIMIT_HOURS` (24; must cover the slowest rate-limit bucket's refill, checked at start-up), `RETENTION_RAW_UPLOAD_DAYS` (180), `RETENTION_BILLING_EVENT_DAYS` (90), `RETENTION_AUDIT_IP_DAYS` (365; the database function refuses less than 30) |

In `production` the app refuses to start if: `SECRET_ENCRYPTION_KEY` is missing or weak, the email backend is the
file outbox, `COOKIE_SECURE` is false, `APP_ORIGIN` is not https, the database URL user is `stockwright_owner` or
`postgres`, `DEBUG=true`, or the argon2 parameters are below the RFC 9106 low-memory profile. Outside production,
a missing `SECRET_ENCRYPTION_KEY` means a random per-process key (MFA secrets do not survive a restart).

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

Operating procedures (first deployment, secrets, backups, restore, scaling, incidents) are in
[`docs/operations/RUNBOOK.md`](../operations/RUNBOOK.md); signals and alerts in
[`docs/operations/OBSERVABILITY.md`](../operations/OBSERVABILITY.md).

- **Images** (`deploy/Dockerfile`, multi-stage): the runtime image (Python 3.12, dependencies from `uv.lock`,
  uid/gid 10001, read-only root filesystem; writable only `/var/stockwright`, a volume, and a tmpfs `/tmp`) runs
  `stockwright api`, `worker`, `migrate` or `seed-demo`; it carries `migrations/` and sets
  `STOCKWRIGHT_MIGRATIONS_DIR=/app/migrations`, `ARTIFACT_DIR=/var/stockwright/artifacts`,
  `EMAIL_OUTBOX_DIR=/var/stockwright/outbox` and `HF_HUB_OFFLINE=1`. torch and Chronos are added only with the
  build argument `INSTALL_TSFM=true`. The web image (nginx-unprivileged, uid 101) serves the SPA and proxies
  `/api/` to the api service; it answers `/api/v1/metrics` with 404.
- **Compose** (`deploy/docker-compose.yml`): `postgres` (17, pinned by digest), `migrate` (one-shot, owner role;
  api and worker start only after it exits 0), `api`, `worker`, `web` (the only published port, bound to
  `127.0.0.1`), plus profiles `demo` (`seed-demo`) and `ops` (`backup`, `restore`). Every container drops all
  capabilities (postgres gets back the few its entrypoint needs), runs read-only with `no-new-privileges`,
  resource limits and rotated logs. The `db` network is internal; `edge` carries web, api and worker (SMTP and
  Stripe egress).
- **Configuration and least privilege:** three env files, each given only to the containers that need it
  (`deploy/generate_env.py` writes all three with fresh secrets, mode 0600):

  | File | Contents | Containers |
  |---|---|---|
  | `deploy/.env` | runtime settings (§8): runtime-role URL, encryption key, metrics token, SMTP, Stripe | api, worker, seed-demo |
  | `deploy/.env.postgres` | superuser, owner-role and api-role passwords | postgres, backup, restore |
  | `deploy/.env.migrate` | the owner-role URL (`STOCKWRIGHT_MIGRATION_DATABASE_URL`) only | migrate |

  So the api and worker never hold DDL or superuser credentials, and the migration container holds neither the
  runtime secrets nor the superuser password. `tests/ops/test_compose.py` enforces the mapping.
- **Database bootstrap:** `deploy/postgres/init.sql` is plain SQL that reads the role passwords from the session
  settings `stockwright.owner_password` and `stockwright.api_password`; `deploy/postgres/init.sh` is the
  `docker-entrypoint-initdb.d` wrapper that sets them from `STOCKWRIGHT_OWNER_PASSWORD` and
  `STOCKWRIGHT_API_PASSWORD`. `init.sql` is mounted outside `/docker-entrypoint-initdb.d`
  (`/opt/stockwright/init.sql`).
- **Health:** the api container's check calls `/api/v1/readyz` (`deploy/healthcheck.py api`); the worker's does a
  database round trip.
- **Backups:** `make backup` runs `deploy/backup/backup.sh` in the `backup` container as the superuser (tenant
  tables force row-level security): a custom-format `pg_dump`, an archive of the artifact directory, a manifest
  and SHA-256 checksums, into `BACKUP_DIR` on the host (created for uid 10001 by `make backup-dir`). Restore is
  `deploy/backup/restore.sh` (`make restore`); both are tested in `tests/ops/test_backup_restore.py` and the CI
  `docker` job.
- **Demo data:** `stockwright seed-demo --email … --password-stdin` (`make seed-demo`) creates a verified demo
  user and an organisation marked with `organizations.demo_dataset`, loads the bundled Online Retail II sample
  (`src/stockwright/app/demo/`, see [`docs/data/DATA_CARD.md`](../data/DATA_CARD.md)) up to `--replay-weeks`
  (default 12) before its end through the normal upload pipeline, then runs a backtest, a gated promotion, a
  forecast and a draft proposal (`--skip-pipeline` loads the data only). Each weekly cycle of a demo organisation then ingests the next sample week while
  `DEMO_ENABLED` allows it (default: outside production only). Seeding is refused in production without
  `--force-demo`.
- **OpenAPI:** `stockwright openapi [--pretty]` prints the document without a database; `make openapi` writes it
  and regenerates the web client's types (`web/src/api/schema.d.ts`).
- **CI** (`.github/workflows/`): lint, mypy, pytest against Postgres 17 with coverage, pip-audit and bandit, web
  checks, gitleaks, image build and a compose smoke test with a backup, Playwright end-to-end, CodeQL and
  dependency review. Every action is pinned to a full commit SHA (`tests/ops/test_ci_and_tooling.py`).

## 11. Failure handling

Every row describes implemented behaviour; the operator's side of each is in RUNBOOK §9.

| Failure | Behaviour |
|---|---|
| DB unavailable | `/api/v1/readyz` 503; requests fail fast with 503 `database_unavailable`; pool pre-ping and bounded timeouts |
| Worker crash mid-job | heartbeat expiry → reaper re-queues with backoff; handlers are idempotent |
| Job reaped while its worker is still alive | heartbeat sees the lost lock → child killed (`Abandoned`), nothing recorded |
| Transient DB error during a heartbeat | logged, retried on the next tick; only the reaper declares a job lost |
| Job exceeds time limit | child process killed, job `failed` with `timeout`, user sees the error |
| Foundation model missing | family reported `unavailable` in backtests; champion selection ignores it |
| Corrupt artifact | digest mismatch (or a missing artifact) → `ArtifactCorrupt`/`ArtifactNotFound`; the forecast job fails (a weekly cycle completes its other steps and reports the failed forecast in its job result, `forecast.error`); the champion stays in place; a `model.artifact_corrupt` audit entry appears as a monitoring event; `GET …/backtests/{id}/skus/{sku}` answers 409 `artifact_corrupt` |
| Coverage breach after go-live | in the weekly cycle: automatic rollback to the previous champion, `monitoring.breach` and `model.rolled_back` audit entries (shown as monitoring events), and one `send_email` job per owner and admin queued in the rollback's transaction |
| Duplicate webhook / upload / job submit | idempotency keys (`billing_events`, upload sha256, job idempotency key) |
| Late or out-of-order Stripe event | ignored if older than `subscriptions.last_event_at` |
| Second Checkout while subscribed | 409 `subscription_exists` |
| Two Checkout sessions paid (each stays payable for 24 h) | the first subscription linked is kept; the second's events answer `rejected` (`billing_events.error = 'duplicate subscription'`) and queue one `cancel_orphaned_subscription` job for it |
| Checkout paid after the organisation was deleted (sessions stay payable up to 24 h) | webhook answers `rejected` (`billing_events.error = 'deleted organization'`) and queues `cancel_orphaned_subscription`, which cancels the new Stripe subscription; organisations known only by an `org.deleted` audit entry count as deleted, unknown ones stay `unknown organization` and are not touched |
| Stripe not configured | billing endpoints return 503 `billing_unavailable`; plan limits still enforced |
