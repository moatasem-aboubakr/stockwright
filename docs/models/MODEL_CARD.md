# Model card: Stockwright demand forecasts and order proposals

Stockwright does not ship one fixed model. Each organisation (tenant) gets its own **champion**: a forecasting
family chosen from a fixed ladder on that tenant's own history, wrapped in a conformal calibration layer, then
turned into replenishment proposals by a decision layer. This card describes that system, how it is evaluated,
what is known about its performance, and how it is monitored and rolled back.

> **Results:** the pre-registered experiment ran in full on 2026-12-07 (run `full-c9dffc8`, every stage at commit
> `c9dffc8` with a clean tree, 2,739 SKUs, 24 origins, 10 models). Its curated report, manifest and figures are
> in [docs/experiments/results/full-c9dffc8](../experiments/results/full-c9dffc8/README.md) and summarised under
> [Results](#results). Forecast accuracy met its target; calibration of the 80 % interval, the stock replay
> against the N-weeks rule and the promotion gate's false-promotion rate did not.

## Model details

| | |
|---|---|
| Task | probabilistic forecast of weekly unit sales per SKU, horizons 1–8 weeks; then an order-up-to decision per SKU |
| Output quantiles | 15 levels: 0.01, 0.025, 0.05, 0.1, 0.2, …, 0.9, 0.95, 0.975, 0.99 (`ml/constants.py`) |
| Model ladder ([ADR-0004](../adr/0004-model-ladder.md)) | `naive`, `seasonal_naive` (lag 52), `moving_average` (8 weeks), `croston_sba`, `tsb`, `ets` (non-seasonal AutoETS), `lightgbm` (global quantile model per tenant, one booster per level), and optionally `chronos2` (zero-shot, when weights are configured; the offline experiments also run `chronos_bolt_small`) |
| Calibration ([ADR-0005](../adr/0005-conformal-calibration-layer.md)) | split-conformal offsets per quantile level on residuals normalised by each SKU's scale (mean absolute one-step naive error, each step winsorised at 3x the SKU's median non-zero step) and rescaled per SKU, binned by Syntetos-Boylan class × horizon (`mondrian`), from residuals of the last 8 earlier origins whose targets were observed; small bins fall back to coarser ones. Point models get their whole distribution from this layer |
| Decision layer | periodic review (R, S): S is a quantile of demand over the protection interval (review period + lead time), estimated by Monte Carlo from sample paths (Gaussian AR(1) copula across horizons) and a discretised-gamma lead time; whole units, MOQ, case packs and a budget cap (ARCHITECTURE §3.8) |
| Training | per tenant only; never across tenants. Foundation models are not fine-tuned |
| Artifacts | content-addressed, verified on load; only JSON, LightGBM text and Parquet ([ADR-0008](../adr/0008-safe-artifacts.md)) |
| Code | `src/stockwright/ml/` (library, shared by product and experiments), `src/stockwright/app/services/` (backtest, registry, forecasting, orders, monitoring) |

## Intended use

- **Users:** small retailers with up to a few thousand SKUs and one to two years of order history, who today
  reorder with a rule such as "cover N weeks of recent average sales".
- **Use:** weekly forecasts with honest uncertainty, and **draft** order proposals that a person reviews,
  edits outside the product if needed, and approves. The product never places orders: an admin approves a
  proposal and exports a CSV.
- **Proof before use:** a merchant first runs a backtest on their own history, which compares the families
  with the merchant's N-weeks rule at matched inventory, before relying on any proposal.

**Out of scope:** automatic ordering without human approval; relying on forecasts for SKUs with little history
(backtests exclude SKUs with fewer than 13 weeks of history or fewer than 3 weeks with sales by default,
`BACKTEST_MIN_HISTORY_WEEKS`, `BACKTEST_MIN_NONZERO_WEEKS`, so such SKUs have no backtest evidence); daily or
intraday decisions, perishables with shelf-life constraints, and new-product launches without history;
decisions about people (the system forecasts products, not customers).

## Inputs and outputs

- **Inputs:** weekly demand per SKU built from uploaded order lines (sum of quantity per ISO week, known closure
  weeks flagged), the mean weekly price (a LightGBM feature, relative to the SKU's 26-week median; the future
  price is never used), the SKU's demand class at the origin, and for decisions: product settings (unit cost,
  price, MOQ, case pack, lead time), the latest inventory snapshot and the organisation's supply settings
  (review period, target service level, holding cost rate, budget cap). Uploads pass the ingest contract first
  (ARCHITECTURE §3.3): bad rows are quarantined with a reason, never silently repaired.
- **Outputs:** per SKU and horizon, the 15 calibrated quantiles (stored in `forecast_values`) and fan charts;
  per proposal line: order quantity, order-up-to level, inventory position, expected fill rate and expected cost.

## Evaluation

Two protocols use the same library code:

1. **Offline, pre-registered** ([PREREGISTRATION](../experiments/PREREGISTRATION.md), frozen before any model
   was fit): Online Retail II ([DATA_CARD](../data/DATA_CARD.md)), three synthetic tenants, 24 weekly origins
   split into calibration warm-up, development (every choice) and confirmation (headline numbers, touched once);
   primary metric scaled quantile loss (SQL) over levels 0.1–0.9; coverage of the 80/90/95/98 % intervals; the
   decision replay against the N-weeks rule at matched inventory; A/A replays and power of the promotion gate;
   injected ingest faults. Hypotheses H1–H5 are stated in advance and reported whatever the outcome. Deviations
   from the frozen text are listed in its
   [Deviations](../experiments/PREREGISTRATION.md#deviations) section.
   **Results:** [below](#results) and in the
   [published report](../experiments/results/full-c9dffc8/README.md).
2. **In-app backtest per tenant** ([ARCHITECTURE §5.2](../architecture/ARCHITECTURE.md#52-product-rules-backtest-promotion-monitoring)):
   warm-up, selection and held-out evaluation windows of weekly origins; the family is chosen on the selection
   window, and every reported figure and the gate's evidence come from the evaluation window only. Intervals are
   bootstraps over SKUs (SQL, skill, fill rate, inventory, loss and pooled coverage); SKUs are resampled whole
   because one SKU's origins and overlapping horizons are dependent, so a binomial interval over SKU x origin x
   horizon rows would be several times too narrow. Pooled coverage can hide per-SKU miscalibration, so the
   per-class breakdown is reported next to it. Money and lead-time figures the merchant did not supply are
   simulated and labelled as such.

## Results

Confirmation origins (the last four, touched once after every choice was fixed); 2,739 SKUs in three synthetic
tenants; calibration variant `global` (chosen on the selection window); intervals are 95 % bootstraps over SKUs.
Every figure is from the published run.

| Hypothesis (PREREGISTRATION §8) | Outcome | Evidence |
|---|---|---|
| H3: the best model beats seasonal naive on SQL | **met** | Chronos-2: mean per-SKU SQL difference −0.623 [−0.665, −0.582]; fev skill score 0.766 (1 − geometric mean of per-SKU SQL ratios); lower error on 90.0 % of SKUs. LightGBM: −0.593 [−0.635, −0.552], skill 0.793. Chronos-2 and LightGBM do not differ (Wilcoxon-Holm p = 0.246) |
| H2: the champion's 80 % and 95 % intervals cover within ±3 pp | **not met** | 80 %: 0.874 [0.867, 0.880] (over-covers by 7.4 pp); 95 %: 0.969 [0.965, 0.972] (within) |
| H1: at the N = 4 rule's average stock, the calibrated policy fills more demand | **not met** | fill-rate difference, per tenant: −0.008 [−0.019, 0.004], +0.016 [−0.003, 0.038], +0.012 [−0.008, 0.032] |
| H4: the gate promotes an equal challenger at most 5 % of the time | **not met** | A/A promotions at look 1: 25/500, 72/500, 37/500 per tenant and 75/500 pooled (15.0 %); across a lineage of looks 0.2 % to 1.0 %; power 82 % to 100 % at a 5 % improvement |
| H5: injected ingest faults are caught | **met** (ingest part) | 100 % of 100 fault trials across five fault types; rollback latency not measured (D18) |

What the results mean for the product:

- **Forecasts are strong.** Against seasonal naive, Chronos-2 and LightGBM have fev skill scores of 0.77 and
  0.79, and their mean SQL is 48 % and 46 % lower (0.669 and 0.699 against 1.292). LightGBM, which the in-app
  ladder runs, is statistically tied with Chronos-2 here.
- **Intervals are conservative at 80 %.** The pooled `global` calibration follows LightGBM's own wide 80 %
  intervals (0.883 uncalibrated). Over-coverage means more stock than the target needs, not stockouts.
- **The stock replay finds no clear gain over a 4-week rule at the same stock.** The policy is not worse, but on
  this data the product's "proof before purchase" would honestly tell a merchant that the difference cannot be
  told apart from zero, as the demo tenant's report does.
- **The gate is oversized at a single look.** A/A replays swap arms per SKU, and persistent per-SKU differences
  between two LightGBM seeds plus autocorrelation beyond the block length inflate the rate. Promotions also need
  an admin's approval, but the gate's size must be fixed (larger blocks or a SKU-clustered bootstrap) before its
  p-values can be read at face value (README, Limitations).

## Calibration

The conformal layer gives finite-sample coverage only under exchangeability, which weekly demand does not have
(trend, seasonality, shared shocks). Coverage is therefore **measured, not assumed**: in every backtest, and
after go-live in monitoring, where a breach triggers rollback. Small bins borrow residuals from coarser bins, so
rare classes are calibrated with pooled residuals. Residuals are divided by each SKU's scale before pooling and
offsets are multiplied back by it, so a bin that mixes slow and fast sellers does not hand one the other's spread.
Coverage is still marginal over the bin, not per SKU: backtest coverage and monitoring are pooled and do not
report coverage per volume band.

The scale is the SKU's mean absolute week-to-week change, with each change capped at 3 times its median non-zero
change. Without the cap one wholesale-sized week counts twice in the mean and never leaves it, and since every
offset is multiplied by the scale, a single historical spike multiplied that SKU's upper quantiles and its order
quantity. [`experiments/studies/calibration_scale.py`](../../experiments/studies/calibration_scale.py) compares
five scales on 60 synthetic lumpy SKUs whose true demand is known (moving-average forecasts, `mondrian`, 95 %
service target); its raw output is
[`calibration_scale.csv`](../../experiments/studies/results/calibration_scale.csv). Every scale kept pooled
coverage near nominal (80 % quantile 0.810–0.825, 95 % 0.948–0.957, 99 % 0.987–0.990). The order-up-to level
divided by its true value, with heavy-tailed sizes and a 50x spike in every sixth SKU:

| Scale | Median | 90th percentile | Worst SKU |
|---|---|---|---|
| Unwinsorised mean change (the metric scale) | 1.55 | 3.35 | 11.55 |
| Trailing 52 weeks, mean | 1.66 | 4.70 | 10.43 |
| **Whole history, capped at 3x median (used)** | **1.40** | **2.45** | **4.87** |
| Trailing 52 weeks, capped at 3x median | 1.55 | 3.58 | 5.16 |
| Whole history, top 2 % trimmed | 1.33 | 2.51 | 5.31 |

Even with the cap, these panels over-order: the median ratio is 1.1 to 1.4 across the study's scenarios. That
conservative bias comes from pooling heterogeneous SKUs in one bin and from the multi-week aggregation, and it
is not corrected; on real data it is measured by the decision replay, not assumed away.

## Promotion, monitoring and rollback

- **Promotion gate** ([ADR-0006](../adr/0006-promotion-gate.md), [ADR-0013](../adr/0013-studentised-block-bootstrap-gate.md)):
  a candidate replaces the champion only if a one-sided studentised moving-block bootstrap on the per-origin
  difference in SKU-mean SQL rejects "not better" at `GATE_ALPHA · 2^-k` for the k-th look (defaults: α = 0.05,
  block 3, 5,000 resamples). The first champion must beat the seasonal-naive benchmark the same way. An admin
  can preview the gate's verdict (`GET …/models/{id}/gate-preview`, nothing recorded) and must approve the
  promotion (`POST …/promote`); the gate can still refuse it, and an admin cannot override a refusal.
- **Monitoring:** each weekly cycle scores earlier forecasts against the new actuals (80 % and 95 % coverage,
  SQL; known closure weeks excluded). Breach rule: over the last 4 scored weeks, the one-sided 99 %
  Clopper-Pearson upper bound of pooled 80 % coverage below 0.80, with at least 30 SKU-weeks
  (`MONITOR_WINDOW_WEEKS`, `MONITOR_BREACH_ALPHA`, `MONITOR_MIN_OBSERVATIONS`).
- **Rollback:** a breach restores the previous champion automatically, records audit entries shown in
  monitoring, and queues an e-mail to the organisation's owners and admins. Admins can also roll back by hand.
  A rollback never promotes anything.

## Limitations

- **Mixed offline results.** On the one public dataset, accuracy met its target but the policy did not beat the
  N-weeks rule at matched stock, the 80 % intervals over-cover, and the gate's single-look false-promotion rate
  is above its target ([Results](#results)).
- **Sales, not demand.** Training data are sales; stockouts in the history make demand look lower than it was
  (censoring), which biases forecasts and order-up-to levels downwards.
- **One source dataset.** Offline evidence comes from a single UK online giftware retailer, 2009–2011, with
  synthetic tenants and simulated costs and lead times ([DATA_CARD](../data/DATA_CARD.md)).
- **Short evaluation windows.** With the default block of 3 the gate cannot decide with fewer than 6 evaluation
  origins and practically promotes only from 9 on, so young tenants keep their champion (or get none) longer.
- **Dependence the statistics ignore.** The breach rule's Clopper-Pearson bound treats SKU-weeks as independent;
  SKUs share weekly shocks, so the bound overstates precision (a small α limits false alarms; a breach only
  ever rolls back). Split conformal loses its guarantee under temporal dependence.
- **Horizon extrapolation.** When review period plus lead time exceeds the 8-week horizon, missing weeks are
  independent draws from the horizon-8 marginal, and the SKU is flagged `extrapolated`.
- **Expected fill and cost on a proposal** use a one-review-cycle backorder approximation, not a full simulation.
- **Foundation models** are optional; the in-app Chronos path has been tested only as "unavailable" (no weights
  in the test environment).
- **Demo tenants** use synthetic inventory snapshots and simulated costs and lead times.

## Ethical and operational risks

- **Overconfident forecasts cause stockouts.** If the upper quantiles are too low, order-up-to levels are too
  low: lost sales for the merchant and unmet needs for their customers. Mitigations: calibration measured in the
  backtest, live coverage monitoring with automatic rollback, and conservative defaults (target service level in
  the supply settings, quantiles never used uncalibrated).
- **Underconfident forecasts tie up cash.** Too-wide intervals inflate stock, holding cost and waste. The
  backtest shows the inventory each policy needs next to its fill rate, so the trade-off is visible before use.
- **Automation bias.** People may approve proposals without reading them. The product only drafts; an admin
  approves, the creator cannot approve their own proposal while another owner or admin exists, every approval
  and export is audit-logged, and simulated inputs are labelled.
- **Silent data problems.** Unit-scale jumps, shifted dates, duplicated invoices or schema drift could corrupt
  forecasts. The ingest contract quarantines or rejects such rows with reason codes instead of repairing them.
- **Distribution shift.** Abrupt shocks (a pandemic, a new channel, a supplier failure) break the history the
  models learn from. Monitoring detects coverage loss only after several weeks of evidence; merchants should
  override proposals when they know the world has changed.
- **Uneven quality across SKUs.** Intermittent and lumpy SKUs are harder to forecast than smooth ones; metrics
  are reported per demand class so that weaker segments are visible.
- **Privacy.** Forecasts use aggregated weekly demand only; customer identifiers are reduced to keyed hashes in
  the database ([DATA_CARD, Privacy](../data/DATA_CARD.md#privacy)).

## Sources of the figures in this card

- Quantile levels, horizon 8, calibration variant `mondrian`, calibration window 8 and the benchmark families:
  `.venv/bin/python -c "from stockwright.ml import constants as c; from stockwright.app.services import backtests as b; print(c.LEVELS, c.HORIZON, b.CALIBRATION, b.CALIBRATION_WINDOW, b.BENCHMARK, b.FALLBACK_BENCHMARK)"`
  (run 2026-12-07) and `sorted(stockwright.ml.models.MODEL_REGISTRY)` for the ladder.
- Gate, monitoring and backtest defaults (α 0.05, block 3, 5,000 resamples, 4 weeks, α 0.01, 30 SKU-weeks,
  13 and 3 weeks): `Settings.model_fields` defaults in `src/stockwright/app/config.py`, listed with
  `.venv/bin/python -c "from stockwright.app.config import Settings; [print(n, f.default) for n, f in Settings.model_fields.items()]"`.
- Gate thresholds of 6 and 9 evaluation origins: `ml/gate.py` and ADR-0006.
- Calibration-scale study table: `.venv/bin/python -m experiments.studies.calibration_scale
  experiments/studies/results/calibration_scale.csv` (run 2026-12-07; the table is the `sigma = 1.6`,
  `spike = True` rows, ratio columns `s_ratio_median`, `s_ratio_p90`, `s_ratio_max`).
