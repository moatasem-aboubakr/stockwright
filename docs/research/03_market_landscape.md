# R3: Commercial AI/ML SaaS Landscape and Market Gaps (status as of 2026-12-07)

**Scope:** demand/probabilistic forecasting, ML monitoring/observability, time-series anomaly detection, search relevance and ranking, document AI, fraud/risk scoring, churn and uplift modeling, data quality, active learning and labeling.

**Purpose:** pick an AI/ML SaaS portfolio project that is ambitious but feasible. The project should target a real, current gap and not a space that is already crowded or that platforms are absorbing.

---

## 0. Method and confidence notes

- **Sources.** I used web search plus direct fetches of primary pages where it mattered. Fetched pages include AWS docs, Evidently docs, the Great Expectations blog, the NannyML, Fiddler, Arize and Nixtla pricing pages, the WhyLabs GitHub repo, Google's Vertex AI deprecations page, the Shopify Help Center, Stripe's support pages, Lokad's blog, Shopify App Store reviews and Reducto's blog. Other facts come from search-result excerpts of the cited URLs.
- **Search budget.** The session hit its web-search cap before the last few checks. Not checked: the Extend acquisition of Chunkr, StockTrim, Flieber and GMDH Streamline pricing, and TabPFN licensing. These are marked UNVERIFIED or left out.
- **Labels.**
  - **VERIFIED (primary):** confirmed on a vendor or official page.
  - **Secondary:** from news coverage or aggregators.
  - **UNVERIFIED:** sources conflict or are low-quality, or I could not confirm the claim.
- **Pricing.** Aggregator prices (G2, Capterra, SelectHub, Vendr, CostBench and similar) are often stale. Treat them as rough indications of price level, not quotes.

---

## 1. Executive summary: the cross-cutting pattern

Across all nine domains, the same three forces show up in 2024-2026.

1. **Hyperscalers are leaving vertical "AI-as-an-API" products.** AWS closed or shut down several of these:

   | AWS product | What happened | Date |
   |---|---|---|
   | Amazon Forecast | Closed to new customers | 2024-07-29 |
   | Lookout for Metrics | Discontinued | ~2025-10-09/10 |
   | Lookout for Vision | Discontinued | 2025-10-31 |
   | Fraud Detector | Closed to new customers | 2025-11-07 |
   | Lookout for Equipment | Discontinued | 2026-10-07 |

   In each case AWS points customers to do-it-yourself tools (SageMaker Canvas, AutoGluon, SageMaker). Google moved forecasting and anomaly detection into SQL functions in BigQuery (`AI.FORECAST` and `AI.DETECT_ANOMALIES`, both built on TimesFM). The result is that turnkey, opinionated, mid-market-priced products are scarce. The raw model layer is cheap or free.

2. **Independent "classic ML" tooling vendors are consolidating, open-sourcing or pivoting to LLM/agent work:**
   - WhyLabs open-sourced its platform and ended hosted SaaS on 2025-03-09.
   - Evidently Cloud is no longer offered as SaaS.
   - Soda acquired NannyML in June 2025.
   - GX Cloud stopped being publicly available on 2026-06-01, after FICO acquired it.
   - Dynatrace bought Arize for $915M (closed 2026-10-01).
   - Datadog bought Metaplane in April 2025.
   - Glassbox bought Anodot in November 2025.
   - Handshake bought Cleanlab in January 2026.
   - Scale, Snorkel and Labelbox moved toward expert data for frontier labs.

   Monitoring, data quality and labeling for **tabular and time-series ML at small and mid-size companies** are left to open source plus expensive enterprise contracts.

3. **Foundation models have made the model layer cheap.** Chronos-2 (Apache-2.0, Oct 2025) and TimesFM 2.5 (open weights, Sep 2025) offer zero-shot probabilistic forecasting. LLM-as-judge gives scalable relevance labels. Document parsing is in a price race: Mistral OCR lists $4 per 1,000 pages and is funded competition. Value is moving to:
   - **decision layers**, such as turning a forecast distribution into a reorder quantity or a churn score into who to treat;
   - **evaluation and trust**, such as backtests, calibrated confidence and label-free performance estimates;
   - **workflow integration** with Shopify, Stripe, dbt or warehouses.

**Implication for the portfolio project.** The best gaps share three traits:
- they sit in a recently **orphaned or displaced segment** (Forecast and Fraud Detector refugees, Stocky refugees, GX Cloud, Evidently Cloud and WhyLabs refugees);
- they need **decision-level ML**, not just a model call;
- they can be demonstrated on **public benchmark data**.

The two most crowded and well-funded spaces should be avoided as head-on plays: generic document parsing and generic LLM/agent observability.

---

## 2. Status-change ledger (2024-2026)

| Date | Event | Domain | Confidence | Source |
|---|---|---|---|---|
| 2024-07-29 | Amazon Forecast closed to new customers. Existing customers continue but get no new features. AWS points to SageMaker Canvas. | Forecasting | VERIFIED (AWS docs) | AWS doc history; AWS ML blog |
| 2024-08-08 | Gainsight acquires Staircase AI (conversation-based churn signals). | Churn | Secondary (press release) | Gainsight PR |
| 2024-12-19 | Visa completes Featurespace acquisition. | Fraud | VERIFIED (Visa PR) | Visa |
| 2025-01-13 | Searchspring and Klevu combine as Athos Commerce. | Search | Secondary (BusinessWire) | BusinessWire |
| 2025-01-23 | WhyLabs AI Control Center open-sourced (Apache-2.0). Hosted SaaS ends 2025-03-09. Not open to community contributions. | ML monitoring | VERIFIED (WhyLabs docs/GitHub) | docs.whylabs.ai; GitHub |
| 2025-04-23 | Datadog acquires Metaplane (data observability). | Data quality | VERIFIED (Datadog PR) | Datadog |
| 2025-05-29 | Snorkel raises $100M Series D at $1.3B and launches Expert Data-as-a-Service. | Labeling | Secondary (BusinessWire) | BusinessWire |
| 2025-06 | Meta takes a 49% stake in Scale AI for $14.3B. Google and OpenAI pull back. Scale lays off ~14% of staff. | Labeling | Secondary (Reuters/TechCrunch) | TechCrunch; Reuters via The Star |
| 2025-06 (~06-09) | Soda acquires NannyML. NannyML's OSS continues. | ML monitoring / DQ | Secondary + NannyML pricing-page banner | Silicon Canals; nannyml.com |
| 2025-06-17 | Stripe starts charging all users per Radar-screened transaction. | Fraud | Secondary (Stripe support excerpt) | Stripe support |
| 2025-09 | Monte Carlo launches Agent Observability. | Data quality | Secondary (BusinessWire) | BusinessWire |
| 2025-09 | Google releases TimesFM 2.5 (200M parameters, 16K context, probabilistic). | Forecasting | Secondary | MarkTechPost |
| 2025-10 | Amazon releases Chronos-2 (120M parameters, covariates, Apache-2.0). | Forecasting | VERIFIED (HF model card/arXiv) | Hugging Face; arXiv |
| 2025-10-09/10 | Amazon Lookout for Metrics discontinued. AWS pages disagree on the exact day. | Anomaly | VERIFIED (AWS pages) | AWS |
| 2025-10-14 | Reducto raises $75M Series B (a16z); $108M total; >1B pages processed. | Document AI | VERIFIED (Reducto blog) | reducto.ai |
| 2025-10-31 | Amazon Lookout for Vision discontinued. | Anomaly (visual) | Secondary (AWS FAQ excerpt) | AWS |
| 2025-11-04 | Glassbox acquires Anodot. | Anomaly | Secondary (BusinessWire) + anodot.com banner | BusinessWire |
| 2025-11-07 | Amazon Fraud Detector closed to new customers. AWS recommends AutoGluon, SageMaker and WAF Fraud Control (rules-based). | Fraud | VERIFIED (AWS docs) | AWS docs |
| 2026-01-27 | Fiddler raises $30M Series C (~$100M total) and repositions as a "control plane for AI agents". | ML monitoring | Secondary (BusinessWire) | BusinessWire |
| 2026-01-28 | Handshake acquires Cleanlab. The OSS package continues. | Labeling / data quality | VERIFIED (Cleanlab CEO letter) | cleanlab.ai; TechCrunch |
| 2026-02-02 / 2026-08-31 | Shopify removes Stocky from the App Store, then shuts it down. Shopify says to use the admin, POS and the Sidekick assistant for forecasting and reorder suggestions. | Forecasting (SMB) | VERIFIED (Shopify Help Center); App Store removal date is secondary | help.shopify.com |
| 2026-02-05 | Nixtla raises a $16M Series A (Energize Capital per Axios). TimeGPT access is now through an enterprise trial with a sales call. | Forecasting | Secondary (press) + VERIFIED access model (nixtla.io) | Axios; nixtla.io |
| 2026-04-02 | Algolia names Stephen Lynch CEO. In Oct 2026 it acquires Velou (retail product data). | Search | Secondary (Algolia PR pages) | algolia.com |
| 2026-05-06 / 06-01 | FICO acquires GX Cloud. GX Cloud is no longer publicly available from June 1. GX Core continues as OSS with Fivetran as steward. | Data quality | VERIFIED (GX blog) | greatexpectations.io |
| 2026 (May per tracker) | Evidently Cloud "no longer available as a SaaS product". OSS library and self-hosted platform continue. | ML monitoring | VERIFIED (status, Evidently docs); date UNVERIFIED (secondary tracker) | docs.evidentlyai.com; sota.cc |
| 2026-10-01 | Dynatrace completes its Arize acquisition ($915M cash and stock). AX and Phoenix continue. | ML monitoring | Secondary (Dynatrace/BusinessWire syndication; dynatrace.com timed out on fetch) | HPCwire/BusinessWire; ITPro |
| 2026-10-07 | Amazon Lookout for Equipment discontinued. | Anomaly (industrial) | Secondary (AWS blog excerpt) | AWS |
| 2026-10 | Monte Carlo launches "Bayes", an AI teammate for agents and data. | Data quality | Secondary | HPCwire |
| 2027-01-22 | New Stripe Radar tiers (Lite, Standard, Plus, Pro) begin billing. | Fraud | VERIFIED (Stripe support) | Stripe |

---

## 3. Domain deep-dives

### 3.1 Demand and probabilistic forecasting (SMB and mid-market)

#### Landscape

| Product | Status (2025-26) | Target customers | Price level | Notes |
|---|---|---|---|---|
| **Amazon Forecast** | Closed to new customers since 2024-07-29. Existing customers continue; no new features. | Was: AWS developers and data teams | Legacy: per 1K forecast data points, from $2.00 (first 100K), plus $0.24 per training hour | AWS migration guide points to **SageMaker Canvas**, which bills via SageMaker instance compute and needs a single combined dataset. VERIFIED (AWS docs). |
| **Google: BigQuery ML `AI.FORECAST` / Vertex AI** | `AI.FORECAST` uses built-in TimesFM (2.5; 3.0 is mentioned with a shorter context) with no training. Vertex "Tabular Workflow for Forecasting" is still documented and has no deprecation entry. Vertex AI is "transitioning to Gemini Enterprise Agent Platform". | Data teams already on GCP | BigQuery compute pricing | Forecasting is now a SQL function. No deprecation found on the Vertex deprecations page (fetched). The platform-rename details are secondary. |
| **Nixtla (TimeGPT)** | $16M Series A (Feb 2026). Pricing page shows Free (OSS libraries) vs **Enterprise** (premium models, fine-tuning, SLAs). TimeGPT access is via an enterprise trial after a 30-minute call, or academic access. Also on Azure Foundry, billed as Azure consumption. TimeGPT-2.1 is on a waitlist. | Enterprises and data-science teams; academics | Enterprise quote. Older FAQ cited **$99/mo for 10K calls** (and $1,000 credits), now likely stale: UNVERIFIED | The OSS libraries (StatsForecast, MLForecast, NeuralForecast, HierarchicalForecast) are strong free substitutes. Nixtla has moved upmarket, away from self-serve SMB. |
| **Open foundation models** | **Chronos-2** (Oct 2025; 120M; Apache-2.0; univariate, multivariate and covariates; 8,192 context; >300 forecasts/s on an A10G). **TimesFM 2.5** (Sep 2025; 200M; 16K context; native quantiles). Moirai 2.0 reportedly beats both on GIFT-Eval: UNVERIFIED. | Builders | Free weights | The forecasting **model** is no longer a moat. |
| **Lokad** | Active. Argues it is the only "genuine" probabilistic vendor, with full demand and lead-time distributions feeding stochastic optimization. | Mid-to-large retail, aerospace, distribution (Airbus, Lacoste, Mister Auto per aggregators) | Aggregators: **from ~$3,500/mo** (UNVERIFIED); flat monthly fee | Its Dec 2025 review labels ToolsGroup, Smart Software, SAP IBP and GAINS "semi-genuine", and Blue Yonder, RELEX, o9, Kinaxis and Anaplan "marketing-level" probabilistic (vendor's own view). |
| **RELEX Solutions** | Strong growth. 2025 subscription revenue +30%, ARR +28% (constant currency), ~100 net new customers, 700+ customers. | Enterprise grocery, retail, CPG, manufacturing | Enterprise (six- to seven-figure; not published) | Out of reach for SMBs. Long implementations (implementation complaints not independently found). |
| **Inventory Planner by Sage** | Active. Main app is quote-based; one listing snapshot showed "from $249.99/mo". **Essentials** tier is $119.99/mo (small single-warehouse Shopify merchants). | Shopify and DTC brands, small to mid | ~$120 to several hundred $/mo; annual contracts | 1-2 star reviews: post-Sage price hikes (one says "increased threefold"), annual-upfront and revenue-tied pricing, sync failures, over-forecasting, stockouts ignored, many manual overrides. VERIFIED (App Store reviews, fetched). |
| **Prediko** | Active. Pricing is based on annual GMV; quote above $50M GMV; App Store tiers seen at $119 and $199/mo, and aggregators list up to $349. | Shopify DTC brands | ~$119-349/mo (UNVERIFIED exact) | Raw materials and BOM is a $20 add-on. |
| **Netstock** | Active. Quote-based, priced by inventory value; ~$400/mo est. (SelectHub, UNVERIFIED). | Mid-size manufacturing and distribution on ERPs | Mid-market | G2 4.6/182. Complaints: feature gaps for complex needs, data export and roll-ups, setup and learning curve. |
| **Cogsy** | **UNVERIFIED.** One directory says it was discontinued; a 2026 blog still lists it. | DTC | Was ~$199/mo | Do not cite as active without checking. |
| **Shopify Stocky** | **Shut down 2026-08-31** (VERIFIED). Shopify says Sidekick "can help forecast demand", recommend reorders and draft POs. Min/max is only via metafields and is not enforced. No supplier export. No spend-by-supplier report. | Shopify retail and POS merchants | Was bundled with POS Pro | Merchants in community threads complain that native POs lack Stocky's receiving workflow, reorder suggestions and min/max replenishment. Brick-and-mortar merchants dislike order-based app pricing. |

#### Customer pain points
- **Point forecasts plus ad-hoc safety stock.** Most SMB tools output a single number. Uncertainty is handled with rules of thumb. Lokad's Dec 2025 critique says even enterprise vendors mostly use "deterministic policies tuned by variance estimates".
- **Censored demand.** Inventory Planner reviewers complain that forecasts ignore stockouts. Sales during stockouts understate true demand.
- **New products, seasonality and promotions** need "a lot of manual overrides".
- **Pricing that punishes growth:** revenue- or GMV-tied pricing, forced annual upfront payment, and price increases after acquisitions.
- **Integration fragility:** Shopify, 3PL and QuickBooks syncs break and fixes take weeks.
- **Spreadsheets dominate.** Cin7's vendor survey says 52% of SMBs still rely on spreadsheets and 43% cite accurate demand forecasting as a recurring struggle. Netstock says ~80% of its SMB customers struggle with forward planning and overstock. Both are vendor surveys, so treat them as directional.

#### Where a focused product could differentiate
1. **Self-serve probabilistic replenishment for SMBs.** Use foundation-model or ensemble quantile forecasts, plus **lead-time distributions** and **stockout-censored demand correction**. Output order quantities with an explicit trade-off between holding cost and stockout cost, not just a forecast chart. No affordable, self-serve SMB product found does decision-level probabilistic replenishment (UNVERIFIED as an absolute claim).
2. **Proof before purchase.** Run an automatic backtest on the merchant's own history, showing probabilistic metrics (pinball loss, CRPS, coverage) and the money impact versus the naive method they use today. Incumbents rarely show this.
3. **Stocky refugees (brick-and-mortar plus Shopify POS).** They lost reorder suggestions and min/max. Shopify's replacement is Sidekick suggestions plus Flow. A flat-priced (not order-based) replenishment app is a clear, time-boxed wedge, though the migration window is already passing.
4. **Transparent, flat pricing.** This answers the most common review complaint directly.

**Feasibility for a portfolio build:** high. Public data: M5/Walmart, Favorita, UCI Online Retail. Open models: Chronos-2, TimesFM 2.5, StatsForecast baselines. It shows real ML depth (quantiles, censoring, inventory optimization, backtesting) and connects to a clear buyer.

---

### 3.2 ML monitoring and observability

#### Landscape

| Product | Status | Target | Price level | Notes |
|---|---|---|---|---|
| **Arize (AX and Phoenix)** | **Acquired by Dynatrace** ($915M, closed 2026-10-01). AX and Phoenix continue. | AI engineers (LLM/agent tracing and evals) plus enterprise ML | **AX Free $0** (25K spans/mo, 1 GB, 15-day retention). **AX Pro $50/mo** (50K spans, 10 GB, 30 days). Enterprise custom. Phoenix is OSS. VERIFIED (pricing page fetched) | The pricing page is span/trace-centric and does not mention classic tabular model monitoring per tier. |
| **Evidently AI** | **Evidently Cloud is no longer available as SaaS** (VERIFIED, docs). OSS library and self-hosted platform (Apache-2.0) continue. Pricing page now shows only OSS. | Data scientists | Free OSS | Discontinuation date: May 2026 per a secondary tracker (UNVERIFIED). |
| **NannyML** | **Acquired by Soda** (June 2025). OSS continues. | DS teams with delayed ground truth | **OSS free; Starter $399/mo** (SaaS, 2 models, 10M predictions); **Scale $999/mo** (6 models); Pro $3,800/mo (beta); Enterprise custom. The page also shows an inconsistent "$99" for Starter in its table. VERIFIED (fetched) | Unique strength: **performance estimation without labels** (CBPE for classification, DLE for regression). |
| **WhyLabs** | Platform open-sourced 2025-01-23. **Hosted SaaS ended 2025-03-09.** Repo is not open to contributions or feature requests. Running it needs a Highcharts license. | Was: enterprise ML and LLM teams | N/A (no commercial service) | Claims that Apple acquired WhyLabs are UNVERIFIED (one GeekWire URL; fetch returned 403). |
| **Fiddler AI** | $30M Series C (Jan 2026), ~$100M total. Repositioned as a "control plane for AI agents". | Regulated enterprises (finance, health, insurance) | **Free** (guardrails), **Developer $0.002 per trace** (covers agentic and predictive), Enterprise custom. VERIFIED (fetched) | ML and agentic observability are listed as separate products but share one pricing unit. |
| **APM incumbents** (Datadog, Dynatrace, New Relic) | LLM monitoring features: tokens, latency, cost | Existing APM customers | Bundled | Absorbing the LLM-observability category. Also Langfuse → ClickHouse (Jan 2026) and Galileo → Splunk (secondary). |

#### Customer pain points
Evidence: an ICSME 2025 survey of 91 practitioners, the "Operationalizing ML" interview study, and a 2025 monitoring-gaps review.
- **Alert fatigue and hard-to-set thresholds.** Drift tests fire constantly and two-sample tests give many false positives.
- **Delayed or unavailable labels.** One interviewee reported feedback lagging by at least two weeks. You can see drift but not whether it hurts performance.
- **No context or root cause.** Engineers correlate signals across systems by hand.
- **Integration and maintenance overhead** of tooling.
- **Market-structure pain:** the hosted options for classic tabular ML monitoring at small scale have vanished or been acquired (WhyLabs, Evidently Cloud) or bundled into a data-quality suite (NannyML/Soda). The remaining big vendors price and design around LLM spans and traces.

#### Where a focused product could differentiate
1. **Hosted, per-model-priced monitoring for teams with 1-20 tabular or time-series models,** filling the gap left by WhyLabs and Evidently Cloud.
2. **"Drift that matters":**
   - label-free performance estimation (CBPE/DLE-style, or importance weighting);
   - business-cost-weighted alerts (for example, expected change in profit from a shift in precision);
   - **segment-level root cause** (which feature or slice explains the estimated drop).
3. **Closing the loop:** recommend *retrain / don't retrain / recalibrate* from estimated impact, not raw drift statistics.
4. **Forecast-model monitoring:** monitor live quantile coverage and calibration for forecasting models. This fits naturally with project 3.1.

**Feasibility:** high. Simulate drift on public datasets (Adult/Census, Lending Club, NYC taxi) with delayed labels. Strong technical story (calibration, CBPE, conformal methods). Commercial risk: buyers are few and price-sensitive, and the OSS (Evidently, NannyML) is good. Differentiate on the decision and root-cause layer, not on drift charts.

---

### 3.3 Time-series and business-KPI anomaly detection

#### Landscape

| Product | Status | Target | Price level | Notes |
|---|---|---|---|---|
| **Anodot** | **Acquired by Glassbox** (2025-11-04). anodot.com says "Anodot is now a Glassbox company". The G2 listing is now "Umbrella (formerly Anodot)" (cost product). | Telco, adtech, e-commerce, enterprises monitoring revenue and cost KPIs | Software Advice lists **Basic ~$1,000** (UNVERIFIED); pricing by metric volume | Few reviews (~25 on Capterra). Complaints: inefficient alerting, lack of customization, learning curve for non-technical PMs. |
| **Amazon Lookout for Metrics** | **Discontinued** Oct 2025. AWS suggests CloudWatch, OpenSearch, Redshift ML, QuickSight or Glue Data Quality instead. | Was: AWS business-metrics users | Was pay-per-use | Displaced users. |
| **Amazon Lookout for Equipment / Vision** | Discontinued 2026-10-07 and 2025-10-31 respectively. | Industrial | n/a | Further evidence of AWS leaving vertical AI products. |
| **Sisu Data** | Joined Snowflake (Oct 2023). Standalone product reportedly discontinued (UNVERIFIED). | BI and analytics | n/a | Automated "why did the metric move" analysis was absorbed. |
| **Outlier.ai** | Status unclear (UNVERIFIED). | Business analysts | n/a | |
| **Warehouse-native** | BigQuery `AI.DETECT_ANOMALIES` (TimesFM, no training, anomaly probability per point). Snowflake ML Functions `ANOMALY_DETECTION` (GBM trained per dataset). | Data teams on GCP or Snowflake | Compute | Commoditizes detection. It does **not** provide alert triage, root cause or business context. |

#### Customer pain points
- **False positives and alert noise.** This is the same pattern as in data quality and ML monitoring. Seasonality, holidays and promotions trigger alerts.
- **"Something moved, but why?"** Analysts must drill into dimensions by hand.
- **Non-technical users** (PMs, ops) find setup and tuning hard.
- **Price:** about $1K/mo or more for an enterprise tool is out of reach for SMBs.

#### Differentiation
- A **KPI anomaly-detection and root-cause copilot for SMB and mid-market data** (Stripe, Shopify, GA4, warehouse tables):
  - foundation-model forecast bands with conformal calibration;
  - holiday and promotion awareness;
  - **dimension-contribution root cause** (which segment explains the change);
  - a **feedback loop** that learns which alerts users act on.
- It can share infrastructure with 3.1 and 3.2.

**Feasibility:** high technically. Datasets: NAB, Yahoo S5, synthetic KPI cubes. Commercial differentiation is moderate because warehouses now ship detection as SQL; the value has to be in triage and explanation.

---

### 3.4 Search relevance and ranking

#### Landscape

| Product | Status | Target | Price level | Notes |
|---|---|---|---|---|
| **Algolia** | New CEO (Stephen Lynch, Apr 2026); new CRO and CMO (Sep 2026); acquired **Velou** (Oct 2026, retail product-data AI). | Developers to enterprise e-commerce and SaaS | **Grow:** 10K requests/mo free, then **$0.50 per 1K requests**; records $0.40 per 1K. **Grow Plus:** $1.75 per 1K (AI features). **Elevate:** custom (NeuralSearch). | An Oct 2025 press release says Grow is $1.75 per 1K, which conflicts with the pricing and support pages showing $0.50. Treat as a press-release error (UNVERIFIED). G2 ~4.5 (~500 reviews). |
| **Coveo** | Public (TSX). **FY2026 (to 2026-03-31): SaaS subscription revenue $142.5M (+13%)**; GenAI customers nearly doubled; GenAI = 13% of SaaS ACV; net expansion 100%; FY27 guide $154-158M. | Enterprise commerce, service and workplace search (Salesforce, Sitecore, SAP ecosystems) | Units of 100K queries/mo; commerce on the Enterprise plan only; buyers report **~$100K/yr floor** (aggregator, UNVERIFIED) | Legacy Qubit platform fully deprecated. |
| **Athos Commerce** (Searchspring + Klevu, Jan 2025) | Merging back-ends (Klevu on Solr, Searchspring on Elasticsearch). | Mid-market e-commerce (Shopify, BigCommerce, Magento) | Mid-market SaaS | Consolidation in mid-market site search. |
| **OSS and low-cost engines:** Meilisearch, Typesense, Elasticsearch, OpenSearch, Vespa | Active. | Developers | Meilisearch Cloud from **~$20/mo**. Typesense Cloud from **~$21.60/mo** (per a Meilisearch blog: UNVERIFIED). | Cheap retrieval. The gap is relevance **measurement and tuning**, not the engine. |
| **Evaluation tooling:** Quepid (OSS, OpenSource Connections), RRE | OSS | Search engineers | Free | Manage judgment lists; compute NDCG, MRR, P@K. No strong SaaS leader found (UNVERIFIED as absolute). |

#### Customer pain points (Algolia G2 and others)
- **Unpredictable usage costs** and pricing changes ("significantly more expensive since a pricing change"); features behind paywalls.
- **Relevance tuning is trial and error.** Automated ranking can conflict with merchandising and editorial priorities.
- **Steep learning curve** for advanced features.
- Enterprise suites (Coveo) have high minimums. Mid-market vendors are consolidating.

#### Differentiation
- **An engine-agnostic relevance QA and tuning layer.** This does not need to be another search engine.
  - **LLM-as-judge relevance labels** calibrated against a small set of human judgments. A study on product search found LLM judgments agreed with human evaluators 85-89% of the time at nDCG@10/@5/@1. TREC 2024 found high system-ranking correlation.
  - **NDCG/MRR regression tests in CI** for every change to synonyms, rules or rankers.
  - **Query-segment diagnostics:** zero results, long tail, attribute mismatch.
  - Optional **learning-to-rank or reranker recommendations.**
- It works with Algolia, Elastic, OpenSearch, Typesense and Meilisearch. That addresses the "trial and error" complaint and gives buyers leverage against cost and lock-in.

**Feasibility:** high. Datasets: Amazon ESCI (Shopping Queries), WANDS (Wayfair), MS MARCO. Good ML depth (IR metrics, LLM-judge calibration, rerankers). Market: mid-market e-commerce and SaaS search teams; competes mainly with consultancies and OSS Quepid.

---

### 3.5 Document AI (parsing, extraction, IDP)

#### Landscape

| Product | Status | Target | Price level | Notes |
|---|---|---|---|---|
| **Reducto** | $75M Series B (a16z, Oct 2025); $108M total; >1B pages processed. Customers include Harvey, Mercor, Rogo, a Fortune 10 company and a top-5 hedge fund. | AI-native startups and regulated enterprises (finance, insurance, legal, health, real estate) | Credit-based; reported starting ~$300/mo (secondary, UNVERIFIED) | Very well funded. Competes on accuracy on hard documents. |
| **Mistral OCR / Document AI** | Active. | Developers | **$4 per 1K pages** (OCR 4.1); **$5 per 1K** annotated Document AI (official pricing page per search). Earlier versions were $1-2 per 1K, with batch at half price. | Sets a low price anchor. |
| **LlamaParse (LlamaIndex)** | Active. | RAG and agent builders | Credits: ~$1.25-1.50 per 1K credits; 1-20 credits per page depending on mode; Pro $500/mo (sources conflict, UNVERIFIED) | |
| **Azure Document Intelligence / Google Document AI / AWS Textract** | Active. | Enterprises on each cloud | Per 1K pages. Azure: 500 free pages/mo; community-reported ~$1.50 (Read), ~$10 (prebuilt), ~$30 (custom) per 1K pages (UNVERIFIED) | |
| **Unstructured** | Operating. 2026 defense contracts (AFWERX TACFI $2M, IL5 ATO) and a Teradata partnership. Last equity round: $40M Series B (2024). | Enterprise and government ETL for GenAI | Enterprise | |
| **Rossum, Hyperscience** (enterprise IDP) | Active. | Large AP, insurance and government back offices | Opaque. A competitor claims ~$10+ per document for Rossum (UNVERIFIED). Reviews cite steep price increases. | Template and configuration burden (per competitor blogs: biased). |
| **Chunkr** | Reported acquisition by Extend; hosted API shuts down 2026-11-15 (secondary tracker, **UNVERIFIED**). | Developers | n/a | |

#### Customer pain points
- **Accuracy on hard layouts:** tables, multi-page documents, handwriting. IDC/Tungsten (vendor-sponsored) found 42% cite accuracy and quality as the top factor in future decisions.
- **Hidden error rates.** Parseur's vendor survey (Dec 2025, n=500 US): 88% report finding errors in document-derived data despite high confidence. Invoices, POs and receipts are the riskiest documents.
- **Price opacity and increases** at enterprise IDP vendors. **Template and configuration work.**
- **Human review cost** is not measured or optimized (no hard data found).

#### Differentiation
- Generic parsing is a **price war among well-funded players**. Avoid it head-on.
- Possible wedges:
  - **Calibrated field-level confidence plus human-in-the-loop routing that minimizes review cost** for one vertical. Examples: freight bills of lading, medical superbills, construction submittals.
  - **An extraction evaluation harness**: golden sets, field-level F1, drift as document templates change.

**Feasibility:** medium. Building is easy using LLMs and OCR APIs. Standing out is hard, and per-page API costs eat the margin.

---

### 3.6 Fraud and risk scoring

#### Landscape

| Product | Status | Target | Price level | Notes |
|---|---|---|---|---|
| **Amazon Fraud Detector** | **Closed to new customers 2025-11-07** (VERIFIED). AWS recommends AutoGluon plus SageMaker. For account-creation fraud, AWS WAF Fraud Control, which AWS notes "is based on managed rules and not machine learning models". | Was: AWS developers | Was pay-per-prediction | Displaced do-it-yourself buyers. |
| **Stripe Radar** | Per-screened-transaction fees for all users since 2025-06-17. **New tiers** Lite (included), Standard, Plus (custom rules, backtesting, risk scores, 3DS) and Pro (multi-account, free-trial and bot abuse). Fraud Teams users move to Plus. Billing from **2027-01-22** (VERIFIED). | Stripe merchants and platforms | Regional pages show Fraud Teams at $0.02 (standard) and $0.07 (custom pricing) per screened transaction (UNVERIFIED for the US); plus a per-active-account fee for platforms | Stripe is moving into abuse types (multi-accounting, trial abuse) that used to be niche gaps. |
| **SEON** | Active. | SMB to mid-market (fintech, iGaming, e-commerce) | **Starter $699/mo**; Premium custom (official) | |
| **Sift** | Active. G2 4.6 (610 reviews). | Mid-market to enterprise digital businesses | Quote-based | Complaints: **false positives**, "black box" scores, learning curve, cost-inefficient for small merchants. |
| **Signifyd** (chargeback guarantee) | Active. | Mid-market and enterprise e-commerce | A BigCommerce listing (Jan 2025): **$1,500/mo + 0.8% of approved order value** (UNVERIFIED current) | Reviews: inconsistent decisions on declining coverage. |
| **Featurespace** | Now part of Visa (Dec 2024). | Banks and issuers | Enterprise | |

#### Customer pain points
- **False declines.** Adyen's 2026 report says 50% of businesses saw false declines increase. Chargebacks911 and SEON say false declines now cost more than fraud itself. Both are vendor sources, so treat the figures as directional.
- **Friction versus protection trade-off.** In Riskified's June 2025 survey, 85% of merchants struggle to balance customer experience and fraud prevention.
- **Opaque scores** and no reason codes. Thresholds are hard to tune. Fraud teams want backtesting, which Stripe now gates behind Radar Plus.
- **Cost for small merchants:** high monthly minimums plus a percentage of GMV.

#### Differentiation
- Generic payment-fraud scoring depends on **cross-merchant network data** (Stripe, Sift, Signifyd), which a newcomer lacks.
- Viable wedges:
  - **Abuse types outside card payments** for platforms that are not on Stripe or not fully covered: promo and referral abuse, refund and returns abuse, marketplace collusion, B2B invoice fraud. Note that Stripe Radar Pro now targets multi-account and trial abuse.
  - **Explainable, cost-sensitive decisioning:** reason codes, threshold backtesting priced in dollars, champion/challenger rules.
  - **AWS Fraud Detector refugees** who now face do-it-yourself AutoGluon.

**Feasibility:** medium-high technically. Public datasets: IEEE-CIS (Kaggle), PaySim, the Elliptic Bitcoin graph. Credibility is hard without real data, and a regulated, trust-heavy sale is hard for a portfolio product.

---

### 3.7 Churn prediction and uplift modeling

#### Landscape

| Product | Status | Target | Price level | Notes |
|---|---|---|---|---|
| **Braze Predictive Churn** | Active. GBDT model; churn risk score 0-100; up to 5 active predictions; full access via account manager. | B2C apps (Braze customers) | Add-on to an enterprise CEP | Churn **scores** are bundled into engagement platforms. |
| **Klaviyo predictive analytics** | Active. Churn risk and predicted CLV fields fill in automatically once history thresholds are met (500+ customers, 180 days, 3+ orders per customer per a third-party guide: UNVERIFIED exact). | E-commerce SMB | Included in Klaviyo | Commoditizes churn scores for Shopify-type merchants. |
| **Gainsight (+ Staircase AI), ChurnZero, Planhat** | Active. Staircase (bought Aug 2024) reads customer conversations for churn signals. | B2B SaaS customer-success teams | Mid-market to enterprise | G2 health-score feature ratings: ChurnZero 8.9, Planhat 8.7, Gainsight 8.6. Complaints focus on complexity and setup, and limited tailoring of churn scores. |
| **Pecan AI** | Active. Predictive "AI agent" builds churn and LTV models from plain-language questions. | Marketing and analytics teams | **~$760-2,000/mo** (G2) or $950+ (TrustRadius/GetApp), excluding setup (UNVERIFIED) | |
| **Churnkey** | Active. Cancel flows, payment recovery, and a "Customer Health" risk-scoring model trained on billing data. | Subscription SaaS and prosumer (Stripe, Chargebee and similar) | **Starter $250/mo (annual)**, Core from $500, Intelligence from $625, Enterprise custom (official page per search) | Vendor-claimed 54% cancellation prevention (not independently verified). |
| **Uplift / causal-targeting products** | **No dedicated vendor product surfaced in searches** (UNVERIFIED as absolute). Open source: CausalML (Uber), EconML, scikit-uplift. | Data-science teams | Free OSS | Research (arXiv 2512.19805, 2025-26) shows propensity targeting can backfire in retention, while uplift policies do better and cost less. Instability of policies is a known issue (MDPI 2026). |

#### Customer pain points
- **Risk scores are not actions.** High churn risk does not mean the customer will respond to an offer. **"Sleeping dogs"** churn *because* they were contacted. One survey cites a carrier whose blanket retention campaign raised churn.
- **Data thresholds and black boxes** in bundled tools.
- **Health scores are manual or heuristic** in customer-success tools. Setup is complex.
- **Offer economics are ignored:** discount cost and capacity limits.

#### Differentiation
- **An uplift-based retention decisioning product: "who to save, with what offer, at what cost".**
  - Built-in **randomized holdout design** and Qini/AUUC policy evaluation.
  - Optimizes net value: CLV × uplift − offer cost.
  - Guardrails and policy stability checks.
  - Plugs into Stripe or Chargebee billing data and cancel flows.
- This moves past the commoditized churn score into **causal decisions**, which almost nobody packages for SMBs and mid-market.

**Feasibility:** high. Datasets: Hillstrom email (MineThatData), Criteo Uplift, plus Telco churn with simulated treatments. Strong ML-depth signal (CATE, meta-learners, off-policy evaluation). Commercial challenge: buyers need experimentation maturity, so the product must make holdouts easy.

---

### 3.8 Data quality and data observability

#### Landscape

| Product | Status | Target | Price level | Notes |
|---|---|---|---|---|
| **Monte Carlo** | Last disclosed raise: $135M Series D (May 2022; $236M total). Pivoting to **agent observability** (Sep 2025; trajectory monitors Mar 2026; "Bayes" AI teammate Oct 2026). TrueUp lists a reported **30% layoff, Mar 2026: UNVERIFIED.** | Mid-to-large data teams (Snowflake, Databricks, BigQuery) | **Vendr median ~$53.7K/yr** (54 purchases; range ~$13K-$112.5K). Opaque, "pricing on request" | Reviews: expensive, "too expensive for small projects", license so costly usage is limited; noisy alerts. |
| **Great Expectations** | **GX Cloud no longer publicly available from 2026-06-01** after **FICO acquired GX Cloud** (VERIFIED). **GX Core** continues as OSS with **Fivetran** as steward. The changelog says cloud contexts now raise errors. Customers had ~30 days to migrate per a competitor (DataKitchen, biased). | Was: data engineers wanting hosted expectations plus ExpectAI | Was: Developer free, Team and Enterprise quote | **Recently orphaned customers.** ExpectAI (2025) generated suggested expectations on Snowflake, Postgres, Databricks SQL and Redshift. |
| **Soda** | Active. Acquired NannyML (June 2025). | Data engineers and analysts | **Free** (~3 datasets), **Team $750/mo** (~20 production datasets, +$8 per extra dataset per some listings: UNVERIFIED), Enterprise custom | One of the few published mid-tier prices. |
| **Metaplane** | Acquired by Datadog (Apr 2025); continues standalone as "Metaplane by Datadog". | SMB and mid-market data teams | Was low-to-mid | APM vendors absorbing data observability. |
| **Anomalo, Bigeye, Lightup** | Active. Anomalo ~$82M raised (Series B extension Mar 2025); Bigeye ~$71M; Lightup ~$20.65M. | Mid-to-large enterprises | Enterprise quotes. A competitor claims $120K-$240K/yr for monitoring 1,000 tables (UNVERIFIED, biased source) | |
| **Free and cloud-native:** dbt tests, Soda Core, GX Core, AWS Glue Data Quality, BigQuery/Snowflake functions | Active | All | Free or compute | |

#### Customer pain points
- **Cost and opacity** at the top end: $50K+/yr is typical for Monte Carlo.
- **Alert fatigue.** Static thresholds are noisy, and too many auto-created monitors add more noise. Monte Carlo's own guidance says ~30-50 alerts per week per channel is tolerable, and recommends routing by owner and impact.
- **Ownership and routing:** alerts go to a central team that cannot act on them.
- **Vendor instability:** GX Cloud's shutdown with ~30 days' notice and Metaplane's acquisition make buyers wary of small vendors.

#### Differentiation
- **An affordable, warehouse- and dbt-native data-quality service for the GX Cloud refugee and SMB segment:**
  - auto-generated checks with LLM-suggested expectations;
  - ML anomaly bands with seasonality;
  - **lineage-aware alert grouping and root cause**;
  - **impact-based prioritization** (which dashboards or ML models are affected).
- **Data quality for ML features specifically:** training-serving skew, feature freshness, label leakage. This links 3.2 and 3.8, which few tools combine. Soda + NannyML is the closest.

**Feasibility:** high. Use TPC-H or jaffle_shop dbt projects with injected faults. Competitive pressure is moderate to high; the free dbt and Soda Core tiers are strong.

---

### 3.9 Active learning and labeling

#### Landscape

| Product | Status | Target | Price level | Notes |
|---|---|---|---|---|
| **Scale AI** | Meta bought a 49% stake for $14.3B (June 2025). Google (largest customer, ~$200M planned) and OpenAI pulled back. ~14% layoffs (Reuters/TechCrunch/CNBC). | Frontier labs, government | Enterprise | Neutrality concerns pushed labs to Handshake, Surge, Mercor and others. |
| **Snorkel AI** | $100M Series D (May 2025, $1.3B). **$350M Series E at $3.5B (Sep 2026)**; company-reported ARR >$375M. Pivoted to **expert data-as-a-service** and RL environments for frontier labs. | Frontier labs and large enterprises | Enterprise | Moved away from SMB and mid-market weak-supervision software. |
| **Labelbox** | Pivoting to the **Alignerr** expert network. Acquired Upcraft (Feb 2026, secondary). Pricing pages reportedly 404 since 2026-09-11 (secondary, UNVERIFIED). Free 500 LBU/mo; $0.10 per LBU Starter (secondary). | Frontier labs and enterprises | Usage and enterprise | |
| **HumanSignal (Label Studio)** | OSS plus Starter Cloud and Enterprise. | ML teams of all sizes | **Starter Cloud ~$99/mo + ~$49/extra user** (aggregators; user caps conflict: UNVERIFIED); Enterprise custom | Main OSS option. Has LLM "Prompts" auto-labeling. |
| **Prodigy (Explosion)** | Active. Lifetime per-seat license; annotators need no seat; academic licenses. | NLP developers | **~$390-490 one-time per seat** (UNVERIFIED exact) | Classic active-learning UX. |
| **Encord** | $60M Series C (date conflicts: Dec 2025 vs Feb/Mar 2026). | CV and multimodal data teams | Enterprise | |
| **Cleanlab** | **Acquired by Handshake** (Jan 2026; acqui-hire of the research team). OSS continues. | Was: enterprises (label-quality and trustworthiness scores) | n/a | Confident-learning tooling no longer has an independent commercial home. |

#### Customer pain points
- **Labeling budgets for domain teams** (not frontier labs) are small, but labels are still the bottleneck for custom classifiers and extractors.
- **Label noise and inconsistency.** Cleanlab's acquisition removed a commercial option.
- **Big vendors now serve frontier labs.** Enterprise and SMB teams get less attention, and pricing pages are disappearing.

#### Differentiation
- **An LLM-pre-labeling plus active-learning plus label-quality loop** for domain teams with roughly 1K-100K items. It would:
  - choose which items humans should label (uncertainty or diversity sampling);
  - auto-label the rest with calibrated LLM judges;
  - flag likely label errors (confident learning);
  - report "labels saved per point of F1".
- It is best positioned as a **feature inside** another product (relevance judgments for 3.4, document fields for 3.5, alert feedback for 3.2 and 3.3) rather than standalone, because standalone monetization is weak.

**Feasibility:** high technically. Commercially weak as a standalone product.

---

## 4. Comparative assessment for an ambitious-but-feasible portfolio project

Scores are my qualitative judgment (H = high, M = medium, L = low), based on the evidence above.

| Domain | Displaced or underserved buyers now | Crowding / funding pressure | Platform-bundling threat | Public data for a convincing demo | ML depth to showcase | Solo-buildable MVP in ~8-12 weeks | **Overall fit** |
|---|---|---|---|---|---|---|---|
| Probabilistic replenishment (SMB) | **H** (Forecast, Stocky, Inventory Planner price hikes, Nixtla gone upmarket) | M | M (Shopify Sidekick, BigQuery `AI.FORECAST`) | **H** (M5, Favorita) | **H** (quantiles, censoring, stochastic ordering) | H | **Top** |
| Label-free tabular ML monitoring | **H** (WhyLabs, Evidently Cloud gone; NannyML in Soda; Arize in Dynatrace) | L-M | M (APM vendors focus on LLMs) | H (simulated drift) | **H** (CBPE/DLE, calibration, root cause) | H | **Top** |
| Uplift retention decisioning | M-H (scores commoditized; no causal product found) | L | M (Braze, Klaviyo bundle scores, not uplift) | H (Hillstrom, Criteo) | **H** (CATE, OPE) | H | **Strong** |
| Search relevance QA (engine-agnostic) | M (Algolia cost and tuning pain; mid-market consolidation) | L-M | L-M | **H** (ESCI, WANDS) | H (IR metrics, LLM judges, rerankers) | H | **Strong** |
| KPI anomaly + root cause | M (Lookout for Metrics gone; Anodot acquired) | M | **H** (BigQuery and Snowflake functions) | M-H | M-H | H | Good (as a module) |
| Data quality (GX refugees) | M-H (GX Cloud gone) | M-H | M-H (Datadog, Fivetran, dbt) | M | M | M-H | Good |
| Document AI | M | **H** (Reducto $108M, Mistral price floor) | H | M | M | H | Weak (unless narrow vertical) |
| Fraud scoring | M (Fraud Detector closed) | M-H | **H** (Stripe Radar tiers) | M (IEEE-CIS) | M-H | M | Weak-Moderate |
| Active learning / labeling | M | H (frontier-lab giants) | M | H | M-H | H | Weak standalone; good as a feature |

### Concrete project shapes these gaps suggest

1. **"Replenish": probabilistic inventory decisions for Shopify, POS and SMB retailers.**
   - Ensemble of Chronos-2, TimesFM 2.5 and StatsForecast for quantiles.
   - Stockout-censored demand correction and lead-time distributions.
   - Reorder quantity optimized on cost (newsvendor / (s,S)).
   - Automatic backtest report with CRPS, coverage and $ impact versus the naive method.
   - Flat pricing.
   - It can reuse its own forecast-monitoring module (coverage drift) from idea 2.
2. **"Sentinel": label-free performance monitoring for small ML teams.**
   - CBPE/DLE-style estimated accuracy and calibration.
   - Cost-weighted alerts and slice-level root cause.
   - A retrain recommendation.
   - Per-model pricing.
3. **"Persuade": uplift-based retention targeting** on Stripe or Chargebee data, with built-in holdouts and Qini/OPE evaluation.
4. **"RelevanceCI": engine-agnostic search relevance regression testing**, using LLM-judge labels calibrated against human labels.

Ideas 1 and 2 combine naturally into one ambitious but coherent product: **forecasts plus decisions plus monitoring of forecast calibration.**

### What to avoid head-on
- **Generic LLM/agent observability.** The category has consolidated through Dynatrace/Arize, ClickHouse/Langfuse and Splunk/Galileo (secondary), and Arize offers a free tier.
- **Generic PDF parsing.** It is a well-funded price war.
- **Network-effect fraud scoring.**
- **Standalone labeling.** Its giants have moved to frontier-lab services.

---

## 5. Items that remain UNVERIFIED or conflicting

- Exact date of the Evidently Cloud SaaS shutdown (secondary tracker says May 2026).
- Whether Apple acquired WhyLabs (only third-party claims; GeekWire fetch blocked).
- Current TimeGPT self-serve pricing. The legacy $99/mo for 10K calls and $1,000 credits figures come from older docs. The current site shows enterprise and academic access only.
- Whether Moirai 2.0 or Chronos-2 currently lead GIFT-Eval over TimesFM 2.5.
- Cogsy's operating status.
- Inventory Planner's main-app starting price (quote vs "$249.99/mo" snapshot); Prediko and Netstock prices.
- Lokad's starting price (~$3,500/mo per aggregators).
- Coveo's ~$100K/yr floor; Algolia Grow per-1K price conflict ($0.50 on the pricing and support pages vs $1.75 in an Oct 2025 press release).
- Azure Document Intelligence per-1K-page prices (community answers only); LlamaParse credit rates; Reducto starting price; Rossum per-document price.
- Chunkr → Extend acquisition and shutdown date (secondary tracker only; follow-up search blocked by budget).
- US Stripe Radar per-transaction fees under the 2027 tiers; Signifyd's current $1,500/mo + 0.8% figure.
- Monte Carlo March 2026 layoff (TrueUp only); DataKitchen's $120-240K/yr observability price claim.
- Labelbox pricing-page retirement; Encord Series C date; HumanSignal Starter user caps.
- Klaviyo predictive-analytics thresholds (500 customers / 180 days / 3+ orders: third-party).
- Absence of commercial uplift-modeling SaaS: none found, but the search was not exhaustive.
- Not researched because the search budget ran out: StockTrim, Flieber and GMDH Streamline pricing; TabPFN commercial licensing.

---

## 6. Sources

### Forecasting
- AWS – Amazon Forecast document history (closure to new customers): https://docs.aws.amazon.com/forecast/latest/dg/doc-history.html
- AWS – Amazon Forecast setup page (availability notice): https://docs.aws.amazon.com/forecast/latest/dg/setup.html
- AWS ML Blog – Transition your Amazon Forecast usage to SageMaker Canvas: https://aws.amazon.com/blogs/machine-learning/transition-your-amazon-forecast-usage-to-amazon-sagemaker-canvas
- AWS – Amazon Forecast pricing: https://aws.amazon.com/forecast/pricing/
- AWS – SageMaker Canvas pricing: https://aws.amazon.com/sagemaker/canvas/pricing/
- AWS – Canvas time series forecasts: https://docs.aws.amazon.com/sagemaker/latest/dg/canvas-time-series.html
- Google – BigQuery `AI.FORECAST`: https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/bigqueryml-syntax-ai-forecast
- Google – TimesFM in BigQuery and AlloyDB blog: https://cloud.google.com/blog/products/data-analytics/timesfm-models-in-bigquery-and-alloydb
- Google – Vertex AI Tabular Workflow for Forecasting: https://docs.cloud.google.com/vertex-ai/docs/tabular-data/tabular-workflows/forecasting
- Google – Vertex AI deprecations: https://docs.cloud.google.com/vertex-ai/docs/deprecations
- Nixtla – Pricing: https://www.nixtla.io/pricing
- Nixtla – Access/subscription page: https://www.nixtla.io/docs/introduction/timegpt_subscription_plans.md
- Nixtla – Older FAQ (legacy pricing): https://docs.nixtla.io/docs/getting-started-faq
- Axios Pro – Nixtla $16M: https://www.axios.com/pro/enterprise-software-deals/2026/02/05/forecasting-prediction-data-nixtla-16m
- Barchart/ACCESSWIRE – Nixtla Series A release: https://www.barchart.com/story/news/44180/nixtla-raises-16-million-series-a-to-advance-time-series-intelligence-and-agentic-forecasting
- Microsoft Azure AI catalog – TimeGPT-2.1: https://ai.azure.com/catalog/models/TimeGPT-2.1
- Hugging Face – amazon/chronos-2: https://huggingface.co/amazon/chronos-2
- arXiv – Chronos-2 technical report: https://arxiv.org/html/2510.15821v1
- MarkTechPost – TimesFM 2.5 release: https://www.marktechpost.com/2025/09/16/google-ai-ships-timesfm-2-5-smaller-longer-context-foundation-model-that-now-leads-gift-eval-zero-shot-forecasting/
- Lokad – State of probabilistic forecasting (Dec 2025): https://www.lokad.com/blog/2025/12/5/the-state-of-probabilistic-forecasting-in-supply-chain/
- SelectHub – Lokad: https://www.selecthub.com/p/inventory-optimization-software/lokad/
- RELEX – 2025 results: https://www.relexsolutions.com/news/relex-closes-2025-with-strong-subscription-growth-and-expanding-ai-capabilities/
- Shopify App Store – Inventory Planner by Sage: https://apps.shopify.com/inventory-planner
- Shopify App Store – Inventory Planner Essentials: https://apps.shopify.com/inventory-planner-essentials
- Shopify App Store – Inventory Planner reviews: https://apps.shopify.com/inventory-planner/reviews
- Prediko – Pricing: https://www.prediko.io/pricing
- Shopify App Store – Prediko: https://apps.shopify.com/prediko
- G2 – Netstock pricing: https://www.g2.com/products/netstock/pricing
- SelectHub – Netstock: https://www.selecthub.com/p/supply-chain-planning-software/netstock/
- EcommerceGuide – Cogsy listing: https://ecommerceguide.com/apps/cogsy/
- Shopify Help Center – Transitioning from Stocky: https://help.shopify.com/en/manual/products/inventory/transitioning-from-stocky
- Shopify Community – Stocky going away: https://community.shopify.com/t/stocky-app-going-away-after-august-31-2026/587292
- Shopify Dev Community – Stocky sunset feature parity: https://community.shopify.dev/t/stocky-sunset-shopify-feature-parity/29199
- Cin7 – Why SMBs aren't using AI: https://www.cin7.com/blog/why-smbs-arent-using-ai/
- Cin7 – 2025 State of Inventory Intelligence: https://www.cin7.com/hubfs/PDFs/ebook/2025-State-of-Inventory-Intelligence.pdf
- Netstock – Supply chain planning report: https://www.netstock.com/research/supply-chain-planning-report/

### ML monitoring and observability
- Arize – Pricing: https://www.arize.com/pricing/
- Dynatrace – Completes acquisition of Arize (press release): https://dynatrace.com/news/press-release/dynatrace-completes-acquisition-of-arize
- HPCwire/BigDATAwire – Dynatrace completes Arize acquisition: https://www.hpcwire.com/bigdatawire/this-just-in/dynatrace-completes-acquisition-of-arize-extending-ai-observability-across-full-development-lifecycle/
- ITPro – Dynatrace acquires Arize in $915m deal: https://www.itpro.com/business/acquisition/dynatrace-acquires-observability-firm-arize-in-usd915m-deal
- InfoWorld – ClickHouse buys Langfuse: https://www.infoworld.com/article/4118621/clickhouse-buys-langfuse-as-data-platforms-race-to-own-the-ai-feedback-loop.html
- Evidently – Cloud docs (no longer SaaS): https://docs.evidentlyai.com/docs/setup/cloud
- Evidently – Pricing: https://www.evidentlyai.com/pricing
- SOTA – AI product changes 2026 tracker (secondary): https://sota.cc/guides/ai-product-changes-2026/
- NannyML – Pricing: https://www.nannyml.com/pricing
- NannyML – Performance estimation docs: https://nannyml.readthedocs.io/en/main/how_it_works/performance_estimation.html
- Silicon Canals – Soda acquires NannyML: https://siliconcanals.com/brussels-soda-acquires-nannyml/
- WhyLabs – Open source project docs: https://docs.whylabs.ai/docs/open-source-project
- GitHub – whylabs/whylabs-oss: https://github.com/whylabs/whylabs-oss
- Fiddler – Pricing: https://www.fiddler.ai/pricing
- BusinessWire – Fiddler $30M Series C: https://www.businesswire.com/news/home/20260127042634/en/Fiddler-Raises-$30M-Series-C-to-Power-the-Control-Plane-for-AI-Agents
- arXiv – Practitioners' perspectives on monitoring ML systems (ICSME 2025): https://arxiv.org/abs/2509.25195
- arXiv – Operationalizing Machine Learning: An Interview Study: https://arxiv.org/pdf/2209.09125
- arXiv – Monitoring and Observability of ML Systems: Current Practices and Gaps: https://arxiv.org/html/2510.24142v1
- arXiv – Contextual monitoring / drift false positives: https://arxiv.org/pdf/2506.10770v2

### Time-series anomaly detection
- BusinessWire – Glassbox acquires Anodot: https://www.businesswire.com/news/home/20251104734652/en/Glassbox-Strengthens-Anomaly-Detection-With-Acquisition-of-Anodot
- Anodot site banner: https://www.anodot.com/roadmap/
- Software Advice – Anodot profile: https://www.softwareadvice.com/bi/anodot-profile/
- G2 – Umbrella (formerly Anodot) reviews: https://www.g2.com/products/anodot/reviews
- AWS – Amazon Lookout for Metrics: https://aws.amazon.com/lookout-for-metrics
- AWS ML Blog – Transitioning off Lookout for Metrics: https://aws.amazon.com/blogs/machine-learning/transitioning-off-amazon-lookout-for-metrics
- AWS ML Blog – Lookout for Equipment alternatives: https://aws.amazon.com/blogs/machine-learning/preserve-access-and-explore-alternatives-for-amazon-lookout-for-equipment
- AWS – Lookout for Vision FAQs: https://aws.amazon.com/lookout-for-vision/faqs
- Google – BigQuery `AI.DETECT_ANOMALIES`: https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/bigqueryml-syntax-ai-detect-anomalies
- Snowflake – Anomaly Detection ML Function: https://docs.snowflake.com/en/user-guide/snowflake-cortex/ml-functions/anomaly-detection
- Sisu Data site: https://www.sisudata.com

### Search relevance and ranking
- Algolia – Grow plan pricing: https://www.algolia.com/pricing/grow-plan
- Algolia support – Grow plan request pricing: https://support.algolia.com/hc/en-us/articles/15745996583441
- BusinessWire – Algolia expands pricing plans (Oct 2025): https://www.businesswire.com/news/home/20251001837933/en/Algolia-Expands-Pricing-Plans-to-Bring-AI-Search-Capabilities-to-Every-Developer
- Algolia – Stephen Lynch CEO: https://www.algolia.com/about/news/algolia-appoints-stephen-lynch-as-chief-executive-officer
- Algolia – Acquires Velou: https://www.algolia.com/es/about/news/algolia-acquires-velou
- G2 – Algolia reviews: https://www.g2.com/products/algolia/reviews
- Coveo IR – Q4 and FY2026 results: https://ir.coveo.com/en/news-events/press-releases/detail/483/coveo-reports-fourth-quarter-and-fiscal-2026-financial
- Coveo – Pricing: https://www.coveo.com/pricing
- Vendr – Coveo: https://www.vendr.com/marketplace/coveo
- BusinessWire – Klevu and Searchspring form Athos Commerce: https://www.businesswire.com/news/home/20250113743474/en/Klevu-Joins-Forces-with-Searchspring-to-form-Athos-Commerce
- Meilisearch – Pricing: https://www.meilisearch.com/pricing
- Meilisearch blog – Typesense pricing: https://www.meilisearch.com/blog/typesense-pricing
- Elastic Search Labs – Judgment lists with Quepid: https://www.elastic.co/search-labs/blog/quepid-judgement-lists
- arXiv – LLMs for relevance judgment in product search: https://arxiv.org/pdf/2406.00247
- arXiv – Large-scale study of LLM relevance assessments (TREC 2024 RAG): https://arxiv.org/html/2411.08275v1

### Document AI
- Reducto – Series B announcement: https://reducto.ai/blog/reducto-series-b-funding
- Fortune – Reducto Series A: https://fortune.com/2025/04/25/exclusive-reducto-ai-document-parsing-startup-raises-24-5-million-series-a-led-by-benchmark/
- Mistral – API pricing: https://mistral.ai/pricing/api/
- Mistral – OCR 3 announcement: https://mistral.ai/fr/news/mistral-ocr-3/
- Mistral docs – OCR 25.05 model: https://docs.mistral.ai/models/ocr-25-05
- LlamaIndex – LlamaParse pricing: https://developers.llamaindex.ai/llamaparse/general/pricing/
- Azure – Document Intelligence pricing: https://azure.microsoft.com/pricing/details/ai-document-intelligence/
- Microsoft Q&A – How is Azure Document Intelligence priced: https://learn.microsoft.com/en-us/answers/questions/5592258/how-is-azure-document-intelligence-priced
- G2 – Rossum pricing: https://www.g2.com/products/rossum/pricing
- Extend – Hyperscience review (competitor): https://www.extend.ai/resources/hyperscience-review-alternatives
- Parseur – Document data confidence gap survey 2026: https://parseur.com/blog/document-data-confidence-gap-2026
- Tungsten Automation – Accuracy is the real document AI battleground: https://www.tungstenautomation.com/blog/accuracy-is-becoming-the-real-document-ai-battleground
- BusinessWire – Unstructured AFWERX TACFI (Feb 2026): https://www.businesswire.com/news/home/20260213770670/en/

### Fraud and risk
- AWS – Amazon Fraud Detector availability change: https://docs.aws.amazon.com/frauddetector/latest/ug/frauddetector-availability-change.html
- Stripe support – Updates to Radar pricing (January 2027): https://support.stripe.com/questions/updates-to-radar-pricing-(january-2027)
- Stripe support – June 2025 pricing updates for Radar: https://support.stripe.com/questions/june-2025-pricing-updates-for-radar
- Stripe – Radar pricing (regional page): https://stripe.com/en-it/radar/pricing
- SEON – Pricing: https://seon.io/pricing/
- G2 – Sift reviews: https://www.g2.com/products/sift-s-ai-powered-fraud-decisioning-platform-sift
- Sift blog – Black-box models: https://sift.com/blog/how-blackbox-models-undermine-fraud-prevention-cut-growth/
- BigCommerce – Signifyd app listing: https://bigcommerce.com/apps/signifyd
- Visa – Completes acquisition of Featurespace: https://corporate.visa.com/en/sites/visa-perspectives/press-releases/visa-completes-acquisition-featurespace.html
- Adyen – 2026 Fraud Report: https://www.adyen.com/knowledge-hub/fraud-report-2026
- Crowdfund Insider – Riskified survey (85% struggle to balance CX and fraud): https://www.crowdfundinsider.com/2025/06/242476-85-of-merchants-reportedly-struggle-to-balance-cx-and-fraud-prevention/
- Crowdfund Insider – False declines costing more than fraud: https://www.crowdfundinsider.com/2025/10/254284-false-declines-costing-merchants-more-than-fraud-report-claims/

### Churn and uplift
- Braze – Predictive Churn docs: https://www.braze.com/docs/user_guide/brazeai/predictive_churn
- Klaviyo – Predicting churn risk (model): https://www.klaviyo.com/blog/predicting-churn-risk-our-new-model
- Airbyte – Klaviyo predictive analytics guide (thresholds, third-party): https://airbyte.com/data-engineering-resources/klaviyo-predictive-analytics-complete-guide
- Gainsight – Staircase AI acquisition: https://www.gainsight.com/press/gainsight-doubles-down-on-ai-leadership/
- G2 – ChurnZero vs Gainsight: https://www.g2.com/compare/churnzero-vs-gainsight-customer-success
- Pecan AI – Pricing page: https://www.pecan.ai/pricing
- TrustRadius – Pecan: https://www.trustradius.com/products/pecan.ai
- Churnkey – Pricing: https://churnkey.co/pricing
- arXiv – CausalML package: https://arxiv.org/pdf/2002.11631
- arXiv – Guardrailed Uplift Targeting: https://arxiv.org/html/2512.19805v2
- arXiv – Survey of treatment-effect heterogeneity and uplift modeling: https://arxiv.org/pdf/2007.12769
- Retention-policy HTE project (tutorial): https://p-shekhar.github.io/projects/customer-retention-policy/index.html
- Perpetual ML – Uplift for churn prevention tutorial: https://perpetual-ml.github.io/perpetual/tutorials/causal/customer_retention_uplift.html

### Data quality and data observability
- Vendr – Monte Carlo pricing data: https://www.vendr.com/marketplace/monte-carlo
- Gartner Peer Insights – Monte Carlo: https://www.gartner.com/reviews/product/monte-carlo-664291
- AWS Marketplace – Monte Carlo reviews: https://aws.amazon.com/marketplace/reviews/reviews-list/prodview-hikicsfohm3gg?page=9
- BusinessWire – Monte Carlo Agent Observability (Sep 2025): https://www.businesswire.com/news/home/20250909271741/en
- HPCwire/AIwire – Monte Carlo launches Bayes (Oct 2026): https://www.hpcwire.com/aiwire/2026/10/29/monte-carlo-launches-bayes-an-ai-teammate-that-fixes-production-ai-agents-and-their-data/
- TrueUp – Monte Carlo (layoff report, unverified): https://trueup.io/co/monte-carlo
- APMdigest – Monte Carlo $135M Series D: https://www.apmdigest.com/monte-carlo-raises-135m-in-series-d-funding
- Monte Carlo – Alert fatigue blog: https://www.montecarlodata.com/blog-alert-fatigue
- Great Expectations – An update for the GX community (FICO, Fivetran): https://greatexpectations.io/blog/an-update-from-great-expectations/
- Great Expectations – GX Core changelog: https://docs.greatexpectations.io/docs/core/changelog/
- Great Expectations – 2025 in review (ExpectAI): https://greatexpectations.io/blog/2025-in-review-building-trust-into-your-data-work/
- DataKitchen – Note to GX customers (competitor): https://datakitchen.io/blog/when-the-cloud-goes-dark-a-note-to-great-expectations-customers/
- Soda – Pricing: https://www.soda.io/pricing
- Datadog – Acquires Metaplane (press release): https://www.datadoghq.com/newsroom/press-releases/datadog-metaplane-aquistion/
- TechCrunch – Datadog acquires Metaplane: https://techcrunch.com/2025/04/23/datadog-acquires-ai-powered-observability-startup-metaplane
- Caplight – Anomalo: https://www.caplight.com/company/anomalo
- CB Insights – Bigeye (Toro Data Labs) financials: https://www.cbinsights.com/company/toro-data-labs/financials
- CB Insights – Lightup financials: https://www.cbinsights.com/company/lightup-data/financials
- DataKitchen – Data observability VC investment (pricing claim): https://datakitchen.io/1-billion-ivc-investment-this-is-not-going-to-end-well/

### Active learning and labeling
- TechCrunch – OpenAI drops Scale AI: https://techcrunch.com/2025/06/18/openai-drops-scale-ai-as-a-data-provider-following-meta-deal
- Reuters via The Star – Google plans split from Scale: https://www.thestar.com.my/tech/tech-news/2025/06/14/exclusive-google-scale-ai039s-largest-customer-plans-split-after-meta-deal-sources-say
- NBC Bay Area/CNBC – Scale AI not winding down: https://www.nbcbayarea.com/news/business/money-report/scale-ai-not-winding-down-following-meta-deal-interim-ceo-tells-employees-and-customers/3895838/
- BusinessWire – Snorkel $100M Series D: https://www.businesswire.com/news/home/20250529083998/en/Snorkel-AI-Announces-$100-Million-Series-D-and-Expanded-Platform-to-Power-Next-Phase-of-AI-with-Expert-Data
- BigDATAwire – Snorkel raises $350M: https://hpcwire.com/bigdatawire/this-just-in/snorkel-ai-raises-350m-to-scale-the-data-factory-for-frontier-ai
- Labelbox – Pricing: https://labelbox.com/pricing
- UsagePricing – Labelbox pricing page retired (secondary): https://www.usagepricing.com/blueprint/activity/labelbox-2026-09-11-pricing-page-retired
- HumanSignal – Pricing: https://humansignal.com/pricing
- HumanSignal – llms.txt (plan description): https://humansignal.com/llms.txt
- Prodigy – Buy page: https://prodi.gy/buy
- TechCrunch – Handshake buys Cleanlab: https://techcrunch.com/2026/01/28/ai-data-labeler-handshake-buys-cleanlab-an-acquisition-target-of-multiple-others
- Cleanlab – Letter from the CEO: https://cleanlab.ai/blog/handshake-acquires-cleanlab/
- CB Insights – Encord financials: https://www.cbinsights.com/company/encord/financials
