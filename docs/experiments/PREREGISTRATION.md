# Pre-registration: forecasting, calibration and replenishment experiments

Status: **frozen before any model was fit** (see the git commit that introduced this file). Deviations made after
this commit are listed in [Deviations](#deviations) with the date and reason; nothing above that section is edited
after the freeze except to fix typos.

## 1. Question

Can a merchant with a few thousand SKUs get better replenishment decisions from calibrated probabilistic
forecasts than from the rule most small retailers use ("order enough to cover N weeks of recent average sales"),
and can the platform show that on the merchant's own history before they rely on it?

## 2. Data

- **Source:** UCI Online Retail II (Chen, 2012, doi:10.24432/C5CG6D), licence CC BY 4.0. A UK online gift
  wholesaler/retailer; 1,067,371 transaction lines from 2009-12-01 to 2011-12-09.
- **Integrity:** the archive is pinned by SHA-256 in `experiments/fetch_data.py`
  (zip `572e3627…`, xlsx `bcbe73b3…`).
- **What was looked at before freezing:** row-level structure only (code categories, cancellation counts,
  duplicate counts, date range, weekly line counts) and SKU counts / intermittency classes computed on data
  **before the first origin**. No forecast was produced and no post-origin demand statistic was inspected.

### 2.1 Cleaning rules (applied in this order; each rule's row count is reported)

1. Drop invoices whose number starts with a letter other than `C` (`A…` bad-debt adjustments).
2. Drop lines whose `StockCode` does not match `^\d{5}[A-Za-z]{0,2}$` (postage `POST`, `DOT`, manual `M`,
   carriage `C2`, `BANK CHARGES`, `AMAZONFEE`, `ADJUST`, `TEST…`, gift vouchers, `DCGS…` and similar).
3. Drop exact duplicate lines (all eight columns equal).
4. **Cancellation matching.** A cancellation line (`C…` invoice, negative quantity) with a customer id removes
   one earlier sale line with the same customer, StockCode and absolute quantity, placed at most 30 days before
   the cancellation (the most recent such sale). Unmatched cancellations are treated as returns and do not
   create negative demand. All cancellation lines are then dropped.
5. Drop remaining lines with quantity ≤ 0 or unit price ≤ 0.
6. Demand is the sum of quantity per StockCode per ISO week (Monday start). Large wholesale orders are kept:
   they are real demand. They are flagged in the data-quality report, not removed or capped.
7. The first and last weeks (2009-11-30, 2011-12-05) are partial and are dropped. The panel is
   2009-12-07 … 2011-11-28 (104 weeks). The two weeks with no rows at all (2009-12-28, 2010-12-27) are
   Christmas closures and are kept as zero-demand weeks, with a known-in-advance closure flag.
8. Each SKU's series runs from its first sale week to the panel end with zero-filled gaps.

### 2.2 SKU filter (uses only data before the first origin, 2011-04-25)

A SKU is included if its first sale is at least 52 weeks before 2011-04-25 and it has at least 12 weeks with
positive demand before 2011-04-25. Expected: 2,775 SKUs (computed at freeze time; the pipeline recomputes it).
SKUs are classified with the Syntetos-Boylan scheme (ADI cut-off 1.32, CV² cut-off 0.49) using data before
each origin. At freeze time the pre-period classes were: lumpy 1,666, erratic 836, intermittent 173, smooth 100.

### 2.3 Synthetic tenancy and supply parameters (disclosed simulation)

Online Retail II comes from one retailer. To exercise per-tenant behaviour, SKUs are split into three demo
tenants by `int(sha256(stock_code)[:8], 16) % 3`. Each tenant gets a simulated supplier profile. Lead times
are whole weeks drawn from a discretised gamma distribution, truncated to 1–6 weeks:

| Tenant | Profile | Lead time mean | Lead time CV |
|---|---|---|---|
| T0 | domestic | 1.5 weeks | 0.3 |
| T1 | mixed | 2.5 weeks | 0.4 |
| T2 | import | 4.0 weeks | 0.5 |

Unit cost is 0.6 × the SKU's median unit price before the first origin, so the simulated gross margin is 40 %.
The holding cost rate is 25 % of unit cost per year. Every money figure derived from these numbers is labelled
"simulated", and sensitivity analyses vary them.

## 3. Evaluation design

- **Horizon** H = 8 weeks; forecasts are made at the end of an origin week t for weeks t+1 … t+8.
- **Origins:** 24 consecutive weekly origins, 2011-04-25 … 2011-10-03 (the last origin whose full horizon is
  observed by 2011-11-28):
  - origins 1–8 (2011-04-25 … 2011-06-13): **calibration warm-up**, not scored;
  - origins 9–20 (2011-06-20 … 2011-09-05): **development**: any configuration choice (calibration variant,
    champion selection, LightGBM settings) may only look at these;
  - origins 21–24 (2011-09-12 … 2011-10-03): **confirmation**: touched once, after all choices are fixed;
    headline numbers come from here.
- **Refitting:** global models (LightGBM) are refit every 4 origins on all data up to the refit origin; local
  statistical models are refit at every origin; foundation models are zero-shot (never trained on this data).
- **Calibration** for origin k only uses residuals from earlier origins j whose target week j+h ≤ k, from the
  last 8 such origins.
- **Seeds:** 20261207 for every random component.

## 4. Models (fixed list)

| Id | Model | Notes |
|---|---|---|
| `naive` | last observed week | |
| `seasonal_naive` | same week last year (lag 52) | all filtered SKUs have ≥ 52 weeks |
| `moving_average` | mean of last 8 weeks | also the merchant rule's demand estimate |
| `croston_sba` | Croston with Syntetos-Boylan bias correction | statsforecast |
| `tsb` | Teunter-Syntetos-Babai, α_d = α_p = 0.1 | statsforecast |
| `ets` | AutoETS, non-seasonal (two full seasons of history are not available) | statsforecast |
| `lightgbm` | global quantile LightGBM per tenant, direct multi-horizon (horizon as a feature), target scaled by the SKU's 26-week mean at the origin | defaults in §4.1 |
| `chronos2` | Chronos-2 (120M), zero-shot, full available context | Apache-2.0 weights |
| `chronos_bolt_small` | Chronos-Bolt small, zero-shot | secondary TSFM |

Point models get a predictive distribution from the calibration layer (empirical residual quantiles per
calibration bin). LightGBM and the Chronos models have native quantiles that are then calibrated.

### 4.1 LightGBM defaults

One model per quantile level; `objective=quantile`, `num_leaves=31`, `learning_rate=0.05`, `n_estimators=300`,
`min_data_in_leaf=50`, `feature_fraction=0.8`, `bagging_fraction=0.8`, `bagging_freq=1`. Quantiles are sorted
after prediction (monotone rearrangement) and clipped at zero. Features are computed from data at or before the
origin only: horizon; the last 8 weekly values; rolling mean, standard deviation and maximum over 4/8/26/52
weeks; share of zero weeks over 26 weeks; weeks since the last sale; the value 52 weeks before the target week
and its ±1-week neighbourhood mean; week of year of the target week, a Christmas-closure flag and weeks to
Christmas; last known unit price relative to the SKU's 26-week median price; log of the scale; the Syntetos-Boylan
class at the origin. The future price is never used.

## 5. Quantile levels and metrics

- Levels: 0.01, 0.025, 0.05, 0.1, 0.2, …, 0.9, 0.95, 0.975, 0.99.
- **Primary metric:** scaled quantile loss (SQL) over levels 0.1 … 0.9, scaled per SKU by the in-sample
  mean absolute one-step naive error before the origin (as in fev-bench).
- Secondary: WQL (same levels), MASE and WAPE of the median, CRPS approximated on the full level grid,
  empirical coverage of the 80/90/95/98 % central intervals, interval (Winkler) score, PIT histogram.
- All metrics are reported overall, per tenant, per horizon and per Syntetos-Boylan class.

## 6. Calibration variants (ablation)

`none` (raw model quantiles) · `global` (per-level split conformal pooled over all SKUs and horizons) ·
`mondrian` (per-level split conformal per class × horizon bin) · `tracking` (online per-level quantile tracking
on top of `mondrian`, step size 0.05 × bin scale). The variant used by the product is chosen on development
origins by mean |coverage − nominal| across the four intervals, ties broken by SQL.

## 7. Decision evaluation

- **Policy:** periodic review, R = 1 week, lost sales. Order-up-to level S = the target quantile of demand
  over the protection interval (R + lead time), estimated by Monte Carlo over 1,000 demand sample paths drawn
  from the calibrated quantiles (Gaussian copula with the SKU's lag-1 autocorrelation before the origin) and
  lead-time draws. Orders are rounded up to whole units.
- **Merchant rule:** order up to N × (mean demand of the last 8 weeks), N ∈ {2, 3, 4, 6, 8}.
- **Replay:** a simulated inventory runs over the 16 development + confirmation weeks per SKU with the tenant's
  lead-time distribution, starting from the policy's own S at the first week.
- **Comparison at matched inventory:** sweep the policy's target service level over {0.5, 0.7, 0.8, 0.9, 0.95,
  0.98} and the rule's N; interpolate each method's (average on-hand units, fill rate) frontier; compare fill
  rate at the average inventory of each rule point. Fill rate = units served / units demanded.

## 8. Hypotheses (targets; results are reported whatever they are)

- **H1 (decision).** At the average inventory of the merchant rule with N = 4, the calibrated policy built on
  the selected champion model reaches a higher fill rate, with a 95 % paired bootstrap CI over SKUs (10,000
  resamples) excluding zero, in each tenant's supplier profile. All other N and failing cells are reported.
- **H2 (calibration).** With the selected calibration variant, empirical coverage of the 80 % and 95 %
  intervals on confirmation origins is within ±3 percentage points of nominal for the champion model.
  The uncalibrated miss of `lightgbm` and `chronos2` is reported alongside.
- **H3 (models).** The best model beats `seasonal_naive` on SQL with a paired bootstrap CI over SKUs excluding
  zero. Foundation models vs LightGBM vs Croston/ETS is reported by class with **no directional prediction**.
  Pairwise differences are tested with Wilcoxon signed-rank tests on per-SKU SQL, Holm-corrected.
- **H4 (promotion gate).** The gate (one-sided paired moving-block bootstrap on per-origin SKU-mean SQL
  differences, block length 3, 5,000 resamples, α-spending α_k = 0.05 · 2^-k per challenger lineage) promotes an
  equal-performance challenger in at most 5 % of ≥ 500 A/A replays; the Clopper-Pearson 95 % upper bound is
  reported. Power is reported for injected 5 % and 10 % SQL improvements.
- **H5 (operations).** 100 % of injected data faults (unit ×1000 batch, duplicated invoices, shifted date
  column, schema drift, negative-quantity burst) are quarantined or rejected at ingest; automatic rollback
  completes within 60 seconds of a coverage breach. Runtime and peak memory of a weekly cycle are reported with
  the hardware and load at the time of measurement.

## 9. Statistics

Paired bootstrap over SKUs (SKU is the resampling unit, keeping all its origins and horizons together),
10,000 resamples, percentile intervals. Wilcoxon signed-rank with Holm correction for model pairs. Clopper-Pearson
intervals for proportions. fev-style win rate and skill score versus `seasonal_naive`.

## 10. Threats to validity (known in advance)

One source retailer; two Christmas seasons; synthetic tenancy and simulated costs and lead times; the
confirmation window precedes the Christmas peak; Online Retail II may be part of foundation-model pretraining
corpora (not verifiable from this network), which would favour the Chronos models; split conformal loses its
finite-sample guarantee under temporal dependence.

## Deviations

Each entry is dated and was checked against the code at the time of writing. It gives what the frozen text says,
what is implemented, the reason, and the expected effect on the results. Entries marked *clarification* record
how the code reads text that was silent or ambiguous; they are listed because the reading can change the numbers.
Entries are not edited later; a change gets a new dated entry.

### 2026-12-07: library implementation (stage 1, before any experiment run)

No forecast, backtest, gate or replay had been run on Online Retail II when these entries were written. The only
real-data computation was one run of the cleaning, weekly aggregation, SKU filter, classification and ingest
checks (entry D1).

**D1. SKU filter: 2,739 SKUs instead of the expected 2,775 (§2.2).**

- *Frozen text:* "Expected: 2,775 SKUs (computed at freeze time; the pipeline recomputes it)", with pre-period
  classes lumpy 1,666, erratic 836, intermittent 173, smooth 100.
- *Implemented:* `clean_online_retail` → `to_weekly` → `sku_filter(demand, 2011-04-25, min_history_weeks=52,
  min_nonzero_weeks=12)`: first sale on or before 2010-04-26 and at least 12 weeks with positive demand up to and
  including the week of 2011-04-25 (see D9 for the inclusive reading). One run on the full dataset gave
  **2,739 SKUs (−36, −1.3 %)**. The panel matched §2.1 exactly (2009-12-07 … 2011-11-28, 104 weeks, closures
  2009-12-28 and 2010-12-27).
- *Reason:* the freeze-time count came from an exploratory computation that was not kept as code, and its exact
  variant could not be reproduced. Other readings tried in the same run (strict versus inclusive cutoff and
  history boundary) gave 2,737 to 2,762, and upper-casing stock codes gave 2,720; none gives 2,775. The most
  likely cause is a difference in the exploratory cleaning (for example cancellation matching or duplicate
  handling), which changes how many weeks have positive demand. The filter was not adjusted to hit the number.
- *Decision:* the experiments use the implemented, tested filter. The SKU count and the class mix are reported
  from the actual experiment run, not from the freeze-time figures. For orientation only, the stage-1 run gave
  lumpy 1,659, erratic 821, intermittent 162, smooth 97 (computed with the classification variant that the final
  code implements, but not by re-running the final code).
- *Expected impact:* small. The population is 1.3 % smaller and the class proportions in the stage-1 run are
  within 0.6 percentage points of the frozen ones. Tenant sizes shift accordingly.

**D2. Promotion gate: studentised moving-block bootstrap, looks numbered from 1 (§8 H4).**

- *Frozen text:* "one-sided paired moving-block bootstrap on per-origin SKU-mean SQL differences, block length 3,
  5,000 resamples, α-spending α_k = 0.05 · 2^-k per challenger lineage".
- *Implemented (`ml.gate.gate_test`):* block length 3 and 5,000 resamples as frozen, but the bootstrap is
  **studentised (bootstrap-t)** rather than a percentile bootstrap of the mean: the observed mean is studentised
  by the overlapping-block standard error; each resample draws ⌊T/3⌋ blocks, is centred on the mean of the
  overlapping block means and studentised by its own standard error; p = (1 + #{pivot* ≥ observed pivot}) /
  (1 + B). Resamples that draw the same block every time have no studentiser and count as ±∞ pivots
  (conservative). Fewer than 6 origins gives `insufficient_data`. The reported interval is the bootstrap-t
  interval at confidence 1 − 2α_k. **Looks are numbered from k = 1**, so the first look is tested at 0.025.
- *Reason:* on synthetic null data the percentile version promoted an equally good challenger about 10 % of the
  time at T = 8–12 origins and the first look (nominal 2.5 %), which would fail the H4 target. The studentised
  version measured about 2.3 % on iid synthetic nulls and 3.4 % pooled over 800 synthetic A/A replays; an
  independent check measured 1.3–2.3 % at T = 9–16. The frozen text does not say where k starts; with k = 0 the
  spent alphas sum to 0.10, so only k ≥ 1 keeps each lineage at α = 0.05. These choices were made on synthetic
  data only (ADR-0013).
- *Expected impact:* fewer false promotions and less power when few origins are available. With block 3 and
  T ≤ 8 origins (two blocks per resample) the gate practically never promotes at the first look: each of the
  T − 2 blocks is drawn twice with probability 1/(T − 2)², and such a resample counts as +∞ whenever that block's
  mean exceeds the centre, so the expected p-value is at least 1/36 (T = 8), above 0.025. This floor holds only
  in expectation over the 5,000 resamples. At T = 8, when a single block mean exceeds the centre, Monte Carlo
  variation can take the p-value just below 0.025 (as low as 0.022 on synthetic data); no promotion occurred in
  2,000 synthetic iid null runs at T = 8. The gate
  remains oversized when per-origin differences stay correlated beyond the 3-week block (about 0.05–0.07 at the
  first look for AR(1) ρ = 0.5 on synthetic data); H4 reports the real-data A/A rate whatever it is.

**D3. PIT for count data is randomised over ties (§5).**

- *Frozen text:* "PIT histogram", construction unspecified.
- *Implemented (`ml.metrics.pit_values`):* an actual strictly between two distinct quantiles gets the linear
  interpolation between their levels. An actual equal to one or more quantiles (typical for whole-unit demand,
  especially zeros), with j quantiles strictly below it and m at or below it, gets a uniform draw on (τ_j, τ_m);
  below the lowest quantile (0, τ_1); above the highest (τ_L, 1). Draws use a seeded generator.
- *Reason:* weekly demand is integer. Without randomisation over ties, and with the first implementation's draw
  on (τ_{j+1}, τ_m), exact Poisson quantiles produced PIT histograms with empty deciles (found in the stage-1
  review), which would make every model look miscalibrated. Randomised PIT follows Czado, Gneiting & Held (2009).
- *Expected impact:* calibrated count forecasts give flat PIT histograms in expectation. With 15 levels the PIT
  only places a value within one level bracket, so individual deciles can deviate by up to about one bracket for
  coarse counts even under perfect calibration (exact Poisson(3) quantiles: deciles between 0.074 and 0.2). PIT
  histograms are read with this caveat.

**D4. LightGBM feature definitions and training set where §4.1 is silent.**

- *Frozen text:* §4.1 lists the features by name.
- *Implemented (`ml.features`, `ml.models.gbm`):*
  1. Target scale = mean demand over the last 26 weeks at the origin (fewer weeks for younger series), falling
     back to the SKU's whole-history mean when that is 0. Target = y / scale; predictions are multiplied back.
  2. "Log of the scale" = natural log of that target scale.
  3. Rolling mean, standard deviation (ddof = 1) and maximum over 4/8/26/52 weeks and the 26-week zero share use
     the weeks available when the series is shorter than the window. Values that would need weeks before the
     SKU's first sale (early lags, early seasonal values) are missing (NaN) and handled by LightGBM's missing-value
     logic. `lag_1` is the origin week.
  4. Seasonal value = demand 52 weeks before the target week; its neighbourhood mean averages that week and its
     two neighbours over the values available.
  5. Christmas-closure flag of the target week: closures observed at or before the origin are projected as an
     annual calendar anchored on the week containing 1 January; a target week is flagged only if the matching
     closure was observed by the origin.
  6. Weeks to Christmas = weeks from the target week to the Monday-start week containing 25 December (0 in that
     week, then counting to the next year's).
  7. Price feature = last known weekly mean unit price divided by the median weekly mean price over the last
     26 weeks (missing when no price was seen in that window).
  8. Class = integer code of the Syntetos-Boylan class at the origin (computed by `classify` at each origin),
     declared categorical.
  9. Training rows: every (SKU, origin week, h = 1…8) in the SKU's series whose target week is at or before the
     fit cutoff. One model per tenant (one `run_backtest` call per tenant).
  10. Settings outside the frozen list: `n_estimators` is the number of boosting rounds; `seed` = 20261207,
      `deterministic = true`, `num_threads = 1`.
- *Reason:* §4.1 names the features without defining them.
- *Expected impact:* these choices define the model. They were fixed and tested on synthetic data before any
  LightGBM fit on real data and are not tuned.

**D5. Calibration details: bin fallback and the tracking variant (§6).**

- *Frozen text:* `mondrian` = per-level split conformal per class × horizon bin; `tracking` = "online per-level
  quantile tracking on top of `mondrian`, step size 0.05 × bin scale".
- *Implemented (`ml.calibration`):* conformal offsets use rank ⌈(n+1)τ⌉ for τ ≥ 0.5 and ⌊(n+1)τ⌋ for τ < 0.5,
  clamped to [1, n]. A class × horizon bin with fewer than 50 residuals falls back to the horizon-only bin, then to
  the global bin, which is used whatever its size. `tracking` starts at every origin from the `mondrian` offsets
  fitted on the same calibration window and takes one step per target week in time order over that window's
  residuals: c ← c + η(τ − mean over the week's rows of 1{r ≤ c}), with η = 0.05 × the bin's mean absolute
  residual (over its rows and levels). It does not carry state from one origin to the next.
- *Reason:* the frozen text defines neither the minimum bin size nor "bin scale", and keeping each origin's
  calibrator a function of its own window makes the variants comparable on identical residuals.
- *Expected impact:* `tracking` is a recency-weighting heuristic on the same window, without a coverage guarantee;
  it re-uses the residuals that set its starting point. Its comparison with `mondrian` is read as such. Small
  classes (smooth, intermittent) fall back to coarser bins more often.

**D6. Calibration window reading (§3), clarification.**

- *Frozen text:* calibration for origin k "only uses residuals from earlier origins j whose target week j+h ≤ k,
  from the last 8 such origins".
- *Implemented (`ml.backtest.calibration_window`):* take the last 8 origins before k, then keep the residuals whose
  target week is ≤ k. Horizon-h residuals therefore come from 9 − h origins (h = 1: 8 origins; h = 8: 1 origin).
  The other reading, the last 8 qualifying origins per horizon, would give every horizon 8 origins and reach
  further back for long horizons.
- *Reason:* the code was written to the first reading; the ambiguity was found in the stage-1 review. The
  implemented reading is kept rather than changed after review without a protocol reason.
- *Expected impact:* long-horizon bins have fewer and more recent residuals, so they fall back to coarser bins
  more often and their offsets are noisier. The first origin has no calibrated forecasts; it lies in the unscored
  warm-up (origins 1–8), so scoring is unaffected.

**D7. Lag-1 autocorrelation for the copula (§7). Status: open until the experiment configuration is fixed.**

- *Frozen text:* "Gaussian copula with the SKU's lag-1 autocorrelation before the origin".
- *Implemented (`ml.paths.lag1_autocorrelation`):* the sample lag-1 autocorrelation (missing weeks ignored), by
  default shrunk by k / (k + 10), where k is the number of weeks with positive demand. `shrinkage=0` gives the
  plain estimate.
- *Resolution:* the experiment configuration records the shrinkage value. With `shrinkage=0` there is no
  deviation. If the default is used, this entry is the deviation: the reason is that the sample estimate is noisy
  and biased for series with few sales, and the expected impact is that ρ is pulled towards 0 for intermittent
  SKUs, which narrows multi-week protection-demand distributions (and lowers high-service order-up-to levels)
  where the true ρ is positive.
- *Related reading:* the latent copula correlation is set equal to the demand-scale autocorrelation. For skewed or
  intermittent marginals the generated paths' rank correlation is lower than the latent ρ, so dependence is
  somewhat understated. The frozen wording allows this reading.

**D8. A/A replay, power injection and the Clopper-Pearson bound (§8 H4), clarification.**

- *Implemented (`ml.gate.aa_replay`, `power_curve`):* each A/A replay swaps the two arms of every SKU independently
  with probability 1/2 (independent spawned random streams) and runs the gate at look 1. Power multiplies the
  challenger's losses by 1 − improvement (0.05 and 0.10) with the same swaps and bootstrap streams. The reported
  Clopper-Pearson upper bound is the upper end of the two-sided 95 % interval, which is a one-sided 97.5 % bound.
- *Expected impact:* the swap is an exact null only if neither arm is persistently better on particular SKUs;
  persistent SKU-level differences inflate the measured false-promotion rate, which works against passing H4. The
  two-sided bound is more conservative than a one-sided 95 % bound.

**D9. Cut-offs, classification, cleaning and metric conventions, clarification.**

- "Before the origin" and "before 2011-04-25" are read as "observed by the end of the origin week", that is
  weeks ≤ origin, consistent with §3 (forecasts are made at the end of origin week t). This applies to the SKU
  filter (positive weeks counted including the week of 2011-04-25), classification, the metric scale and the
  features.
- Classification uses every week from the SKU's first sale up to and including the origin, closure weeks
  included as zero demand, and the population variance of the non-zero sizes for CV². The first implementation
  left closure weeks out; it was changed to include them because §2.1 keeps closures as zero-demand weeks and
  §2.2 does not exclude them. The stage-1 data run also showed that the inclusive variant is closer to the frozen
  class counts, so this choice was not made blind to those counts.
- Cleaning: rule 6 flags (does not remove) lines at least 20 × their SKU's median line quantity. Rule 7 drops the
  first and last calendar weeks when the first or last timestamp does not cover them completely; on the dataset
  this drops exactly the two weeks named in §2.1. Weekly price is the plain mean of the week's line unit prices.
- Metric scale = mean |y_t − y_{t−1}| over the SKU's weeks from its first sale up to and including the origin
  (zero weeks and closures included). Rows whose scale is zero or undefined are left out of the scaled metrics.
- Quantile losses follow fev-bench: 2 × pinball for SQL, WQL and CRPS; rankings are unaffected by the factor. CRPS
  integrates by the trapezoid rule between the outermost levels (0.01 and 0.99) without tail extrapolation, which
  slightly underestimates it.
- Interval coverage counts an actual on a bound as covered (closed interval). For whole-unit demand, for example
  a zero week with a lower quantile of 0, this gives higher coverage than a half-open interval would; H2 coverage
  is measured with closed intervals.
- Wilcoxon signed-rank tests are two-sided, drop zero differences (Wilcoxon's original treatment) and use, for
  each pair, the SKUs where both models have a value.

**D10. Supply simulation conventions (§2.3, §7), clarification.**

- Lead-time discretisation: week w ≥ 2 gets the gamma mass in [w − 0.5, w + 0.5); week 1 also takes the mass
  below 0.5; mass above 6.5 is removed and the rest renormalised (the truncation §2.3 requires). Resulting means:
  T0 1.49, T1 2.49, **T2 3.49 weeks** (nominal 1.5, 2.5, 4.0). The import profile is therefore shorter on average
  than its nominal mean.
- Timing: an order placed at the end of week t with lead time L is available from week t + L + 1, so the
  protection interval is horizons 1 … R + L. With R = 1 and L ≤ 6 this always lies within H = 8, so the experiments
  never need demand beyond the forecast horizon.
- Order-up-to level: inverse empirical CDF of protection-interval demand over the 1,000 paths. Quantile function
  between levels: linear; beyond the outer levels: exponential tails fitted to the two outermost spacings, floored
  at 0.
- Replay: lost sales; each week's order is ⌈S − (on hand + on order)⌉, floored at 0; lead times are drawn up front
  per SKU and week, so every point of a sweep faces the same supply (common random numbers). Average on-hand is
  the mean end-of-week stock after demand is served. Frontier fill rate is pooled (total served / total
  demanded).
- Matched inventory: the policy's efficient (non-dominated) frontier is interpolated linearly and held at its last
  efficient fill rate up to the largest inventory any swept service level reached. Rule points outside the
  inventory range the sweep reached get no comparison; nothing is extrapolated.

**D11. Model fallbacks and the foundation-model quantile mapping (§4), clarification.**

- Fallbacks for short histories: `ets` forecasts the history mean below 8 weeks (AutoETS cannot fit), and
  `moving_average` averages the available weeks below 8. `seasonal_naive` treats weeks before the first sale as
  zero. Every filtered SKU has at least 52 weeks of history, so none of these paths is reached in the experiments.
- Chronos models emit quantiles at their own levels (Chronos-Bolt 0.1 … 0.9; Chronos-2 0.01, 0.05, 0.1 … 0.9,
  0.95, 0.99). They are mapped to the §5 levels by linear interpolation in normal-score space Φ⁻¹(τ),
  extrapolating along the outermost segment, then sorted and clipped at 0. For Chronos-Bolt the levels 0.01,
  0.025, 0.05, 0.95, 0.975 and 0.99 are therefore extrapolated; for Chronos-2 only 0.025 and 0.975 are
  interpolated. Context is the SKU's full history at the origin.
- *Expected impact:* Chronos-Bolt's uncalibrated (`none`) 90/95/98 % coverage reflects the extrapolation rule as
  much as the model. The calibrated variants adjust every level. The uncalibrated miss that H2 reports for
  `chronos2` uses native endpoints for the 80 % and 98 % intervals and interpolated ones for 95 %.

### 2026-12-07: calibration residuals normalised by SKU scale (before the full experiment runs)

The full runs on Kaggle had not started. The local smoke runs under `experiments/runs/` (30 to 100 SKUs) used the
earlier, unnormalised calibration and are superseded.

**D12. Conformal offsets on residuals normalised by the SKU's scale (§4, §6).**

- *Frozen text:* `global` and `mondrian` are "per-level split conformal" pooled over all SKUs and horizons or per
  class × horizon bin; point models get "empirical residual quantiles per calibration bin".
- *Implemented (`ml.calibration`):* the residual of each row is divided by the SKU's scale at that row's origin,
  the §5 metric scale (mean absolute one-step naive error before the origin; a missing or zero scale counts as
  1). The conformal quantile of these normalised residuals is taken per bin as in D5, and a forecast's offset is
  that quantile multiplied by the SKU's scale at the forecast origin (normalised conformal prediction, Lei et al.,
  2018, §5.2). Bins, ranks, fallbacks and the `tracking` update are unchanged (the tracking step uses the bin's
  mean absolute normalised residual).
- *Reason:* the bins say nothing about volume. Offsets in demand units gave a SKU selling a few units a week the
  residual quantiles of SKUs selling hundreds in the same bin, and the reverse. On synthetic panels (moving
  average, `mondrian`, R = 1, target 0.95) this made order-up-to levels of low-volume lumpy SKUs 10 to 18 times
  the level implied by the data-generating process and those of high-volume lumpy SKUs about 0.5 to 0.75 times
  it, while pooled coverage stayed near nominal. Per volume group, held-out 80 % coverage ranged from 0.06 to 0.98
  and 95 % coverage from 0.59 to 1.00. With normalised residuals the same panels gave 0.73 to 0.81 and 0.88 to
  0.98. The median ratio was 0.93 to 0.94 for both lumpy groups when the lumpy class bins were large enough, and
  0.6 to 0.7 when they fell back to the horizon bin, which pools classes.
- *Expected impact:* changes every calibrated quantile, and through them H1, H2, the variant choice and the
  decision replay. Coverage is still marginal over a bin, not per SKU.

### 2026-12-07: copula autocorrelation shrinkage fixed in the experiment configuration (before the full runs)

The full runs on Kaggle had not started. This entry closes D7, which was left open until the experiment
configuration was fixed.

**D13. Shrunk lag-1 autocorrelation in the copula (§7), closes D7.**

- *Frozen text:* "Gaussian copula with the SKU's lag-1 autocorrelation before the origin".
- *Implemented:* `experiments/config/full.json` sets `decisions.autocorrelation_shrinkage` to 10.0, the library
  default. The decision replay (`experiments.pipeline.decisions`) and the operations check
  (`experiments.pipeline.ops`) pass it to `ml.paths.lag1_autocorrelation`, so the copula uses the sample lag-1
  autocorrelation before the origin multiplied by k / (k + 10), where k is the number of weeks with positive
  demand. The pre-registered run therefore deviates from §7 as D7 describes. Every run with a non-zero shrinkage
  lists the method deviation `copula_autocorrelation_shrinkage` in its manifest
  (`experiments.pipeline.deviations.config_deviations`), and the report renders it with the other deviations.
- *Reason:* the sample estimate is noisy and biased for series with few sales; for intermittent and lumpy SKUs
  the plain estimate can rest on a handful of non-zero weeks.
- *Expected impact:* ρ is pulled towards 0 for intermittent SKUs. Where the true ρ is positive this narrows the
  multi-week protection-demand distributions and lowers order-up-to levels at high service targets, which
  feeds the decision replay and H1. The effect is small for smooth SKUs with many positive weeks.

### 2026-12-07: robust calibration scale, selection window and configuration clarifications (before the full runs)

No full run had completed. A local full run started earlier the same day was stopped during its forecast stage,
before any calibration, scoring or analysis, and its outputs were discarded: the library was changed while it
ran, so its stage records could not be tied to one code version. The entries below were written before the
full run that the results report.

**D14. Winsorised normalising scale for conformal residuals (§6); refines D12.**

- *Frozen text:* per-level split conformal offsets (see D12 for the normalisation itself).
- *Implemented (`ml.calibration.normalising_scale`, the `cal_scale` column of a Scored frame):* residuals are
  divided by the mean absolute one-step naive error over the weeks up to the origin, with each step winsorised at
  3 times the median of the SKU's non-zero steps. D12 used the unwinsorised §5 metric scale; the scaled metrics
  still use it, unchanged.
- *Reason:* every calibrated offset of a SKU is multiplied by its scale. One wholesale-sized week enters the
  unwinsorised mean twice and never leaves it, so a single historical spike multiplied that SKU's upper
  quantiles and order-up-to level. `experiments/studies/calibration_scale.py` (results in
  `experiments/studies/results/calibration_scale.csv`) compares five scales on synthetic lumpy SKUs with known
  demand. Every scale kept pooled backtest coverage near nominal (80 % quantile: 0.810 to 0.825; 95 %: 0.948 to
0.957; 99 %: 0.987 to 0.990). With log-normal
  sizes (sigma 1.6) and one 50x spike in every sixth SKU, the ratio of the order-up-to level to its true value
  had median 1.55, 90th percentile 3.35 and maximum 11.55 under the unwinsorised scale, against 1.40, 2.45 and
  4.87 under the winsorised one; trailing 52-week windows were worse than the whole history, and trimming the top
  2 % of steps under-ordered more at the low end (10th percentile 0.70 against 0.81).
- *Expected impact:* lowers the calibrated upper quantiles and order-up-to levels of SKUs with isolated large
  weeks; changes H1, H2, the variant choice and the decision replay. Conservative over-ordering remains on these
  synthetic panels (median ratio about 1.1 to 1.4), so it is not an unbiased per-SKU estimate.

**D15. Choices use only target weeks before the confirmation window (§3).**

- *Frozen text:* development origins 9–20 are used for every choice; confirmation origins 21–24 are "touched
  once, after all choices are fixed".
- *Implemented:* the calibration variant (§6) and the champions are chosen on development rows whose target week
  is at or before the first confirmation origin, 2011-09-12 (`experiments.pipeline.calibration.selection_rows`,
  `CalendarConfig.selection_cutoff`). Development-period metrics are still reported over all development rows.
- *Reason:* development origins forecast 8 weeks ahead, so the last ones score target weeks up to 2011-10-31,
  which includes 7 of the 11 target weeks that the confirmation origins score. Choosing on those rows would let
  the choices see confirmation actuals, which the frozen text rules out. The in-app backtest applies the same rule
  (`services/backtests.selection_rows`).
- *Expected impact:* the choices rest on fewer rows from the last development origins (origin 20 contributes only
  its first week), so they are noisier but no longer optimistic for H2 and H3 in the confirmation window.

**D16. LightGBM uses 4 threads (§4.1); supersedes D4 item 10.**

- *Frozen text (D4 item 10):* `seed = 20261207`, `deterministic = true`, `num_threads = 1`.
- *Implemented:* `experiments/config/full.json` sets `num_threads = 4` for both LightGBM arms; seed and
  `deterministic` are unchanged.
- *Reason:* running time. LightGBM's deterministic mode gives identical models for the same data, parameters and
  thread count; results are reproducible with 4 threads, not across thread counts.
- *Expected impact:* none on the method. Forecasts can differ in the last digits from a single-threaded fit.

**D17. Clarifications of choices the frozen text leaves open (also listed in every run manifest).**

- *A/A arms (§8, H4):* the second, equally good arm is LightGBM refit with seed 20261208; arms are swapped per
  SKU at random in each replay. Losses are per-origin SKU SQL averaged over horizons under the selected variant.
- *Champion (§3, §8):* the ladder model with the lowest mean SQL on the D15 rows under the selected variant,
  per tenant for the decision replay and H2; H3's "best model" is the champion pooled over tenants.
- *Variant pooling (§6):* one variant for all models and tenants, by the equal-weight average over ladder models
  of mean |coverage − nominal| over the four intervals; ties by the same average of SQL.
- *Unit cost window (§2.3):* "median unit price before the first origin" is the median line unit price over
  order lines in weeks up to and including the first origin week.
- *Added analyses (§9):* Diebold-Mariano tests with the Harvey-Leybourne-Newbold correction per horizon, and a
  lineage replay of the gate that applies looks k = 1, 2, … on growing windows and reports the share of replays
  promoted at any look. Both are supplementary and reported separately for development and confirmation.

**D18. H5 rollback latency is not evaluated (§8, H5).**

- *Frozen text:* H5 includes "automatic rollback completes within 60 seconds of a coverage breach".
- *Implemented:* nothing measures this latency. The product evaluates the breach rule only inside a weekly-cycle
  job (`services/cycles.py`) and rolls back in the same transaction, so the delay from a breach to its rollback
  is set by when the next cycle runs, not by the worker. The product tests check that a breach rolls the
  champion back and queues the notices; the offline `ops` stage records the part as `not_evaluated_here`.
- *Reason:* an earlier draft of the pipeline said the platform test-suite measured it; it did not.
- *Expected impact:* H5 is reported on its ingest-fault and weekly-cycle parts only.
