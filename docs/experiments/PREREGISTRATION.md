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

None yet.
