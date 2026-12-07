# Data card: UCI Online Retail II

Stockwright uses one public dataset: for the offline experiments
([PREREGISTRATION](../experiments/PREREGISTRATION.md)) and, as a small cut, for the in-app demo tenant. This card
says what the dataset is and is not, how it is cleaned, what it is biased towards, how personal data in it is
handled, and how the demo sample was derived. Merchant data uploaded to the product is not covered here; its
storage and retention are described in [ARCHITECTURE §4.2](../architecture/ARCHITECTURE.md#42-tenant-tables-rls)
and §8.

## Source, licence and citation

| | |
|---|---|
| Dataset | Online Retail II, UCI Machine Learning Repository |
| Creator | Daqing Chen |
| DOI | [10.24432/C5CG6D](https://doi.org/10.24432/C5CG6D) |
| Licence | Creative Commons Attribution 4.0 International (CC BY 4.0) |
| Citation | Chen, D. (2012). *Online Retail II* [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5CG6D |
| Integrity | the downloaded archive and workbook are pinned by SHA-256 in `experiments/fetch_data.py` |

CC BY 4.0 allows commercial use and redistribution of adapted material with attribution and an indication of
changes. The demo files are adapted (cleaned and subset, as described below), and the attribution travels with
them in `src/stockwright/app/demo/README.md`. The licence review of the candidate datasets is in
[docs/research/04_datasets_and_licenses.md](../research/04_datasets_and_licenses.md).

## What it is

- Invoice lines of a single UK-based online retailer that mainly sells all-occasion giftware; many of its
  customers are wholesalers.
- 1,067,371 rows, invoice dates from 2009-12-01 07:45 to 2011-12-09 12:50.
- Eight columns, as written by `experiments/fetch_data.py`: `invoice`, `stock_code`, `description`, `quantity`,
  `invoice_date`, `price`, `customer_id`, `country`.
- Cancellations are invoices starting with `C` and carry negative quantities. Non-product lines (postage,
  fees, manual adjustments, bad-debt entries) share the same table.

## What it is not

- **Not demand.** It records sales. When an item was out of stock, lost sales are invisible, so weekly sales
  are a censored view of demand. There are no stock levels or stockout flags.
- **Not a cost or supply dataset.** There are no unit costs, margins, lead times, pack sizes or minimum order
  quantities. Wherever Stockwright needs them (experiments and demo), they are simulated and labelled as
  simulated (PREREGISTRATION §2.3; the demo product file below).
- **Not multi-tenant.** It comes from one retailer. The experiments split its SKUs into three synthetic tenants
  by a hash of the stock code (PREREGISTRATION §2.3); they are not independent businesses.
- **Not current.** It ends in December 2011, years before the COVID-19 pandemic and the shifts in online retail
  that followed. Nothing here says how the models behave under such shocks.
- **Not a promotions, pricing or marketing dataset.** Prices vary, but there are no promotion flags or
  marketing calendars.

## Cleaning rules

The experiments apply the pre-registered rules of [PREREGISTRATION §2.1](../experiments/PREREGISTRATION.md#21-cleaning-rules-applied-in-this-order-each-rules-row-count-is-reported),
implemented by `stockwright.ml.data.cleaning.clean_online_retail` and reported rule by rule:

1. Drop invoices whose number starts with a letter other than `C`.
2. Drop lines whose stock code is not a product code (`^\d{5}[A-Za-z]{0,2}$`).
3. Drop exact duplicate lines.
4. Match each cancellation with a customer id to one earlier sale (same customer, stock code and absolute
   quantity, at most 30 days earlier, the most recent one) and remove that sale; unmatched cancellations are
   treated as returns. All cancellation lines are then dropped.
5. Drop lines with quantity ≤ 0 or price ≤ 0.
6. Weekly demand is the sum of quantity per stock code per ISO week (Monday start). Large wholesale lines are
   kept and only flagged.
7. Drop the partial first and last weeks; the two weeks without any row (Christmas closures) stay as zero-demand
   weeks with a known-in-advance closure flag.
8. Each SKU's series runs from its first sale to the panel end, zero-filled.

The SKU filter (PREREGISTRATION §2.2) then keeps SKUs with at least 52 weeks of history and 12 weeks with sales
before the first origin, 2011-04-25. Where the implementation reads the frozen text differently, the reading is
recorded in the PREREGISTRATION [Deviations](../experiments/PREREGISTRATION.md#deviations) (D1 for the
filtered SKU count, D9 for cut-off and cleaning conventions).

Merchant uploads in the product go through a separate, hand-written contract with the same cancellation matching
(`ml.data.contracts`; [ADR-0009](../adr/0009-hand-written-data-contracts.md), ARCHITECTURE §3.3): rows are
accepted, flagged or quarantined with a reason code; nothing is silently repaired.

## Known biases and threats to validity

- **One retailer, one sector, one country's calendar.** UK-based online giftware with strong pre-Christmas
  seasonality. Results may not transfer to groceries, fashion, perishables or brick-and-mortar shops.
- **Wholesale customers.** Many buyers are businesses, so line quantities are lumpy, and single large orders
  dominate some SKUs. Most filtered SKUs are lumpy or erratic in the Syntetos-Boylan sense (PREREGISTRATION §2.2,
  D1), which favours methods built for intermittent demand.
- **Two Christmas seasons only (2009–2011).** Seasonal models see at most two cycles; the confirmation window of
  the experiments ends before the Christmas peak (PREREGISTRATION §10).
- **Censored demand.** Stockouts look like low demand (see "What it is not"). Forecasts learn sales, not demand,
  and so can understate what customers wanted.
- **Cancellations.** Matching needs a customer id; cancellations without one cannot remove their sale, so
  some cancelled sales remain as demand.
- **Possible pretraining contamination.** The dataset is public and old enough to be in foundation-model
  pretraining corpora, which would favour the Chronos models in zero-shot comparisons; this cannot be verified
  here (PREREGISTRATION §10).
- **No COVID-19 or later period**, so no evidence about behaviour under abrupt demand shocks.

## Privacy

- The dataset contains no names, addresses or contact details. `customer_id` is a numeric identifier assigned
  by the retailer; `country` is the customer's country.
- **Experiments:** `customer_id` is used for cancellation matching (rule 4) and, rendered as a CSV column, in the
  simulated uploads of the ingest fault study (`experiments/pipeline/ops.py`). Cleaning drops `country` and
  `description` from the order lines. Weekly demand, the unit of every model and metric, contains no customer
  field.
- **Demo sample:** customer ids are dropped after cancellation matching (`build_sample.py`); the bundled files
  contain no customer or country column.
- **Product:** when a merchant's upload carries a `customer_id`, the database stores only a keyed reference
  (`order_lines.customer_ref`: HMAC-SHA256 under a key derived from `SECRET_ENCRYPTION_KEY`, truncated to 32 hex
  characters; `services/panel.customer_ref`). The raw upload file keeps the column as uploaded until the
  retention rule `RETENTION_RAW_UPLOAD_DAYS` deletes stored upload content (ARCHITECTURE §6 and §8).

## Demo sample

`stockwright seed-demo` loads a small cut of the cleaned data into a demo organisation
(`src/stockwright/app/demo/`). It was produced by `python -m stockwright.app.demo.build_sample --source
data/interim/online_retail_ii.parquet`, which is deterministic (the output is byte-identical on re-runs):

1. Clean the full extract with the rules above; drop customer ids.
2. Build the weekly panel; keep SKUs that pass the pre-registered filter at 2011-04-25 and have 60 to 240 order
   lines (so the file stays small).
3. Order the candidates by the SHA-256 of the stock code and take up to 10 smooth, 15 erratic, 10 intermittent
   and 15 lumpy SKUs (classes at the cut-off). Only 2 smooth SKUs meet the size bound.
4. Write the chosen SKUs' order lines (`order_id, sku, ordered_at, quantity, unit_price`) and a product file.

| | Value |
|---|---|
| Order lines | 6,056 |
| Orders (distinct `order_id`) | 4,459 |
| SKUs | 42: lumpy 15, erratic 15, intermittent 10, smooth 2 (classes at 2011-04-25) |
| Order dates | 2009-12-07 11:20 to 2011-12-04 15:35 |
| Weekly panel | 104 weeks, 2009-12-07 to 2011-11-28 |
| Product file | 42 rows: `sku, description, unit_cost, unit_price, moq, case_pack, lead_time_mean_weeks, lead_time_cv` |

Simulated product values (labelled as simulated in the product): `unit_cost` = 0.6 × the SKU's median selling
price before 2011-04-25 and `unit_price` = that median; `case_pack` = the most common line quantity when it is
6, 12 or 24, otherwise 1 (37 SKUs have 1, 3 have 12, 2 have 24); `moq` = 1; lead time mean 2.5 weeks with CV 0.4
for every SKU. Inventory snapshots of a demo organisation are synthetic (on-hand minus the week's demand plus
approved demo orders that have arrived).

## Sources of the figures in this card

Every number above comes from the repository or from these commands, run on 2026-12-07 from the repository root:

- Row count, column names and invoice-date range, read from the Parquet footer only (no data pages):
  `.venv/bin/python -c "import pyarrow.parquet as pq; f = pq.ParquetFile('data/interim/online_retail_ii.parquet'); print(f.metadata.num_rows, f.schema_arrow.names)"`
  and the per-row-group `statistics.min` / `statistics.max` of the `invoice_date` column
  → `1067371`, the eight column names, `2009-12-01 07:45:00` to `2011-12-09 12:50:00`.
- Demo sample counts and dates: `pandas.read_csv` of `src/stockwright/app/demo/data/online_retail_ii_sample.csv.gz`
  → 6,056 lines, 42 SKUs, 4,459 orders, `2009-12-07T11:20:00` to `2011-12-04T15:35:00`; of
  `online_retail_ii_products.csv` → 42 rows, `case_pack` counts `{1: 37, 12: 3, 24: 2}`, lead time `2.5` / `0.4`.
- Demo classes and panel: `to_weekly` (panel end 2011-11-28, closures 2009-12-28 and 2010-12-27) and
  `classify(…, 2011-04-25)` (`stockwright.ml.data.weekly.to_weekly`, `stockwright.ml.data.classify.classify`;
  neither is re-exported by the `stockwright.ml.data` package) on the sample → lumpy 15, erratic 15,
  intermittent 10, smooth 2; 104 weeks from 2009-12-07 to 2011-11-28.
- Cleaning rules, cut-offs, the SKU filter and thresholds: PREREGISTRATION §2 and `stockwright.ml.data`; demo
  derivation parameters: `src/stockwright/app/demo/build_sample.py`.
