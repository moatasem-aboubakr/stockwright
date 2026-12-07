# R2: Applied and Production ML Trends, 2025-2026 (with evidence)

*Research date: 2026-12-07. Scope: time-series foundation models (TSFMs), conformal prediction, tabular foundation models, ML observability and label-free performance estimation, LLM and agent evaluation, retrieval and reranking, document AI, and anomaly-detection benchmarks. Purpose: inform the choice of an ambitious but feasible AI/ML SaaS portfolio project.*

## How to read the evidence tags

- **[V]**: I opened the primary page (paper abstract or HTML, official blog, docs, README, or press release) during this session and checked the claim against it.
- **[S]**: The claim comes from search-result snippets or secondary coverage. I did not open the primary page. Treat it as likely but not confirmed.
- **UNVERIFIED**: I could not confirm the claim, the sources conflict, or it rests on a single non-primary source. Recheck before relying on it.
- Vendor or author self-reported results are labeled as such. Most leaderboard "#1" claims in 2025-2026 are self-reported.
- Research limit: the session's web-search budget ran out near the end. A few items I meant to cross-check, such as the exact Chronos-Bolt speed claims, Toto 2.0 numbers, and some license terms, are marked UNVERIFIED for that reason.

---

## 0. Executive summary

1. **Time-series forecasting has changed.** Zero-shot TSFMs such as Chronos-2, TimesFM-2.5/3, TiRex, Toto, Moirai 2.0 and TabPFN-TS now beat classical automatic statistical methods by wide margins on broad benchmarks. They also run about 100x faster than a statistical ensemble. However, **there is little rigorous public evidence against well-tuned GBM pipelines with engineered features on a company's own data.** The evidence that exists is mixed and depends on the domain.
2. **Benchmark integrity is the main theme across every area.** Examples include leakage in GIFT-Eval and the TSFM pretraining corpora, OpenAI dropping SWE-bench Verified and then withdrawing its recommendation of SWE-Bench Pro, the saturation and possible contamination of OmniDocBench, MTEB overfitting, and point-adjust and trivial-benchmark flaws in time-series anomaly detection (TSAD). **Evaluation rigor is the most transferable skill and the clearest gap for a small team.**
3. **Tabular foundation models now top the standard i.i.d. leaderboards.** These include TabPFN-2.5/3/3.5, TabICL and TabICLv2. Production caveats remain around licensing, latency, scale above about 100k-1M rows, shift, and the independence of the benchmarks.
4. **Conformal prediction is mature in libraries but thin in documented production use.** Libraries include MAPIE v1 and Nixtla's built-in conformal intervals. Its newest growth area is **risk control for LLM judges and abstention**. Time-series and shift settings remain open research.
5. **Standalone ML and LLM observability vendors are consolidating fast.** WhyLabs went to Apple, NannyML to Soda, Langfuse to ClickHouse, Arize to Dynatrace ($915M), Promptfoo to OpenAI, and Humanloop's team to Anthropic. A generic observability SaaS is a poor portfolio target. **A narrow, rigorous tool that estimates performance, calibrates outputs or audits evals is still a good one.**

---

## 1. Time-series foundation models (TSFMs)

### 1.1 Model landscape (as of Dec 2026)

| Model | Org | Release | Size / key traits | Licensing (weights) | Evidence |
|---|---|---|---|---|---|
| Chronos-Bolt | Amazon | Nov 2024 | T5-based, direct multi-step quantiles; much faster than original Chronos | Apache-2.0 (believed) | UNVERIFIED (HF card timed out; search budget exhausted) |
| **Chronos-2** | Amazon | Oct 17, 2025 | Univariate, multivariate and **covariate-aware** zero-shot via **group attention** (in-context learning across related series, variates and covariates); trained with synthetic multivariate data | Apache-2.0 per HF README snippet [S] | Paper [V] arXiv 2510.15821 |
| TimesFM-2.5 | Google | Sep 15, 2025 | 200M params (down from 500M), 16k context, optional 30M quantile head for horizons up to 1k | — | [S] GitHub / HF docs / MarkTechPost |
| **TimesFM-3** | Google | Aug 31, 2026 | 330M params, >1T time points of pretraining, decoder-only, **multivariate with cross-variate attention**, past and future covariates, non-autoregressive 9-quantile output; in BigQuery `AI.FORECAST` | HF weights reportedly under "TimesFM Non-Commercial License v1.0"; commercial use via Google Cloud | Blog [V]; license **UNVERIFIED** (sources conflict) |
| Moirai 2.0 | Salesforce | Nov 12, 2025 (v3 Feb 2026) | Decoder-only, quantile loss, multi-token prediction, 36M-series corpus; ~2x faster and ~30x smaller than Moirai-1-Large; accuracy plateaus with more parameters; weaker at long horizons | Weights license not stated on arXiv page | [V] arXiv 2511.11698 |
| TiRex | NX-AI / JKU (Hochreiter) | May 2025 (ICML/NeurIPS 2025) | 35M params, **xLSTM** backbone, "Contiguous Patch Masking"; claimed SOTA on GIFT-Eval and Chronos-ZS at release | License not checked | [S] arXiv 2505.23719, HF NX-AI/TiRex |
| Toto 1.0 / BOOM | Datadog | May 2025 (NeurIPS 2025) | 151M params, trained heavily on observability metrics; **BOOM** benchmark = 350M observations, 2,807 real production series | Apache-2.0 [S] | [S] arXiv 2505.14766; Datadog press release |
| Toto 2.0 | Datadog | 2026 | Vendor claims top spots on BOOM, GIFT-Eval and TIME | — | **UNVERIFIED** (blog fetch failed; vendor claim) |
| TabPFN-TS | Prior Labs / Freiburg | Jan 2025, v4 Jan 2026 | Forecasting recast as tabular regression on timestamp features with TabPFN-v2; 11M params; no TS-specific pretraining; supports covariates natively | TabPFN license terms apply | [S] arXiv 2501.02945 |

Other 2026 entrants that claim GIFT-Eval wins include Timestral (arXiv 2610.37585), "t0" (2609.24559), TiRex-2 and TW3Cast (a router over fine-tuned TSFMs, 2609.28506). These are [S] and self-reported. **The pace of competing "#1" claims is itself evidence that the top of the leaderboard is crowded and the margins are small.**

### 1.2 What the benchmarks say

**fev-bench** (Shchur et al., arXiv 2509.26468; NeurIPS 2026 poster [S]) [V]:
- 100 tasks across 7 domains, **46 with covariates** (static, past-only dynamic and known-future dynamic). Results are aggregated as win rates and skill scores with **paired-bootstrap 95% CIs**. The package is `fev`.
- Results from the v2 paper table (win rate % / skill score %):

| Model | SQL (probabilistic) | MASE (point) |
|---|---|---|
| **Chronos-2** | 91.4 / 47.3 | 88.1 / 35.5 |
| TiRex | 82.7 / 42.6 | — / 30.0 |
| TimesFM-2.5 | 77.6 / 42.2 | — / 30.2 |
| Toto-1.0 | 70.2 / 40.7 | 66.9 / 28.2 |
| Moirai-2.0 | 64.4 / 39.3 | 61.2 / 27.3 |
| Chronos-Bolt | 64.4 / 38.9 | 60.8 / 26.5 |
| TabPFN-TS | 63.0 / 39.6 | 58.7 / 27.6 |
| Stat. Ensemble | 45.5 / 20.2 | 48.5 / 15.7 |
| AutoARIMA | 40.7 / 20.6 | 36.7 / 11.2 |
| AutoTheta | 27.1 / 5.5 | 34.9 / 11.0 |
| AutoETS | 33.7 / **-26.8** | 33.2 / 2.3 |
| Seasonal Naive | 20.2 / 0.0 | 21.0 / 0.0 |

- **Efficiency:** the median runtime per 100 series was **148.6 s for the statistical ensemble versus 0.8 s for Chronos-2**. The statistical models also failed more often (11 failures for the ensemble, 10 for AutoARIMA and 3 for AutoETS, against 0 for most pretrained models). [V]
- **Statistical rigor:** Chronos-2's lead is statistically significant. **The CIs for TiRex and TimesFM-2.5 overlap heavily, so there is no clear second place.** [V]
- **Covariates:** only Chronos-2 and TabPFN-TS use covariates, and both outperform covariate-ignoring models on dynamic-covariate tasks. [V]
- **Gap:** fev-bench includes **no GBM (LightGBM/CatBoost) baseline with engineered features**. [V] This is the comparison practitioners actually care about.

**GIFT-Eval** (Salesforce; arXiv 2410.10393; leaderboard on HF):
- The GitHub README [V] documents the leaderboard's own integrity fixes. Since 2025-08-05 it has had a **"TestData Leakage" column** and an "agentic" model type. On 2025-08-25 it added a **"zero-shot" type**, defined as no overlap with the GIFT-Eval data pool. On 2025-10-17 it added a "Replication Code" column. On 2025-07-24 it corrected the Naive and Seasonal-Naive scores. It also ships a non-leaking pretraining set (GiftEvalPretrain) and announces GIFT-Eval-CTX for contextual forecasting.
- The original GIFT-Eval paper admits **partial leakage** from TSFM pretraining corpora, and reports that leakage inflates scores more as the horizon gets longer. [S]
- The Chronos-2 paper says its corpus overlaps the *training* portions of some GIFT-Eval datasets but not the test portions, and reports strictly zero-shot results separately. [S]
- **Margins at the top are tiny.** For example, a Chronos-2 supplementary table gives a point skill of 30.2% against 29.5% for TimesFM-2.5, with overlapping CIs. [S]

**TIME** ("It's TIME", Qiao et al., ICML 2026; arXiv 2602.12147) [S]:
- 50 fresh datasets and 98 tasks designed for strict zero-shot evaluation without leakage, with 12 TSFMs evaluated and a leaderboard at `huggingface.co/spaces/Real-TSF/TIME-leaderboard`.
- TimesFM-3 and Toto 2.0 both claim #1 on it. Those claims are vendor self-reports. [V for the TimesFM-3 claim text]

**Critiques of TSFM evaluation:**
- **Meyer et al.** (arXiv 2510.13654, v3 Feb 2026) [V] identify two leakage types: (1) train-test sample overlap from reused datasets, and (2) temporal overlap of correlated train and test series. Both risk "overly optimistic performance estimates".
- **CaFE / "Beyond Static Leaderboards"** (arXiv 2610.26251, Oct-Nov 2026) [V] argues that static benchmarks reused repeatedly get "tuned to". It proposes refreshable, feature-controlled evaluation and finds that models chosen with CaFE beat models chosen by aggregate leaderboard rank on structurally filtered real data.
- **Domain-level benchmarks position paper** (Syed et al., ICML 2026, PMLR v306) [V] evaluated 7 TSFMs on 72 datasets across 6 domains and found substantial cross-domain variability. Its conclusion is that aggregate scores do not transfer.
- **Karaouli et al.** (NeurIPS 2025 BERT2S workshop, arXiv 2510.00742) [V] found that zero-shot performance depends heavily on the pretraining domains. On unseen real-world series, fine-tuned TSFMs **do not consistently beat smaller task-specific models**, despite far larger parameter counts and memory footprints.
- **"Universal TSFMs rest on a category error"** (arXiv 2602.05287) [S] is a contrarian position paper that proposes "just-in-time" agents instead.

### 1.3 TSFMs vs tuned statistical and GBM baselines: the real picture

- **Against automatic statistical models (ARIMA, ETS, Theta and their ensembles):** TSFMs win decisively on broad benchmarks. They are more accurate, about 100x faster and fail less often (fev-bench [V]).
- **Against tuned GBMs (LightGBM/CatBoost with lags, calendar, price and promotion features):** public evidence is **thin, mostly self-run and mixed**.
  - *"Forecasting Retail Sales at Every Grain"* (Iyer and Dabbeeru, arXiv 2610.25170, Oct-Nov 2026) [V] used M5, Dominick's, Breakfast at the Frat and Favorita, and compared LightGBM, TimesFM, Chronos-Bolt, Timestral, TFT and a "world model".
    - The average of **tuned LightGBM and the world model was best in 22 of 27 cases**.
    - LightGBM was stronger on heavily promoted lines, fast sellers and long-history lines, and during price-cut weeks.
    - The abstract does *not* give a clean zero-shot TSFM-versus-LightGBM verdict.
    - The authors tell adopters to rerun comparisons on their own data.
  - *Complexity Router* (Soni et al., arXiv 2605.24381, IEEE BigData 2026 workshop) [V] routed series between a TSFM and a cheap linear specialist.
    - On M4 Daily, routing only **31.6% of series to the FM beat always-FM (MASE 1.179 vs 1.206)**.
    - Routing only pays when the FM costs more than about 11x a specialist call.
    - **Selective use of the FM beats always using it.**
  - Community repos on M5 report TimesFM-3 with a slightly lower mean MASE than LightGBM, while LightGBM wins on 63% of series. Another repo reports that the winner flips with the metric (ETS on sMAPE, Chronos-2 on WAPE, LightGBM on RMSE). [S, small scale, UNVERIFIED]
- **Industry case studies (vendor blogs):**
  - **Decathlon on AWS** [S, AWS ML blog, around Aug 28, 2026] says fine-tuned Chronos-2 beat all evaluated models on both horizons, and **zero-shot Chronos-2 "matched or surpassed the fully trained production baseline"**. The previous baseline was DeepAR plus Holt-Winters, not a tuned GBM. The stack is AutoGluon fine-tuning, an MLflow registry and weekly batch inference. The article body did not render for me, so the numbers are UNVERIFIED.
  - **Deutsche Bahn** (Chronos on Bedrock Marketplace) and **Canon ITS** (food-loss case) appear in AWS blogs. [S]
  - AutoGluon-Cloud v0.5 added one-line deployment of Chronos-2 to SageMaker. [S]
  - TimesFM-3 is in BigQuery ML (`AI.FORECAST`). [V]

### 1.4 Solved vs open

**Largely solved or commoditized:**
- Strong zero-shot univariate and probabilistic forecasting on "typical" business frequencies.
- Fast batch inference.
- One-line deployment on cloud platforms (BigQuery, SageMaker/AutoGluon).
- Covariate-aware zero-shot forecasting now exists (Chronos-2, TimesFM-3, TabPFN-TS).

**Open:**
1. Honest comparison against **tuned GBMs with domain features** on real company data, including hierarchical and intermittent demand.
2. **Calibration of TSFM quantiles under shift**. The native quantile heads have no coverage guarantee (see section 2).
3. **Per-series model selection and routing**, plus cost-aware serving.
4. **Domain-specific failure modes**, such as irregular sampling, informative missingness, regime changes and long horizons (Moirai 2.0 itself notes degradation at long horizons).
5. **Leakage-free evaluation** on private, fresh data.
6. **Licensing friction**. TimesFM-3 weights are reportedly non-commercial, as is RealTabPFN. Chronos-2 and Toto appear permissive.

### 1.5 Where a small team can add value

- A **"forecast arena on your data"** service.
  - Leakage-aware rolling-origin backtests in the style of fev and GIFT-Eval.
  - Several TSFMs pitted against tuned LightGBM and statistical baselines.
  - Paired-bootstrap CIs, cost and latency reporting, and per-series routing.
  - A conformal calibration layer, plus monitoring once the forecasts are live.
- The pieces exist (`fev`, AutoGluon, statsforecast, open TSFM weights). What is missing is the trustworthy, domain-specific comparison and decision layer.

---

## 2. Conformal prediction (CP): adoption in industry

### 2.1 Tooling maturity (high)

- **MAPIE v1** (scikit-learn-contrib) [S/V docs]:
  - The API was split into five technique-specific classes, with separate fit, conformalize and predict steps (`predict_interval`, `predict_set`).
  - PyPI lists versions up to **1.5.0 (Aug 2026)** [S].
  - Its **2026 roadmap includes "risk control for LLM-as-Judge and image segmentation" and exchangeability tests** [S].
  - Mondrian CP was temporarily removed in v1.
- **Nixtla:** `statsforecast` ships `ConformalIntervals` and `neuralforecast` ships `PredictionIntervals` (methods `conformal_distribution` and `conformal_error`), both built on cross-validation windows. [S, docs]
- **Others:** AWS Fortuna (2022), crepes, TorchCP and CPSign (life sciences). [S]

### 2.2 Documented production adoption (thin)

- **Drug discovery and QSAR** has the clearest production evidence. CPSign is reported to be "in production use in multiple organizations". [S]
- **Manufacturing:** a 2023 PMLR paper (MAPIE and crepes on injection-moulding quality control) says outright that applying CP in real industrial use cases is "rare". [S]
- **Big tech:** I found **no engineering blog from Uber, Amazon, Lyft or Meta confirming conformal methods in production forecasting**. Uber's forecasting blog discusses prediction intervals generically. [S] Any claim that "industry has broadly adopted CP" is therefore **UNVERIFIED**.
- **Recent applied work** is mostly academic or pilot-scale: salmon-price hedging (2025), hydrocarbon production (arXiv 2508.14078), distribution-free process monitoring (arXiv 2512.23602) and VM right-sizing for cloud workloads (arXiv 2607.24773). [S]

### 2.3 Where CP is moving in 2025-2026

- **Time series under dependence and shift.**
  - Stocker et al., "A Gentle Introduction to Conformal Time Series Forecasting" (arXiv 2511.13608, Nov 2025) [S], derive finite-sample guarantees under weak dependence. They also survey reweighting, residual updating and online coverage control.
  - Sabashvili (arXiv 2601.18509, Jan 2026) [S] benchmarks methods that relax exchangeability.
  - **Consensus:** standard split CP loses its nominal coverage under dependence and shift. The fixes trade away guarantees.
- **LLM judges and abstention (fastest-growing area):**
  - SCOPE (arXiv 2602.13110, Feb 2026) selectively accepts pairwise judgments with a finite-sample bound on the error rate among accepted ones. At alpha = 0.10 it reports an empirical risk of about 0.097-0.099.
  - Multi-Expert CRC for pairwise judging is reported as an EMNLP 2026 paper.
  - Randomized and bootstrapped CRC (arXiv 2509.23007) acts as a "ship/abstain/escalate" switch.
  - Conformal intervals for VLM-as-judge scores (arXiv 2604.25235) find interval widths that vary by up to 70% across tasks.
  - All of these are [S] and all rely on exchangeability between calibration data and deployment data.

### 2.4 Solved vs open

- **Solved:** marginal-coverage intervals and sets for i.i.d. regression and classification. It is a few lines in MAPIE or Nixtla.
- **Open:**
  - Conditional and group coverage that stays useful (not trivially wide).
  - Coverage under shift and temporal dependence.
  - Calibration of **foundation-model outputs** (TSFM quantiles, LLM-judge scores, document-extraction confidences).
  - Turning coverage into **business decisions** such as abstention, human review routing and inventory buffers.

### 2.5 Small-team value

- **"Calibration-as-a-service" as a feature, not a product:**
  - Wrap TSFM forecasts, LLM-judge outputs or document-field extractions with adaptive conformal layers.
  - Report realized coverage over time.
  - Drive abstain and escalate decisions.
- This is cheap to build, easy to demonstrate with coverage plots, and differentiating, because few production systems do it.

---

## 3. Tabular foundation models vs gradient boosting

### 3.1 Timeline and claims

- **TabPFN v2** was published in *Nature* in January 2025 and handles about 10k rows, 500 features and 10 classes. The Nature venue is from memory and was **not re-fetched this session**. The scale limits are [S] via Molnar.
- **TabICL** (arXiv 2502.05564, 2025) [S]:
  - Pretrained on synthetic tables of up to 60k rows; handles about 500k rows on affordable hardware.
  - On 56 datasets with more than 10k rows it beat TabPFNv2 and CatBoost.
- **TabArena** (Erickson et al., arXiv 2506.16791, NeurIPS 2025 D&B spotlight) [V]:
  - A living benchmark.
  - **GBMs remain strong contenders.**
  - Deep learning catches up with large time budgets and ensembling.
  - **Foundation models excel on smaller datasets.**
  - Validation protocol and ensembling choices strongly affect rankings.
  - Some deep models are over-represented in ensembles because of validation overfitting.
  - Under conventional tuning, CatBoost ranked first in v0.1. [S]
- **TabPFN-2.5** (Prior Labs, arXiv 2511.08667, Nov 6, 2025) [S]:
  - Targets 50k rows and 2k features (20x the cells of v2), with claims up to 100k.
  - Claims to be the leading TabArena method, "substantially outperforming tuned tree-based models" and matching AutoGluon 1.4 extreme (4h).
  - **The headline win rates (100% and 87%) are against *default* XGBoost.**
  - License is "TABPFN-2.5 License v1.0", with commercial use via Prior Labs.
- **TabICLv2** (Qu, Holzmüller, Varoquaux, Le Morvan; arXiv 2602.11139; ICML 2026) [S]:
  - Untuned, it surpasses RealTabPFN-2.5 on TabArena and TALENT (TALENT average rank 4.66 vs 5.11).
  - Scales to million-row datasets in under 50 GB of GPU memory.
  - "Fully open". Its exact license is UNVERIFIED.
- **TabPFN-3** (arXiv 2605.13986, May 2026) and **TabPFN-3.5** (arXiv 2609.17895, Sep-Nov 2026) [V for the 3.5 abstract]:
  - TabPFN-3.5 claims SOTA on TabArena and on relational data, and stronger time-series forecasting.
  - It comes in "Thinking" (inference-time compute, up to 12x faster than 3-Thinking), "Fast" (up to 3x faster than TabPFN-3) and "Plus" (text and date multimodal) variants.
  - Reported TabArena Elo: 3.5-Thinking 1910, 3.5 1866, 3.5-Fast 1780. [S]
  - The report states that TFMs "have replaced gradient-boosted trees as the strongest predictors on standard i.i.d. benchmarks". [S]
- **Independent-ish commentary:** Christoph Molnar, "The state of Tabular Foundation Models (2026)" (Feb 17, 2026) [V]:
  - RealTabPFN-2.5 is the best TFM on TabArena, behind only AutoGluon-extreme.
  - He **notes that TabArena involves researchers from the TabPFN lab** and prefers independent benchmarks such as TALENT.
  - His personal pick is **TabICLv2** (fast, strong, fully open).
  - He flags **RealTabPFN's non-commercial weights** as a concern that could push tabular ML toward closed source.
  - He hedges that TFMs "may beat" GBMs.
- **Domain check:** a 2026 credit-risk review (arXiv 2605.18147) still finds GB ensembles, especially CatBoost, the strongest *conventional* baseline. [S] A secondary blog (Qlik) claims every 2026 flagship TFM default beats the best tuned GBMs on the Sep 2026 TabArena. [S, UNVERIFIED]

### 3.2 Solved vs open

**Solved (on benchmarks):** small-to-medium i.i.d. tabular classification and regression. For datasets up to roughly 50-100k rows, a TFM with no tuning is now a top-tier default, often beating tuned GBMs.

**Open, and where GBMs still win in practice:**
- **Scale.** Above about 100k rows, and especially at 1M+, only TabICLv2 and some others claim to scale.
- **Inference latency and cost.** In-context learning recomputes over the training set at prediction time, which is painful for low-latency online scoring. This is my inference from the architecture, and the vendors' "Fast" variants respond to it.
- **Licensing.** TabPFN-2.5 and RealTabPFN weights are non-commercial.
- **Temporal and distribution shift.** Benchmarks are i.i.d.
- **Benchmark independence**, given TabArena's authorship.
- **Interpretability and regulatory acceptance**, for example in credit.
- **Relational and multi-table data.** TabPFN-3.5 claims progress here.
- **Feature engineering on raw business data.** It still dominates real-world wins.

### 3.3 Small-team value

- **A "TFM-vs-GBM decision report on your data"** service.
  - Automatically benchmark TabICLv2 (open) and TabPFN (if licensed) against tuned CatBoost and LightGBM.
  - Use temporally honest splits.
  - Report the accuracy, latency, cost and calibration frontier.
  - Add conformal sets and intervals.
- A small team cannot win by training a new TFM. It can win by being the **honest, shift-aware evaluator** on real data, where i.i.d. leaderboards are least informative.

---

## 4. ML observability and performance estimation without labels

### 4.1 Market evidence: consolidation, and a pivot to LLM/agent observability

| Event | Date | Evidence |
|---|---|---|
| WhyLabs: Apple acquisition; commercial platform discontinued; platform open-sourced (Apache-2.0) | Deal ~late 2024 / Jan 2025 (EU filing Jan 24) | [S] GeekWire, WhyLabs GitHub |
| NannyML acquired by Soda | ~June 2025 | [S] CB Insights only; **UNVERIFIED** with a primary source |
| Humanloop team joins Anthropic; platform sunset | Aug 2025 (sunset ~Sep 8, 2025) | [S] secondary aggregators; **UNVERIFIED** primary |
| **Langfuse acquired by ClickHouse** (stays MIT/open, self-hostable) | Jan 16, 2026 | [S] Langfuse and ClickHouse blogs, InfoWorld, Orrick |
| **Promptfoo to be acquired by OpenAI** (into "OpenAI Frontier"; OSS continues) | Mar 9, 2026 | [S] OpenAI page, TechCrunch, Bloomberg |
| Galileo acquired by Cisco; Helicone joins Mintlify | ~2026 | [S] aggregators only; **UNVERIFIED** |
| Braintrust $80M Series B (~$800M valuation) | Feb 2026 | [S] aggregators; **UNVERIFIED** |
| **Dynatrace acquires Arize AI for ~$915M** (~$815M cash); Phoenix OSS and AX continue | Announced Aug 13, 2026; closed Oct 1, 2026 | [S] Dynatrace press releases (multiple) |
| Evidently repositioned as "ML **and LLM** observability" (tabular drift still supported) | 2024-2025 | [S] GitHub README / PyPI |

**Takeaway:** standalone observability is being absorbed into data platforms (ClickHouse), APM vendors (Dynatrace), networking and security vendors (Cisco), and model labs (OpenAI, Anthropic). Classic tabular-ML monitoring startups exited quietly (WhyLabs, NannyML).

### 4.2 Label-free performance estimation: state of methods

- **CBPE** (classification) and **DLE** (regression) from NannyML (docs [V]):
  - CBPE needs **well-calibrated probabilities**. Both methods handle **covariate shift only**.
  - "CBPE will not work under concept drift". The same holds for DLE.
  - Both fail when drift moves into regions of input space the model never saw.
  - Both are unreliable on small samples.
- **PAPE** (Białek, Kivimäki, Kuberski, Perrakis; arXiv 2401.08348, v5 Oct 2025) [V]:
  - Binary classifiers on tabular data under covariate shift, using any confusion-matrix metric.
  - Evaluated on more than 900 dataset-model pairs built from US-census data.
  - Reported to beat alternatives.
  - A **preprint** with no peer-reviewed venue listed.
- Kivimäki et al. (arXiv 2505.05295, 2025) extend CBPE to any binary confusion-matrix metric. [S]
- **The computer-vision line of work** includes MaNo (matrix norm, arXiv 2405.18979), confidence-and-dispersity (arXiv 2510.02956, Oct 2025) and FRAP (foundation-model-guided, arXiv 2606.06335). [S] Its shared finding is that **confidence-based estimates break under shift**. Dispersity, norm-based and FM-guided signals help, but no method is robust across shift types.

### 4.3 Solved vs open

- **Solved:** drift statistics, dashboards and alerting (commodity, open source), and LLM tracing (OpenTelemetry-style, many OSS options).
- **Open:**
  - Estimating **actual performance** (not just drift) when labels are delayed or missing, beyond covariate shift.
  - Tying monitoring to **business impact**.
  - Monitoring **foundation-model outputs** (TSFM forecasts, LLM extractions) where "labels" arrive late or never.
  - Alert fatigue. Drift does not equal performance drop, which is what NannyML's own framing emphasizes.

### 4.4 Small-team value

- Do not build a generic monitoring SaaS.
- Do build a **narrow estimator**, for example:
  - forecast-accuracy estimation before actuals arrive, using TSFM ensemble disagreement and conformal residual tracking; or
  - extraction-accuracy estimation for document AI using calibrated field confidences.
- Validate it with **realized-versus-estimated plots**. This is portfolio-grade because it is falsifiable.

---

## 5. LLM and agent evaluation

### 5.1 The benchmark validity crisis (strong evidence)

- **Agentic Benchmark Checklist (ABC)** (arXiv 2507.02825, NeurIPS 2025 D&B) [S]:
  - Of 10 popular agentic benchmarks, **7 had outcome-validity and/or task-validity flaws**. The flaws can misstate performance by **up to 100% relative**.
  - On **tau-bench**, an agent that returns *empty responses* is scored successful on impossible tasks (38% success, beating a GPT-4o agent).
  - On SWE-bench Verified, about 5.2% of tasks can be passed without a correct patch.
  - Applying ABC to CVE-Bench cut overestimation by 33%.
- **OpenAI, "Why we no longer evaluate SWE-bench Verified"** (Feb 23, 2026) [V]:
  - Of 138 audited problems that o3 failed, **59.4% had material test or spec flaws**: 35.5% had overly narrow tests and 18.8% overly wide tests.
  - Every frontier model tested could reproduce gold patches or verbatim problem details, which is evidence of contamination.
  - Progress had slowed from 74.9% to 80.9% over six months.
  - OpenAI stopped reporting the benchmark.
- **OpenAI, "Separating signal from noise in coding evaluations"** (Jul 8, 2026) [V]:
  - **About 30% of SWE-Bench Pro tasks are broken** (automated pipeline 27.4%, human annotation 34.1%).
  - Pass rates on the 731-task public split rose from 23.3% to 80.3% in eight months.
  - **OpenAI retracted its earlier recommendation to adopt SWE-Bench Pro.**
  - It recommends auditing benchmarks with capable models plus human oversight, and building privately authored evals such as GDPval.
- **Terminal-Bench 2.0** (ICLR 2026, arXiv 2601.11868) [S]:
  - 89 Docker-based tasks graded on the final container state.
  - Frontier agents score under 65%.
  - The leaderboard reports 95% CIs.

### 5.2 LLM-as-judge reliability

- "Reliability without Validity" (arXiv 2606.19544, Jun 2026) [S] evaluated 21 judges:
  - Exact-match agreement overstates judge quality.
  - **Judge rankings shift by up to 14 positions across benchmarks.**
  - Two production-deployed judges showed **test-retest above 0.95 alongside position bias above 0.10**.
- Rating scales of 0-5 align best with humans and 0-10 align worst (arXiv 2601.03444). [S]
- **Agreement among LLM judges does not equal human alignment**, because shared training corpora create shared blind spots (arXiv 2606.03043). [S]
- Reported style bias of 0.76-0.92 (arXiv 2604.23178) conflicts with small verbosity bias elsewhere. The results are benchmark-dependent. [S]

### 5.3 Practice consensus

Anthropic's "Demystifying evals for AI agents" (Jan 9, 2026) [V] sets out the following:
- **Graders:** code-based, model-based and human graders, with human grades used to calibrate the model graders.
- **pass@k vs pass^k:** a 75% per-trial success rate gives about 42% pass^3, which matters for customer-facing agents.
- **Capability vs regression evals:** a capability eval that passes reliably gets promoted to the regression suite.
- **Starting point:** **20-50 tasks drawn from real failures**, each with a reference solution that two experts agree on.
- **Grade outcomes, not step sequences.**
- **Isolate trials**, with no shared state between them.
- **Give LLM judges an "Unknown" escape hatch.**
- **Read transcripts.** A pass rate near 0% usually means a broken task.

### 5.4 Solved vs open

- **Solved and commoditized:** tracing, prompt and version management, dataset-driven regression evals, and generic LLM-judge metrics. Many OSS tools exist and the market is consolidating (section 4.1).
- **Open:**
  - **Eval validity**: detecting broken tasks, contamination and grader bugs.
  - **Judge calibration with guarantees** (conformal risk control).
  - **Multi-turn and agent reliability metrics** (pass^k, cost-adjusted).
  - **Domain-specific private eval sets**.
  - Statistical rigor: CIs, paired tests and variance across seeds and runs.

### 5.5 Small-team value

- An **"eval auditor"** that:
  - runs a team's eval suite under repeated trials;
  - flags likely-broken tasks (always-fail or always-pass, grader disagreement, spec-test conflicts);
  - calibrates the LLM judge against a small human-labeled set with conformal risk control;
  - reports pass^k with CIs.
- This builds on OpenAI's and ABC's findings, is technically deep, and is not what the consolidating platforms focus on.

---

## 6. Retrieval and reranking

### 6.1 Evidence

- **Open rerankers and embedders caught up.**
  - Qwen3-Embedding and Qwen3-Reranker (0.6B/4B/8B, **Apache-2.0**, June 2025; arXiv 2506.05176) [S].
  - Qwen3-Embedding-8B was #1 on MMTEB multilingual (70.58) as of June 5, 2025. The reranker numbers are self-reported.
  - Qwen3-VL-Embedding and Qwen3-VL-Reranker followed (arXiv 2601.04720). [S]
- **Commercial rerankers:**
  - Voyage **rerank-2.5** (Aug 11, 2025) [S] has a 32k context and claims +7.94% over Cohere Rerank 3.5 across 93 datasets, +12.7% on the MAIR instruction-following benchmark, and that the lite version beats Qwen3-Reranker-8B. These are vendor claims.
  - Cohere **Rerank 4 Pro** appears in listings with a 32k context. [S] A Voyage "rerank-3" listing claims +2.14% over Cohere Rerank 4 Pro. [S, UNVERIFIED]
- **Dedicated rerankers vs LLM rerankers:** MongoDB/Voyage, "The case against LLMs as rerankers" (Oct 22, 2025) [V; vendor-authored] reports:
  - rerank-2.5 beat GPT-5, Gemini 2.5 Pro and Qwen3-32B as rerankers by about **12-15% NDCG@10**.
  - It was **25-60x cheaper** and **9-48x faster**.
  - Some LLMs *lowered* NDCG relative to the first-stage retriever.
- **Reasoning-intensive retrieval remains hard.**
  - On BRIGHT, the best nDCG@10 was about **0.46** as of Aug 2025 [S].
  - RL-trained and reasoning rerankers (REARANK, RaDeR, Rank1) beat GPT-4 reranking.
  - A Waterloo reproducibility study (arXiv 2509.02558, revised 2026) found the original BM25 baselines were mis-stated and that query-side BM25 is stronger on long queries. [S]
- **Fundamental limits of single-vector embeddings:** "On the Theoretical Limitations of Embedding-Based Retrieval" (Weller et al., Google DeepMind/JHU, arXiv 2508.21038, ICLR 2026) [S] shows that embedding dimension bounds which top-k subsets are representable. Its **LIMIT** dataset defeats SOTA embedders on trivially simple queries. The specific numbers (e.g., BM25 and multi-vector models doing much better) come from a secondary write-up and are **UNVERIFIED**.
- **Benchmark overfitting:**
  - MTEB's public datasets enable training on evaluation data. The maintainers added a "zero-shot score", which reports how much of a model's training data overlaps the benchmark.
  - **RTEB** (NeurIPS 2026 poster) keeps a large share of datasets private.
  - Arctic-Embed 2.0's authors note that MIRACL train data is widely used, so MIRACL no longer measures generalization.
  - Sources: arXiv 2506.21182 and RTEB. [S]
- **Visual document retrieval:** **ViDoRe V3** (arXiv 2601.08620, ACL 2026) [S] has 10 enterprise-relevant datasets, 26k pages, 3,099 human-verified queries in 6 languages and 2 private held-out sets.
  - Visual retrievers beat text-only ones.
  - Late interaction and text reranking add further gains.
  - Models still struggle with non-textual elements, open-ended queries and fine-grained visual grounding.
- **Agentic search vs vector RAG:**
  - Claude Code's team reportedly moved from a Voyage-embedding RAG prototype to **agentic grep/glob search** (Boris Cherny on the Latent Space podcast, May 2025). [S]
  - "Is Grep All You Need?" (arXiv 2605.15184, May 2026) [S] finds grep often beats vector retrieval on LongMemEval. The result depends heavily on the harness, and vector retrieval degrades as distractor context grows.
  - Claims that specific coding tools dropped semantic search are **UNVERIFIED**.

### 6.2 Solved vs open

- **Solved:** good-enough hybrid retrieval (BM25 + dense + cross-encoder rerank) on standard text corpora. Open-weight models are competitive, and rerankers are cheap and fast.
- **Open:**
  - Reasoning-intensive, multi-hop and instruction-following retrieval.
  - Combinatorial and "set" queries that single-vector embeddings cannot represent.
  - Visually rich documents (charts, tables, non-text elements).
  - **Evaluation on private corpora**, where public leaderboards are contaminated.
  - When to use agentic search versus a vector index, and how to measure cost-quality-latency trade-offs end to end.

### 6.3 Small-team value

- A **"retrieval evaluation on your corpus"** tool.
  - Synthesize and curate a private query set with human verification.
  - Benchmark BM25, dense, multi-vector, rerankers and agentic grep side by side, with CIs plus latency and cost.
  - Surface LIMIT-style failure classes.
- Retrieval itself is commoditized, so the defensible part is the **evaluation and routing logic**.

---

## 7. Document AI (OCR, parsing and key-information extraction)

### 7.1 Evidence

- **Parsing benchmarks are saturating.**
  - LlamaIndex, "OmniDocBench is saturated" (Feb 24, 2026; vendor-authored) [V]: GLM-OCR scores **94.6%** on OmniDocBench v1.5 and PaddleOCR-VL-1.5 also exceeds 94%, while Gemini 3 Pro sits at 90.3%.
  - **Its criticisms of OmniDocBench:**
    - small (1,355 pages);
    - skewed toward academic papers;
    - rigid edit-distance and TEDS metrics that penalize harmless formatting differences;
    - a single ground truth.
  - The author's view is that parsing is "far from solved" on the long tail.
  - PaddleOCR-VL-1.6 (arXiv 2606.03264) reports 96.33 on OmniDocBench v1.6, against MinerU2.5 at 93.04, dots.ocr at 90.77 and DeepSeek-OCR 2 at 90.25. [S] These are self-reported, and the column metric was not confirmed.
  - The OmniDocBench repo moved to v1.7 in late April 2026. [S]
- **Contamination and realism:** **PureDocBench** (arXiv 2605.07492, May 2026, v2 Sep 2026) [V]:
  - 58 models evaluated on 1,475 pages across 10 domains, each in Clean, Digital and Real versions.
  - **Best three-track average 79.69/100, mean 63.84.**
  - Scores drop **11.61 points on real captured pages** compared with clean ones.
  - Different leaders per condition.
  - The search snippet suggests the paper also flags OmniDocBench's public availability since late 2024 as a credibility risk. [S]
- **olmOCR-Bench critique** (LlamaIndex blog; vendor) [S]:
  - It mainly tests text linearization, uses coarse binary tests and excludes non-English text.
  - Its table checks cover only cell adjacency.
- **Key-information extraction (KIE):**
  - **UniKIE-Bench** (arXiv 2602.07038, Feb 2026) [S] tested 15 multimodal models and found large disparities by document type and field. Grounding and layout-aware reasoning are the weak points.
  - **"OCR or Not?"** (arXiv 2603.02789, Mar 2026) [S] found that for strong MLLMs a separate OCR step may be unnecessary or slightly harmful.
  - An invoice study (arXiv 2509.04469) [S] found that sending page images directly to a multimodal LLM generally beats converting to Markdown with Docling first.
  - **ExtractBench Pro** (arXiv 2611.33791) targets the long tail. [S, not opened]

### 7.2 Solved vs open

- **Solved:** clean digital PDF and academic-paper parsing to Markdown. Small open models (0.9B-3B: PaddleOCR-VL, MinerU, dots.ocr) are near the ceiling on OmniDocBench.
- **Open:**
  - Degraded real-world captures (photos, scans, faxes).
  - The long tail of business forms.
  - Handwriting. I found no specific 2026 evidence on it, so that gap is **UNVERIFIED**.
  - Complex tables with merged cells and header hierarchies.
  - Charts and visual elements.
  - **Field-level confidence and abstention**, so that humans review only uncertain fields.
  - **Semantic** rather than string-exact evaluation metrics.

### 7.3 Small-team value

- **Calibrated extraction with human-in-the-loop routing.**
  - Conformal or selective prediction on field confidences.
  - Measured "straight-through rate at X% error".
  - Evaluation on degraded, domain-specific documents rather than OmniDocBench.
- The core OCR and VLM models are free and strong. The value lies in **reliability guarantees and evaluation**.

---

## 8. Anomaly detection benchmarks and their critiques

### 8.1 The critiques (strong, well established)

- **Wu and Keogh, "Current Time Series Anomaly Detection Benchmarks are Flawed and are Creating the Illusion of Progress"** (IEEE TKDE 2021; arXiv 2009.13807) [S]. Popular benchmarks such as Yahoo, NASA and Numenta suffer from four flaws:
  1. **Triviality.** Many problems can be solved with one line of MATLAB.
  2. **Unrealistic anomaly density.**
  3. **Mislabeled ground truth.**
  4. **Run-to-failure bias.** Anomalies cluster at the end of series, so "flag the last point" scores well.
  - The authors proposed the UCR Anomaly Archive as a remedy.
- **Point-adjust (PA) evaluation:**
  - Kim et al. (AAAI 2022) showed that **random anomaly scores can become "state of the art" under PA**, and untrained models match published methods. [S]
  - Sehili and Zhang (2023) argued that random guessing can systematically beat published algorithms under this protocol. [S]
- **TSB-AD** (Liu and Paparrizos, NeurIPS 2024 D&B; "The Elephant in the Room") [S + README V]:
  - 1,070 curated series from 40 datasets and 40 algorithms, with tuned hyperparameters.
  - **"Simpler architectures and statistical methods often yield better performance"** than complex neural ones.
  - Neural nets are promising on multivariate data; foundation models are promising on point anomalies, but contamination is a caution.
  - **VUS-PR** is the recommended metric.
  - The leaderboard has accepted community submissions since Apr 1, 2026 [V].
- **"When Foundation Models are One-Liners"** (Zhu, Carpentier, Verbeke; ICLR 2026) [V]:
  - Tested **MOMENT, Chronos, TimesFM, Time-MoE and TSPulse** across sizes and context lengths.
  - **None performed meaningfully better than moving-window variance or squared-difference one-liners.**
  - The reason given is that anomalies are not consistently harder to forecast or reconstruct, so the core assumption fails.
- **Counter-evidence (preprint):** Park and Yoon (arXiv 2601.00446, Jan 2026) [V] report that TSFMs adapted with full fine-tuning or PEFT (LoRA, OFT, HRA) *outperform* task-specific baselines on AUC-PR and VUS-PR, especially under heavy class imbalance. **The literature conflicts.** Zero-shot TSFM anomaly detection looks weak, while adapted TSFMs may help.
- **Metric stress test:** Lyu (arXiv 2607.11969, 2026) [S] finds that PR-based metrics and PA%K resist random-detector inflation best. VUS-ROC inflates on series where VUS-PR does not.
- **TSB-AutoAD** (PVLDB 2025) [S] states that one-size-fits-all foundation models "have yet to deliver".
- **Tabular outlier detection:**
  - ADBench (57 datasets) is criticized as too small and dominated by Gaussian-noise-like global outliers (macrOData, arXiv 2602.09329, Feb 2026). [S]
  - New zero-shot in-context detectors (OutFormer arXiv 2602.03018, ICML 2026; ICLAD arXiv 2603.19497; uLEAD-TabPFN arXiv 2604.20255) claim SOTA on ADBench. These are self-reported. [S]

### 8.2 Solved vs open

- **"Solved", in the sense of well understood:** we know *how not* to evaluate. Avoid point-adjust and trivial benchmarks, use VUS-PR or PR-based metrics, and always include one-liner and statistical baselines.
- **Open:**
  - Realistic labeled benchmarks, especially multivariate, contextual and collective anomalies with operational semantics.
  - Making foundation models genuinely useful for detection, as opposed to forecasting.
  - Alert precision at low false-positive budgets.
  - Root-cause explanation.
  - Label scarcity and evaluating without labels.

### 8.3 Small-team value

- An **"honest anomaly detection" harness and product.**
  - Every detector is compared against one-liner baselines (moving-window variance, squared difference, Sub-PCA and similar).
  - Evaluation uses VUS-PR with CIs.
  - Leakage and triviality checks run on any user dataset.
  - A precision-at-alert-budget view connects results to operations.
- This directly demonstrates research literacy that most commercial anomaly products lack. Toto/BOOM-style observability metrics are a natural domain for it.

---

## 9. Cross-cutting synthesis for choosing a portfolio project

### 9.1 Patterns across all eight areas

1. **Foundation models commoditized the "model" layer** in forecasting, tabular, OCR and retrieval. Open weights are strong, and cloud one-liners exist (BigQuery `AI.FORECAST`, SageMaker/AutoGluon Chronos-2).
2. **Every area has a benchmark-integrity problem.** The problems are leakage (GIFT-Eval, TSFMs), contamination (SWE-bench Verified, OmniDocBench, MTEB), broken tasks (SWE-Bench Pro about 30%, tau-bench), trivial benchmarks and bad metrics (TSAD), and authorship conflicts (TabArena and TabPFN, vendor-run doc-parsing benchmarks).
3. **Selective use beats always using the FM.** Examples are routing in the Complexity Router, LightGBM still winning on promoted and long-history retail lines, and one-liners matching TSFMs on anomaly detection.
4. **Calibrated uncertainty and abstention are under-deployed** relative to how mature the tooling is.
5. **Standalone observability and eval vendors are being acquired.** The remaining space for a small player is depth (rigor, guarantees, domain specificity), not breadth.

### 9.2 Project archetypes (ambition vs feasibility)

| # | Project archetype | Why it is timely | Feasibility for 1-3 people | Risks |
|---|---|---|---|---|
| A | **Forecast reliability platform**: TSFM ensemble (Chronos-2, TimesFM-2.5, TiRex, Toto; check licenses) vs tuned LightGBM and statistical baselines, leakage-aware backtests with bootstrap CIs, per-series routing, adaptive conformal intervals, label-free forecast-accuracy monitoring | The biggest documented gap is TSFM vs tuned GBM on real data, plus calibration under shift | High. Open weights, `fev`, AutoGluon and statsforecast/MAPIE exist; CPU/GPU-light inference | Crowded "forecasting SaaS" space. Differentiate on evaluation rigor and calibration, not raw accuracy. TimesFM-3 license |
| B | **Eval auditor for LLM/agent eval suites**: repeated trials, pass^k with CIs, broken-task detection, judge calibration with conformal risk control | Supported by OpenAI's SWE-bench audits, ABC, judge-reliability papers and MAPIE's 2026 roadmap | Medium-high. Needs LLM API budget and careful stats | Platforms (Braintrust, Arize/Dynatrace, Langfuse) may add similar features. Must be visibly more rigorous |
| C | **Calibrated document extraction**: field-level conformal abstention, straight-through-rate vs error curves, evaluation on degraded captures | PureDocBench shows a gap of about 12 points on real captures; the models are free | High | Commodity IDP market. Value lies in guarantees and evaluation, plus domain data access |
| D | **Honest TSAD harness**: one-liner baselines, VUS-PR, triviality and leakage checks, alert-budget metrics, optional TSFM detectors | Strong critique literature with conflicting FM evidence | High (cheap compute) | Narrower market. Best as a component of A |
| E | **TFM-vs-GBM decision service** for tabular data | TFMs top leaderboards; independence, shift, latency and licensing are open | High | Licensing (TabPFN-2.5 non-commercial); TabICLv2 is the safer open option |
| F | **Private-corpus retrieval evaluation and routing** | MTEB overfitting, LIMIT, the grep-vs-vector debate | Medium | Many RAG-eval tools exist. Needs a sharp wedge |

**Analyst view.** The most defensible ambitious-but-feasible choice is **A with the D and section 2 components**: a forecasting and anomaly reliability layer that is evaluation-first. B is a strong alternative for an LLM-centric portfolio. In both cases, the portfolio story is that the team does not trust leaderboards and measures on the user's data with guarantees. Every source in this report backs that story.

### 9.3 Anti-patterns to avoid

- Claiming SOTA on GIFT-Eval, OmniDocBench, MTEB or SWE-bench Verified as a headline. These benchmarks are leaky, saturated or deprecated.
- Building a generic LLM observability or tracing SaaS, a category now dominated by acquired incumbents.
- Training a new foundation model. That requires compute and data a small team lacks, and the margins at the top are within CIs.
- Using point-adjusted F1 in anomaly detection, or omitting one-liner and statistical baselines.
- Ignoring weight licenses. TimesFM-3 HF weights are reportedly non-commercial, as are TabPFN-2.5 and RealTabPFN.

---

## 10. Items explicitly UNVERIFIED or conflicting

- **Chronos-Bolt** speed and memory multipliers ("up to 250x faster, 20x less memory" is the commonly cited figure) and its license. Not confirmed this session.
- **TimesFM-3 license for the HF weights.** Sources conflict: a non-commercial license for the open weights versus commercial use via Google Cloud.
- **Toto 2.0 benchmark claims.** Datadog blog unreachable; vendor claim only.
- **Licenses** for TiRex, Moirai 2.0 weights and TabICLv2.
- **Decathlon metrics.** Article body not retrievable; claims come from snippets.
- **NannyML to Soda.** Only CB Insights. Galileo to Cisco, Helicone to Mintlify, Braintrust's round and the Humanloop details rest on aggregators.
- **Third-party TabArena claims** (Qlik blog) and the Elo numbers for TabPFN-3.5.
- **LIMIT numerical results** (secondary write-up only).
- **Coding tools abandoning semantic search** (anecdotal).
- **GIFT-Eval composition.** One snippet says "97 tasks from 55 datasets"; my recollection of the original paper is 23 datasets and 97 configurations. Confirm on the leaderboard.
- **The current #1 on the live GIFT-Eval, fev-bench, TIME and TabArena leaderboards** was not checked live. The HF Spaces timed out. All rankings above are from papers with stated snapshot dates.
- **Absence of evidence ≠ evidence of absence.** No public confirmation of conformal prediction in production at Uber, Amazon, Lyft or Meta was found. Internal use is possible but undocumented.

---

## Sources

### Time-series foundation models and benchmarks
- Chronos-2 paper: https://arxiv.org/abs/2510.15821 (HTML: https://arxiv.org/html/2510.15821v1)
- Chronos-2 HF card: https://huggingface.co/amazon/chronos-2 ; AutoGluon card: https://huggingface.co/autogluon/chronos-2
- AutoGluon Chronos-2 tutorial: https://auto.gluon.ai/dev/tutorials/timeseries/forecasting-chronos.html
- AutoGluon-Cloud TSFM tutorial: https://auto.gluon.ai/cloud/dev/tutorials/foundation_model.html
- AWS Japan blog (Chronos-2 on SageMaker with AutoGluon-Cloud): https://aws.amazon.com/jp/blogs/news/chronos-2-on-amazon-sagemaker-ai-with-autogluon-cloud/
- Decathlon case (AWS ML blog): https://aws.amazon.com/blogs/machine-learning/how-decathlon-runs-demand-forecasting-at-scale-with-chronos-2/
- Deutsche Bahn / Chronos on Bedrock Marketplace: https://aws.amazon.com/blogs/machine-learning/how-deutsche-bahn-redefines-forecasting-using-chronos-models-now-available-on-amazon-bedrock-marketplace
- fev-bench: https://arxiv.org/abs/2509.26468 (v2 HTML: https://arxiv.org/html/2509.26468v2) ; NeurIPS 2026 poster: https://neurips.cc/virtual/2026/poster/139547
- GIFT-Eval paper: https://arxiv.org/abs/2410.10393 ; repo/leaderboard notes: https://github.com/SalesforceAIResearch/gift-eval ; leaderboard: https://huggingface.co/spaces/Salesforce/GIFT-Eval
- TIME benchmark: https://arxiv.org/abs/2602.12147 ; https://proceedings.mlr.press/v306/qiao26g.html ; leaderboard: https://huggingface.co/spaces/Real-TSF/TIME-leaderboard
- TimesFM-3 (Google Research blog): https://research.google/blog/timesfm-3-a-zero-shot-foundation-model-for-multivariate-forecasting/
- BigQuery TimesFM 3.0: https://cloud.google.com/blog/products/data-analytics/bigquery-timesfm-3-0-with-multivariate-time-series-forecasting
- TimesFM repo: https://github.com/google-research/timesfm ; TimesFM-2.5 HF docs: https://huggingface.co/docs/transformers/model_doc/timesfm2_5
- TimesFM-2.5 coverage: https://www.marktechpost.com/2025/09/16/google-ai-ships-timesfm-2-5-smaller-longer-context-foundation-model-that-now-leads-gift-eval-zero-shot-forecasting/
- Moirai 2.0: https://arxiv.org/abs/2511.11698
- TiRex: https://arxiv.org/abs/2505.23719 ; https://huggingface.co/NX-AI/TiRex
- Toto / BOOM: https://arxiv.org/abs/2505.14766 ; Datadog press release: https://www.datadoghq.com/about/latest-news/press-releases/datadog-ai-research-launches-new-open-weights-ai-foundation-model-and-observability-benchmark/ ; Toto 2.0 blog: https://www.datadoghq.com/blog/ai/toto-2/
- TabPFN-TS: https://arxiv.org/abs/2501.02945 ; code: https://github.com/PriorLabs/tabpfn-time-series
- Meyer et al., leakage in TSFM evaluation: https://arxiv.org/abs/2510.13654
- CaFE, Beyond Static Leaderboards: https://arxiv.org/abs/2610.26251
- Position: domain-level benchmarks for TSFMs: https://proceedings.mlr.press/v306/syed26a.html
- How Foundational are Foundation Models for TS Forecasting?: https://arxiv.org/abs/2510.00742
- Position: Universal TSFMs rest on a category error: https://arxiv.org/html/2602.05287
- Complexity Router (FM vs specialist routing): https://arxiv.org/abs/2605.24381
- Forecasting Retail Sales at Every Grain: https://arxiv.org/abs/2610.25170
- Community M5 benchmark (TimesFM 3.0 / Chronos-2 vs LightGBM): https://github.com/kslukin/ts-forecast-bench ; https://github.com/umarhasany/time-series-forecasting-benchmark
- TW3Cast (router over fine-tuned TSFMs): https://arxiv.org/pdf/2609.28506 ; Timestral: https://arxiv.org/pdf/2610.37585 ; t0: https://arxiv.org/pdf/2609.24559

### Conformal prediction
- MAPIE docs: https://mapie.readthedocs.io/en/latest/ ; v1 release notes: https://mapie.readthedocs.io/en/latest/v1_release_notes.html ; PyPI: https://pypi.org/project/MAPIE/
- StatsForecast conformal: https://nixtlaverse.nixtla.io/statsforecast/docs/tutorials/conformalprediction.html
- NeuralForecast conformal: https://nixtlaverse.nixtla.io/neuralforecast/docs/tutorials/conformal_prediction.html
- Gentle Introduction to Conformal TS Forecasting: https://arxiv.org/abs/2511.13608
- CP Algorithms for TS Forecasting, Methods and Benchmark: https://arxiv.org/abs/2601.18509
- Conformal Prediction, A Data Perspective: https://arxiv.org/abs/2410.06494
- Applications of conformal regression on real-world industrial use cases (PMLR 2023): https://proceedings.mlr.press/v204/uddin23a/uddin23a.pdf
- Distribution-free process monitoring with CP: https://arxiv.org/pdf/2512.23602
- Hydrocarbon production forecasting with inductive CP: https://arxiv.org/pdf/2508.14078
- SCOPE, selective conformal pairwise LLM judging: https://arxiv.org/abs/2602.13110
- Randomized/bootstrapped conformal risk control for LLMs: https://arxiv.org/abs/2509.23007
- Conformal VLM-as-judge: https://arxiv.org/html/2604.25235v2
- Multi-expert CRC for pairwise judging: https://aclanthology.org/2026.emnlp-main.53.pdf
- Awesome Conformal Prediction (curated list): https://github.com/valeman/awesome-conformal-prediction
- Uber forecasting intro (prediction intervals, not CP): https://eng.uber.com/forecasting-introduction/

### Tabular foundation models
- TabArena: https://arxiv.org/abs/2506.16791
- TabPFN-2.5: https://arxiv.org/abs/2511.08667 ; HF: https://huggingface.co/Prior-Labs/tabpfn_2_5 ; Azure catalog: https://ai.azure.com/catalog/models/TabPFN-2.5
- TabPFN-3: https://arxiv.org/abs/2605.13986
- TabPFN-3.5: https://arxiv.org/abs/2609.17895
- TabICL: https://arxiv.org/abs/2502.05564 ; TabICLv2: https://arxiv.org/abs/2602.11139 ; https://proceedings.mlr.press/v306/qu26a.html
- C. Molnar, The state of Tabular Foundation Models (2026): https://mindfulmodeler.substack.com/p/the-state-of-tabular-foundation-models
- TFMs for credit risk review: https://arxiv.org/pdf/2605.18147
- Qlik blog (secondary claim): https://www.qlik.com/blog/results-for-tabular-machine-learning

### ML observability and label-free performance estimation
- NannyML performance estimation docs: https://nannyml.readthedocs.io/en/stable/how_it_works/performance_estimation.html
- PAPE paper: https://arxiv.org/abs/2401.08348
- Kivimäki et al. 2025 (CBPE generalization): https://arxiv.org/abs/2505.05295
- NannyML (CB Insights, acquisition note): https://www.cbinsights.com/company/nannyml
- WhyLabs and Apple (GeekWire): https://www.geekwire.com/2025/founders-at-seattle-startup-whylabs-join-apple-following-under-the-radar-acquisition ; WhyLabs OSS: https://github.com/whylabs/whylabs-oss
- Dynatrace to acquire Arize: https://www.dynatrace.com/news/press-release/dynatrace-to-acquire-arize/ ; completion: https://dynatrace.com/news/press-release/dynatrace-completes-acquisition-of-arize
- ClickHouse acquires Langfuse: https://clickhouse.com/blog/clickhouse-acquires-langfuse-open-source-llm-observability ; https://langfuse.com/blog/joining-clickhouse
- OpenAI to acquire Promptfoo: https://openai.com/index/openai-to-acquire-promptfoo/ ; https://promptfoo.dev/blog/promptfoo-joining-openai
- Consolidation aggregators (secondary): https://ai-evals.tools/editorial/llm-evals-observability-company-acquisitions ; https://www.developersdigest.tech/blog/llm-observability-acquisitions-2026
- Evidently: https://github.com/evidentlyai/evidently
- Unsupervised accuracy estimation: MaNo https://arxiv.org/abs/2405.18979 ; Confidence and Dispersity https://arxiv.org/abs/2510.02956 ; FRAP https://arxiv.org/html/2606.06335

### LLM and agent evaluation
- Agentic Benchmark Checklist: https://arxiv.org/abs/2507.02825
- OpenAI, Why we no longer evaluate SWE-bench Verified: https://openai.com/index/why-we-no-longer-evaluate-swe-bench-verified/
- OpenAI, Separating signal from noise in coding evaluations: https://openai.com/index/separating-signal-from-noise-coding-evaluations/
- Terminal-Bench: https://arxiv.org/abs/2601.11868 ; https://www.snorkel.ai/blog/terminal-bench-2-0/
- Anthropic, Demystifying evals for AI agents: https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents
- Reliability without Validity (LLM-as-judge): https://arxiv.org/abs/2606.19544
- Grading scale impact on LLM-as-judge: https://arxiv.org/abs/2601.03444
- Geometry of LLM-as-judge: https://arxiv.org/pdf/2606.03043
- Coin Flip Judge: https://arxiv.org/pdf/2606.13685

### Retrieval and reranking
- Qwen3 Embedding/Reranker: https://arxiv.org/abs/2506.05176 ; https://qwenlm.github.io/blog/qwen3-embedding
- Qwen3-VL-Embedding/Reranker: https://arxiv.org/pdf/2601.04720
- Voyage rerank-2.5: https://mongodb.com/company/blog/product-release-announcements/rerank-2-5-and-rerank-2-5-lite-instruction-following-rerankers
- The case against LLMs as rerankers: https://mongodb.com/company/blog/technical/case-against-llms-as-rerankers
- BRIGHT: https://arxiv.org/abs/2407.12883 ; reproducible baselines: https://arxiv.org/abs/2509.02558
- REARANK: https://arxiv.org/pdf/2505.20046 ; RaDeR: https://arxiv.org/pdf/2505.18405
- Theoretical Limitations of Embedding-Based Retrieval (LIMIT): https://arxiv.org/abs/2508.21038 ; https://iclr.cc/virtual/2026/poster/10007818
- Maintaining MTEB: https://arxiv.org/abs/2506.21182 ; RTEB: https://neurips.cc/virtual/2026/poster/139103 ; https://thenewstack.io/exploring-rteb-a-new-benchmark-to-evaluate-embedding-models/
- Arctic-Embed 2.0: https://arxiv.org/pdf/2412.04506
- ViDoRe V3: https://arxiv.org/abs/2601.08620 ; https://huggingface.co/blog/QuentinJG/introducing-vidore-v3
- Is Grep All You Need?: https://arxiv.org/abs/2605.15184

### Document AI
- LlamaIndex, OmniDocBench is saturated: https://www.llamaindex.ai/blog/omnidocbench-is-saturated-what-s-next-for-ocr-benchmarks
- LlamaIndex, olmOCR-Bench review: https://www.llamaindex.ai/blog/olmocr-bench-review-insights-and-pitfalls-on-an-ocr-benchmark
- OmniDocBench README: https://raw.githubusercontent.com/opendatalab/OmniDocBench/main/README.md
- PaddleOCR-VL: https://arxiv.org/abs/2510.14528 ; PaddleOCR-VL-1.6: https://arxiv.org/pdf/2606.03264
- PureDocBench: https://arxiv.org/abs/2605.07492
- UniKIE-Bench: https://arxiv.org/abs/2602.07038
- OCR or Not?: https://arxiv.org/html/2603.02789
- Invoice processing, vision vs text parsing: https://arxiv.org/abs/2509.04469
- ExtractBench Pro: https://arxiv.org/pdf/2611.33791

### Anomaly detection
- Wu and Keogh, flawed TSAD benchmarks: https://arxiv.org/abs/2009.13807 ; IEEE: https://ieeexplore.ieee.org/document/9835419
- Kim et al., Towards a Rigorous Evaluation of TSAD (AAAI 2022): https://ojs.aaai.org/index.php/AAAI/article/view/20680 ; https://arxiv.org/abs/2109.05257
- Sehili and Zhang 2023: https://arxiv.org/abs/2308.13068
- TSB-AD (NeurIPS 2024): https://proceedings.neurips.cc/paper_files/paper/2024/file/c3f3c690b7a99fba16d0efd35cb83b2c-Paper-Datasets_and_Benchmarks_Track.pdf ; repo: https://github.com/TheDatumOrg/TSB-AD
- TSB-AutoAD (PVLDB 2025): https://www.vldb.org/pvldb/vol18/p4364-liu.pdf
- When Foundation Models are One-Liners (ICLR 2026): https://iclr.cc/virtual/2026/poster/10010437
- Adaptation strategies for TSFMs in anomaly detection: https://arxiv.org/abs/2601.00446
- Post-PA metric stress test: https://arxiv.org/pdf/2607.11969
- TAB benchmark: https://arxiv.org/html/2506.18046v2
- macrOData (ADBench critique): https://arxiv.org/abs/2602.09329
- OutFormer: https://arxiv.org/abs/2602.03018 ; ICLAD: https://arxiv.org/abs/2603.19497 ; uLEAD-TabPFN: https://arxiv.org/html/2604.20255v1
