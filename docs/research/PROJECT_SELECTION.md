# Project selection

How Stockwright was chosen over ten other candidate products. The underlying research reports are in this folder:

- [01_role_expectations.md](01_role_expectations.md): what hiring teams expect from AI engineers and data scientists in 2026;
- [02_ml_trends.md](02_ml_trends.md): applied and production ML trends, with benchmark evidence;
- [03_market_landscape.md](03_market_landscape.md): commercial SaaS landscape and market gaps across nine domains;
- [04_datasets_and_licenses.md](04_datasets_and_licenses.md): open datasets, with licences checked at the source;
- [05_compute_feasibility.md](05_compute_feasibility.md): what runs on a 16 GB laptop with no CUDA GPU.

Each report labels its claims as verified (from a primary source), secondary or unverified, and lists its sources.

## Method

1. Five research sweeps (roles, ML trends, market, datasets, compute) were run in parallel.
2. Two independent ideation passes produced 16 concepts. One started from portfolio and skill gaps, the other from
   documented customer pain.
3. The concepts were merged into 11 distinct candidates. Each got a full assessment: problem, customers,
   alternatives, differentiation, data and licence, feasibility, ML requirements, infrastructure, cost, security,
   measurable outcomes, risks.
4. Three independent judges scored every candidate from 0 to 10 per criterion: an engineering manager, a staff ML
   research engineer, and a startup founder/product lead.
5. Weighted totals used: relevance to target roles 20 %, ML depth 20 %, software-engineering depth 15 %,
   commercial usefulness 15 %, originality 10 %, data-science and experimentation opportunity 10 %,
   feasibility 5 %, quality of demonstrable results 5 %.

## Decision matrix

Per-criterion scores are averages of the three judges. Totals are on a 0–100 scale.

| Rank | Candidate | Roles | ML | SWE | Commercial | Originality | DS | Feasibility | Results | **Total** | Judges |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **Probabilistic replenishment with proof-before-purchase** (this project) | 8.33 | 9.00 | 7.00 | 8.00 | 5.67 | 9.00 | 4.67 | 6.00 | **77.2** | 76.5 / 76.5 / 78.5 |
| 2 | Search-relevance regression testing with a calibrated LLM judge | 8.00 | 8.00 | 7.67 | 5.33 | 7.00 | 8.00 | 6.00 | 7.67 | 73.3 | 75.0 / 73.0 / 72.0 |
| 3 | Live-scored probabilistic electricity-load forecasting with a full MLOps lifecycle | 8.67 | 7.33 | 8.33 | 4.67 | 5.33 | 8.00 | 7.33 | 8.33 | 72.7 | 75.0 / 71.5 / 71.5 |
| 4 | Label-free performance estimation and retrain decisions for delayed-label models | 8.00 | 8.00 | 7.33 | 6.00 | 6.33 | 8.00 | 5.67 | 6.67 | 72.5 | 72.0 / 73.5 / 72.0 |
| 5 | Carbon-intensity forecasting and deadline-aware load shifting | 7.00 | 8.00 | 6.67 | 4.67 | 7.33 | 8.00 | 6.00 | 5.67 | 68.2 | 71.0 / 67.5 / 66.0 |
| 6 | Uplift-based retention decisioning with built-in experimentation | 7.00 | 7.67 | 5.67 | 6.00 | 6.00 | 9.00 | 4.33 | 4.00 | 66.0 | 65.5 / 67.0 / 65.5 |
| 7 | Validity audits for ML benchmark task bundles | 7.00 | 6.00 | 7.33 | 3.00 | 7.33 | 6.33 | 6.00 | 5.33 | 60.8 | 59.5 / 63.5 / 59.5 |
| 8 | Survival-based drive-failure risk and budgeted swap planning | 6.67 | 7.67 | 6.00 | 3.33 | 4.00 | 7.67 | 5.00 | 7.67 | 60.7 | 62.0 / 65.0 / 55.0 |
| 9 | Alert-budgeted anomaly triage and root cause for metrics | 6.00 | 6.00 | 6.67 | 4.67 | 3.67 | 7.00 | 8.33 | 6.00 | 58.8 | 60.0 / 60.5 / 56.0 |
| 10 | Support-intent triage with an error-rate contract | 6.33 | 6.33 | 6.67 | 4.00 | 3.33 | 6.33 | 8.67 | 6.33 | 58.5 | 62.5 / 56.5 / 56.5 |
| 11 | Statistical audits of LLM and agent benchmarks | 6.67 | 7.00 | 6.33 | 2.67 | 7.33 | 6.67 | 2.00 | 4.00 | 57.8 | 58.5 / 61.0 / 54.0 |

**Sensitivity.** The winner keeps first place when feasibility is raised to 15 % or commercial weight is cut to
5 %. It drops to third under equal weights or with commercial weight set to zero. Its lead comes from commercial
relevance and ML/DS depth. Its weak criteria are feasibility and demonstrable results, and the scope decisions
below target those.

## Why this candidate

- **Versus search-relevance testing (2nd).** That candidate gives a strong LLM-evaluation story but a niche buyer
  that already has free tools. Its core depends on a local LLM judge's throughput on a 16 GB machine. The winner's
  core models are measured fast on the same hardware.
- **Versus electricity-load forecasting (3rd).** That candidate has the most complete MLOps lifecycle, but its
  evaluation has validity threats that cannot be fixed: no free archive of historical weather *forecasts* exists,
  so observed weather would leak the future. The publication times of the operator forecast are also unverified.
  Its lifecycle (registry, statistical promotion gate, A/A test of the gate, data contracts, automatic rollback)
  does not depend on the domain, so it was **grafted onto the winner**.
- **Versus label-free performance estimation (4th).** Its drift evidence would come mostly from injected shifts,
  and it competes with strong open-source tools. Its core idea, scoring the monitor against ground truth once
  actuals arrive, was **grafted in** as post-go-live coverage monitoring.

## Scope decisions that came out of the judges' concerns

- **Pre-registration.** Origins, metrics, hypotheses and the SKU filter were committed before any model was fit
  ([`PREREGISTRATION.md`](../experiments/PREREGISTRATION.md)). A loss to a baseline is reported as a finding.
- **Simulated inputs.** Costs, lead times and tenancy are simulated and labelled so everywhere. Comparisons are
  made at matched inventory, so the conclusions do not hinge on an assumed cost ratio.
- **No LLM.** There is no chatbot and no generated narrative. The AI-engineering signal comes from evaluation as a
  CI gate, a statistically validated promotion gate, and model serving under latency and memory budgets.
- **No connectors.** A CSV template and an ingest API instead ([ADR-0007](../adr/0007-csv-and-api-ingest.md)).

## Name

The working name of the selected candidate collided with an existing Shopify restock-planning app, and with a
retail image-recognition company. The product was renamed Stockwright before any public artifact was created.
