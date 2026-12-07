# R4: Open datasets for rigorous, reproducible evaluation, with licenses checked at the source

**As of:** 2026-12-07
**Purpose:** Choose datasets for an ambitious but feasible AI/ML SaaS portfolio project. Evaluation has to be reproducible and publishable, and it should not create licensing problems if the project later becomes commercial.
**Not legal advice.** Licenses are reported as stated by the primary source on the date checked. Read the license text yourself before you commit.

---

## 0. Method and verification legend

- **VERIFIED**: I read the license or terms on the primary source this session (dataset owner's page, repo LICENSE file, official catalog record, or Kaggle dataset metadata API for uploader-declared licenses).
- **PARTIAL**: I saw the license only in a secondary source, a search-result snippet of the primary page, or metadata, or the primary source is ambiguous.
- **UNVERIFIED**: I could not confirm the license or terms. Treat as unknown.

**Environment limits this session (they affect what could be verified):**
1. **Hugging Face pages timed out** on every attempt (dataset cards and the API). HF-hosted licenses (GIFT-Eval, Chronos datasets, FreshRetailNet-50K) are therefore PARTIAL. They come from search snippets of the HF pages, mirrors, or the linked GitHub and arXiv pages.
2. **Kaggle competition rules pages render with JavaScript** and returned no text. The exact data-use clauses for M5, Favorita, Rossmann, IEEE-CIS and similar competitions are UNVERIFIED. Kaggle's *dataset* metadata API did work, so uploader-declared licenses for Kaggle *datasets* (not competitions) are VERIFIED as declared.
3. **The shared web-search budget ran out partway through.** Later checks used direct fetches of known primary URLs only, so a few niche items stayed UNVERIFIED.

---

## 1. Executive summary

### 1.1 Green list: permissive, commercial use OK, results publishable (VERIFIED unless noted)

| Domain | Dataset | License | Why it's useful |
|---|---|---|---|
| Retail demand | **UCI Online Retail II** | CC BY 4.0 | 1.07M real transactions (2009-12 to 2011-12). Aggregate to SKU×day demand. |
| Retail demand | **FreshRetailNet-50K** (Dingdong) | CC BY 4.0 (**PARTIAL**: HF card seen via mirror and search) | 50k hourly store×SKU series with **stockout annotations**, for censored or latent demand. |
| Energy | **EIA-930 Hourly Electric Grid Monitor** | US public domain ("may use and/or distribute"); attribution requested | Live, hourly, BA-level demand plus EIA's own day-ahead forecast as a baseline. Gives contamination-free rolling evaluation. |
| Energy | **UCI ElectricityLoadDiagrams20112014** | CC BY 4.0 | 370 clients at 15-min resolution. The classic "Electricity" benchmark. |
| Energy | **London smart meters (UKPN Low Carbon London)** | CC BY (London Datastore) | 5,567 households, half-hourly, 2011-11 to 2014-02. |
| Web traffic | **Wikimedia pageviews dumps** | **CC0** | Hourly per-article views since 2015 and still updating. Build fresh, leak-free test windows. |
| Air quality | **UCI Beijing Multi-Site**, **UCI Air Quality** | CC BY 4.0 | Hourly, multi-site, with real missingness. |
| Pred. maintenance | **Backblaze Drive Stats** | Custom permissive: cite; "may sell derivative works"; "can not sell the data itself" | Real daily SMART data with failures. About 354k drives in Q2 2026. Updated quarterly. |
| Pred. maintenance | **NASA C-MAPSS / PCoE repository** | US Government work; data.nasa.gov says "License not specified"; acknowledgement requested | Standard RUL benchmark (FD001-FD004). |
| Anomaly detection | **NAB** | MIT (LICENSE.txt, © 2014-2024 Numenta) | 58 labeled real and artificial streams with a scoring protocol. |
| Anomaly detection | **SMD** (OmniAnomaly repo) | MIT (repo; no separate data license) | 28 machines × 38 metrics, 5 weeks of server telemetry. |
| Fraud / AML | **IBM AML (AMLworld)** | CDLA-Sharing-1.0 (Results explicitly unrestricted) | Large synthetic AML transaction graphs. |
| Fraud | **PaySim (Kaggle)** | CC BY-SA 4.0 | Synthetic mobile-money transactions. Share-alike applies only if you republish the data. |
| Fraud | **ULB Credit Card Fraud (Kaggle)** | ODbL (database) + DbCL (contents) as declared on Kaggle | Classic, heavily imbalanced, PCA-anonymised card data. |
| Search / ranking | **Amazon ESCI Shopping Queries** | Apache-2.0 | About 130k queries and 2.6M graded query-product judgments (US/ES/JP). |
| Search / ranking | **Wayfair WANDS** | MIT | 480 queries, 42,994 products, 233,448 graded judgments. |
| Document AI | **CORD** (receipts) | CC BY 4.0 | 1,000 public receipts (800/100/100) with OCR plus semantic labels. |
| Document AI | **DocLayNet** | CDLA-Permissive-1.0 | 80,863 pages, 11 layout classes, 6 document categories. |

### 1.2 Amber list: fine for non-commercial evaluation; don't redistribute; risky inside a paid SaaS

M5 (Kaggle competition terms), Favorita (Kaggle), Rossmann (Kaggle), MS MARCO (non-commercial research only), BEIR (mixed per-dataset licenses), Criteo Uplift (CC BY-NC-SA 4.0), Feedzai BAF (CC BY-NC-SA 4.0), Elliptic (CC BY-NC-ND 4.0), Olist (CC BY-NC-SA 4.0), RetailRocket (CC BY-NC-SA 4.0), LargeST (CC BY-NC 4.0), ETT (CC BY-ND 4.0), FUNSD (non-commercial research or education), XFUND (CC BY-NC-SA 4.0), GIFT-Eval and Chronos/fev data (aggregators with mixed upstream terms), TSB-AD and TSB-UAD (mixed upstream), Hillstrom (no license stated), UCR Anomaly Archive (no license stated), PeMS (free registration; PeMS-specific terms not verified), ENTSO-E (custom terms, not CC BY).

### 1.3 Red list: avoid for a SaaS project

Dominick's (Kilts Center: academic research only, registration), RVL-CDIP (Legacy Tobacco Document Library copyright), REES46 eCommerce behaviour (Kaggle: "Data files © Original Authors"), SMAP/MSL Kaggle copy ("Data files © Original Authors"; the code is Apache-2.0), SROIE and Yahoo S5 (terms UNVERIFIED).

---

## 2. License primer: what "derived evaluation results are fine" means per license family

| License family | Use for internal evaluation | Publish metrics, plots, leaderboards | Publish per-item predictions or processed splits | Commercial SaaS use |
|---|---|---|---|---|
| CC0 / US public domain (Wikimedia pageviews, EIA) | Yes | Yes | Yes | Yes (EIA asks for "Source: U.S. Energy Information Administration (date)") |
| CC BY 4.0 / MIT / Apache-2.0 | Yes | Yes (attribute) | Yes (attribute, note changes) | Yes |
| CC BY-SA 4.0 (PaySim) / ODbL (ULB) | Yes | Yes | Republished adapted data must stay under the same share-alike license | Yes |
| CDLA-Permissive-1.0 / CDLA-Sharing-1.0 | Yes | Yes. **Both say: "This Agreement imposes no obligations or restrictions on Your Use or Publication of Results"**, where Results may hold at most a de minimis portion of the Data | Permissive: any license plus a copy of the CDLA text. Sharing: must stay under CDLA-Sharing | Yes |
| CC BY-ND 4.0 (ETT, Elliptic is NC-ND) | Yes | Yes (metrics are not adapted material) | **No: you cannot share adapted versions** (resampled, cleaned, re-split) | ND alone yes; NC-ND no |
| CC BY-NC(-SA) 4.0 (Criteo, BAF, LargeST, Olist, RetailRocket, XFUND) | Non-commercial only | Usually fine in a non-commercial portfolio or paper | NC (+SA) | **Not in a revenue-generating product.** CC 4.0 defines NonCommercial as "not primarily intended for or directed towards commercial advantage or monetary compensation" |
| Kaggle competition data (M5, Favorita, Rossmann, IEEE-CIS…) | Per each competition's rules (**text UNVERIFIED this session**) | Scores and write-ups are routinely published | Don't re-host the raw files | Treat as non-commercial unless the rules say otherwise |
| "No license stated" (Hillstrom, UCR Anomaly, SMD data, NAB raw sources) | De facto widely used in research | Generally done in papers | Risky to re-host | Unclear: get permission or keep it to research and demo |

**Rules of thumb for a portfolio SaaS:**
1. Run the *product's* default demos and benchmarks on the Green list.
2. Use Amber datasets only for **"academic comparability" tables** (for example "our method vs. published M5 results"), loaded by the user from the original source. Don't bundle them.
3. Never re-host raw data you didn't create unless the license is CC0, CC BY, MIT, Apache, CDLA or ODbL. Keep notices and attribution.

---

## 3. Retail demand forecasting

| Dataset | License (status) | Size | Granularity | Derived results OK? | Gotchas |
|---|---|---|---|---|---|
| **M5 (Walmart)**, Kaggle "M5 Forecasting - Accuracy/Uncertainty" | **Kaggle competition rules, text UNVERIFIED** (JS-rendered page). The organizers' Competitors' Guide (verified) has **no data license**. The M5-methods repo has no LICENSE file. A third-party project reports the rules "allow competition, academic and non-commercial use and do not allow redistribution" (secondary, UNVERIFIED). | 3,049 products, 3 categories, 7 departments, 10 stores in 3 states. 30,490 bottom-level series, **42,840 series across 12 hierarchy levels**. 2011-01-29 to 2016-06-19 (1,941 days) plus 28-day test (VERIFIED from guide) | Daily unit sales, plus calendar/events/SNAP and weekly prices | Metrics: yes (huge published literature). Raw data: don't redistribute | (a) A **Zenodo copy (10.5281/zenodo.12636070) labels it CC BY 4.0** with creator "Kaggle" and description "Taken over from Kaggle". That label was chosen by the uploader and does not override Kaggle's terms. (b) M5 is in GluonTS and in the **GIFT-Eval pre-training corpus**, so foundation-model zero-shot scores on M5 may be contaminated. (c) Commercial use is unclear. Use M5 only for academic comparability. |
| **Corporación Favorita** (Kaggle 2017; also the "Store Sales" getting-started competition) | Kaggle competition rules, **UNVERIFIED** | Ecuadorian grocery chain, item×store daily sales (size not re-verified) | Daily | Metrics yes; don't redistribute | Also in the **GIFT-Eval pretrain set** ("Favorita Sales/Transactions" under LOTSA_Others), so there is a contamination risk for TSFMs. |
| **Rossmann Store Sales** (Kaggle 2015) | Kaggle competition rules, **UNVERIFIED** | ~1,115 stores (not re-verified) | Daily | Metrics yes | Many re-uploads on OpenML, HF and GitHub carry uploader-chosen licenses that don't transfer rights. |
| **UCI Online Retail II** | **CC BY 4.0, VERIFIED** | 1,067,371 rows. 2009-12-01 to 2011-12-09 | Transaction-level (invoice timestamp, StockCode, qty, price, customer, country) | Yes, including commercial | UK online gift retailer. Includes returns/cancellations (negative qty) and wholesale customers. Intermittent demand when aggregated. Good for hierarchical (country→SKU) and intermittent-demand evaluation. |
| **FreshRetailNet-50K** (Dingdong-Inc, 2025) | **CC BY 4.0, PARTIAL.** The HF card text "licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)" was seen via a mirror card and search snippet. The official HF page was unreachable. Baseline code is Apache-2.0 (VERIFIED). | **50,000 store×product series, 898 stores, 18 cities, 863 perishable SKUs** (arXiv 2505.16319, VERIFIED). ~90 days per one secondary source (UNVERIFIED) | **Hourly** sales plus hourly stock status. Covariates: discounts, precipitation, calendar | Yes if CC BY confirmed | The only large open retail set with **verified stockout labels**, so censored-demand recovery is a strong portfolio angle. Sibling **FreshRetailNet-LT** is also listed as cc-by-4.0 (PARTIAL). Confirm on the official HF card. |
| **Olist Brazilian E-commerce** (Kaggle) | **CC BY-NC-SA 4.0, VERIFIED** (Kaggle metadata) | ~100k orders, 2016-2018. 126 MB | Order-level | Non-commercial only | NC-SA. Good for multi-table analytics demos, not for a paid product. |
| **RetailRocket** (Kaggle) | **CC BY-NC-SA 4.0, VERIFIED** | ~0.99 GB of events | Event-level (view/cart/purchase) | Non-commercial only | Recsys-oriented. |
| **REES46 "eCommerce behavior data"** (Kaggle) | **"Data files © Original Authors", VERIFIED** (i.e., no open license) | 14.7 GB, Oct 2019 to Apr 2020 | Event-level | Unclear | Avoid for SaaS. |
| **Dominick's Finer Foods** (Chicago Booth Kilts Center) | **Academic research only, PARTIAL.** The manual states "provided for academic research purposes only" and requires acknowledging Kilts (seen via search snippet of the primary manual) | Monash lists 115,704 weekly series | Weekly | Academic only | **License-laundering trap:** Monash re-distributes a Dominick series set on Zenodo, and Monash Zenodo records are labelled CC BY 4.0 (see §5). Upstream terms still apply. |
| **dunnhumby "Source Files"** (Complete Journey, Breakfast at the Frat, etc.) | **UNVERIFIED.** The page shows no terms. Footer "Terms and Conditions" not read | Complete Journey: ~2,500 households, 2 years | Transaction / weekly | Unclear | Marketed for "classroom" and "academic research", so assume non-commercial. |

**Recommendation (retail):** Build the product's flagship forecasting demo on **Online Retail II plus FreshRetailNet-50K** (both CC BY) and **Wikipedia pageviews** (CC0, very large scale). Offer M5 as a "bring your own Kaggle download" comparability benchmark with the official WRMSSE/WSPL metrics. Don't ship the M5 files.

---

## 4. Energy load, traffic, web traffic, air quality

| Dataset | License (status) | Size | Granularity | Derived results OK? | Gotchas |
|---|---|---|---|---|---|
| **UCI ElectricityLoadDiagrams20112014** | **CC BY 4.0, VERIFIED** | 370 clients × 140,256 timestamps | **15-min kW** (2011-2014) | Yes | Clients created after 2011 have leading zeros. The widely used "Electricity (321 hourly series, 2012-2014)" is a derived aggregation (Monash/Zenodo CC BY 4.0, VERIFIED). |
| **EIA-930 Hourly Electric Grid Monitor** (US EIA) | **Public domain, VERIFIED.** "U.S. government publications are in the public domain…" and "may use and/or distribute any of our data". Acknowledgement requested; logo is trademarked | Lower-48 balancing authorities, 13 regions plus US total. Data from 2015-07-01; generation by fuel and interchange from 2018-07-01 | **Hourly** demand, **day-ahead demand forecast**, net generation by source, interchange, CO₂ estimates | Yes, including commercial | **Best "live" benchmark.** It includes the operators' own day-ahead forecast as a strong baseline, and new data arrives continuously for leak-free rolling-origin evaluation. Expect data-quality issues: BA reporting gaps, retired BAs, time-zone conventions (hour-ending, local time). |
| **London smart meters (UKPN Low Carbon London)** | **CC BY, VERIFIED** (London Datastore → CC BY 4.0) | 5,567 households | Half-hourly kWh, 2011-11 to 2014-02 | Yes | Also in Monash and the GIFT-Eval pretrain corpus (contamination). |
| **BuildingsBench / Buildings-900K** (NREL) | **CC BY 4.0 for the dataset, PARTIAL** (data.gov record via search snippet; the NREL page was unreachable). Code BSD-3 (PARTIAL) | ~900k **simulated** buildings plus 7 real-building evaluation sets | Hourly | Yes for the synthetic part | The 7 real evaluation sets (BDG-2, Low Carbon London, SMART, IDEAL, etc.) carry their own licenses, which I did not verify. |
| **ETT (Electricity Transformer Temperature)** | **CC BY-ND 4.0, VERIFIED** (repo LICENSE) | 2 transformers (ETT-small), 2016-07 to 2018-07. 70,080 points per minute-level file (= 15-min) | 15-min and hourly | Metrics yes. **Do not redistribute modified versions** | ND is easy to miss. Re-sampled or cleaned ETT files on HF may breach it. Also part of GIFT-Eval's test set. |
| **ENTSO-E Transparency Platform** | **Custom terms, not CC BY, PARTIAL.** ENTSO-E's 2019 note says users "no longer have to seek permission" to reuse TSO-owned data, but a secondary source citing the 2023 Terms says only data on a "free re-use" list is open, with extra limits on commercial use for some TSOs | Pan-European load, generation, prices | Hourly / 15-min | Research yes; commercial must be checked | Check the current Terms of Use and free re-use list before commercial use. Open Power System Data documents the ambiguity. |
| **Caltrans PeMS** | **UNVERIFIED for PeMS-specific terms.** Free account registration required (VERIFIED). Caltrans site content is "considered in the public domain… unless otherwise indicated" (VERIFIED, general site conditions) | Statewide loop detectors | 5-min raw | Research yes | The LargeST datasheet points commercial users back to PeMS (PARTIAL). |
| **LargeST** (NeurIPS 2023 D&B) | **CC BY-NC 4.0, VERIFIED.** Code MIT | 8,600 CA sensors, 2017-2021. SD/GBA/GLA subsets | 5-min (per GIFT-Eval table) | Non-commercial | Included in **GIFT-Eval pretrain** corpus. |
| **Traffic (hourly), Monash/LSTNet** | **CC BY 4.0 on Zenodo, VERIFIED** | 862 series, 2015-2016 | Hourly road occupancy (SF Bay Area, from PeMS) | Yes per Zenodo label | Upstream is PeMS (see above). |
| **Wikimedia pageviews dumps** | **CC0, VERIFIED** ("All Analytics datasets are available under the Creative Commons CC0 dedication"; the legal page adds "unless otherwise specified") | Every Wikimedia project/article. ~40 MB gzip per hourly file (Jan 2024) | **Hourly** (one file per hour); current definition from May 2015 | Yes | **The best foundation for a fresh, contamination-free web-traffic benchmark.** You pick the articles and a test window after model training cutoffs. Kaggle's 2017 Web Traffic competition (145,063 daily series, 2015-07-01 to 2017-09-10) is mirrored on Monash Zenodo as CC BY 4.0 (VERIFIED). "Wiki-Rolling" is in the GIFT-Eval pretrain set. |
| **UCI Beijing Multi-Site Air Quality** | **CC BY 4.0, VERIFIED** | 420,768 rows, 12 sites, 2013-03-01 to 2017-02-28 | Hourly | Yes | Real missingness. Weather covariates included. Beijing air-quality data also appears in GIFT-Eval pretrain. |
| **UCI Air Quality** (Italian city) | **CC BY 4.0, VERIFIED** | 9,358 rows, 2004-03 to 2005-02 | Hourly | Yes | Small. Sensor drift. Missing values coded as -200. |
| **OpenAQ** | **Per-provider licenses, VERIFIED.** Sources use "Creative Commons licenses or open government licenses, and sometimes… bespoke terms". Attribution to OpenAQ required. API terms forbid building products that "substantially duplicate or directly compete with" OpenAQ | Global, multi-provider | Mostly hourly | Yes, subject to provider terms | Per-provider terms make a commercial pipeline fiddly. Self-host or check each provider. |

---

## 5. Benchmark aggregators: Monash, GIFT-Eval, Chronos / fev

| Aggregator | Stated license (status) | Contents | Key gotchas |
|---|---|---|---|
| **Monash Time Series Forecasting Archive** (forecastingdata.org, Zenodo community "forecasting") | **Zenodo records: CC BY 4.0, VERIFIED** on sampled records: Electricity Hourly (4656140), Kaggle Wikipedia Web Traffic Daily (4656080), Traffic Hourly (4656132). **But** forecastingdata.org says "All datasets are intended to use only for research purpose" (VERIFIED) | ~30 dataset families: M1/M3/M4, Tourism, Electricity, Traffic, London smart meters, Dominick, Kaggle web traffic, Car Parts, Hospital, etc. | **Re-licensing does not remove upstream terms.** Dominick (academic only) and Kaggle-competition data are wrapped as CC BY 4.0. For commercial use, rely only on Monash datasets whose upstream is itself open (e.g., UCI Electricity, Wikipedia-derived, PeMS-derived, US Births). |
| **GIFT-Eval** (Salesforce, arXiv 2410.10393) | **HF dataset tagged apache-2.0, PARTIAL** (search snippets; HF page unreachable). GitHub code Apache-2.0. README: "intended for research purposes only" (VERIFIED). The paper has **no per-dataset license table** (VERIFIED: Appendix D/E list sources only) | **23 datasets, >144k series, ~177M points, 7 domains, 10 frequencies, 97 dataset×frequency×horizon configs.** Separate **non-leaking pretraining set (~230B points)** (VERIFIED) | Test set includes **ETT (CC BY-ND)**, **Recruit Restaurant (Kaggle competition)**, M4/Monash sets, BizITObs, Bitbrains, Loop Seattle, SZ-Taxi, Solar, UCI Electricity, etc. The Apache-2.0 tag on the repo cannot relicense those. Pretrain corpus includes **M5, Favorita, LargeST (CC BY-NC), London smart meters, BDG-2, Wiki-Rolling, PEMS** (VERIFIED from Table 14), so evaluating *other* TSFMs on those datasets is contaminated. Publishing GIFT-Eval scores is normal practice (public leaderboard). |
| **Chronos datasets / fev-bench** (Amazon / AutoGluon) | `autogluon/chronos_datasets` license field **"other", PARTIAL.** `chronos_datasets_extra` builder script assigns **per-config licenses**, e.g. "CC BY-ND 4.0" for ETT and "Database Contents License (DbCL) v1.0" for Brazilian temperature (PARTIAL, search snippet). `fev` code Apache-2.0 and "research code" (VERIFIED) | fev-bench: **100 tasks, 46 with covariates, 7 domains** (arXiv 2509.26468, VERIFIED). Data hosted on HF (`chronos_datasets`, `fev_datasets`) | Chronos-2's model card names the chronos_datasets collection as training data (PARTIAL), so zero-shot Chronos results on those series are not out-of-sample. Check each config's license before re-hosting. |

**Rigour recommendation:** To claim "zero-shot" or "foundation-model" performance credibly, hold out **time windows after model release dates** on continuously updated public-domain or CC0 sources (EIA-930, Wikimedia pageviews, Backblaze quarterly drops). Use GIFT-Eval or fev-bench for comparability with published leaderboards, but report the contamination caveats.

---

## 6. Predictive maintenance

| Dataset | License (status) | Size | Granularity | Derived results OK? | Gotchas |
|---|---|---|---|---|---|
| **NASA C-MAPSS** (PCoE) | **US Government work; no explicit license.** data.nasa.gov: "License not specified". catalog.data.gov: accessLevel "public" (VERIFIED). PCoE repository: users "requested to acknowledge" the repository and donors, and "employ the data at their own risk" (VERIFIED). Sibling PHM08 record lists rights as usa.gov/government-works (VERIFIED) | FD001 100/100, FD002 260/259, FD003 100/100, FD004 248/249 train/test trajectories. 26 columns | Per-cycle multivariate run-to-failure (simulated) | Yes (cite) | Simulated. Heavily benchmarked and close to saturated. Test RUL label conventions vary across papers, so state your protocol (piece-wise linear RUL cap, etc.). |
| **N-CMAPSS / "Turbofan Engine Degradation Simulation-2"** (PCoE #17) | Same PCoE terms (VERIFIED repository listing) | Large; realistic flight profiles | High-rate flight data | Yes (cite) | The PHM Society 2021 challenge used a subset. PHM Society's own data terms are **UNVERIFIED**. |
| **Other PCoE sets**: IMS bearings, FEMTO bearings, Li-ion batteries, milling | Same PCoE acknowledgement terms (VERIFIED) | Varies | Varies | Yes (cite) | FEMTO originates from FEMTO-ST and IMS from U. Cincinnati, so cite the donors. |
| **Backblaze Drive Stats** | **Custom permissive, VERIFIED:** "Cite Backblaze as the source", "solely responsible", "You may sell derivative works based on the data", "You can not sell the data itself" | Q2 2026: 354,415 drives in service. Lifetime: 558M drive-days, 21,609 failures, AFR 1.41% | **Daily** per-drive SMART snapshot (one CSV per day), since 2013. Quarterly releases | Yes, including commercial derivative works | Real fleet data with extreme class imbalance and model-mix drift. **Ideal for a commercial PdM SaaS demo** with rolling evaluation on new quarters. |
| **AI4I 2020 Predictive Maintenance** (UCI) | **CC BY 4.0, VERIFIED** | 10,000 rows, 6 features | Point-in-time (synthetic) | Yes | **Synthetic**, so it's easy. Fine for a UI demo, weak for a rigour claim. |
| **PHM Society Data Challenges** (various years) | **UNVERIFIED** | Varies | Varies | Unknown | Check each year's page. |

---

## 7. Anomaly detection

| Dataset | License (status) | Size | Granularity | Derived results OK? | Gotchas |
|---|---|---|---|---|---|
| **NAB (Numenta Anomaly Benchmark)** | **MIT, VERIFIED.** LICENSE.txt "Copyright 2014-2024 Numenta Inc." The data README gives sources (AWS CloudWatch, NYC TLC taxi, MnDOT traffic, Twitter mentions) but **no separate data license** | 58 time-series files plus labels plus scoring code | Mixed (5-min etc.) | Yes | Older forks and mirrors describe NAB data as **AGPL-3.0**, the historical license. The current upstream is MIT. Wu & Keogh criticise NAB labels as flawed or trivial, so pair it with a harder benchmark. Twitter-derived series may carry platform-terms questions (UNVERIFIED). |
| **UCR Time Series Anomaly Archive** (Wu & Keogh; KDD Cup 2021 / Hexagon ML) | **No license stated, VERIFIED absence** (download on UCR page; no citation requirement listed for the anomaly archive) | **250 univariate series**, each with exactly one anomaly after a given train/test cut | Varies | Results routinely published | No explicit grant, so don't re-host. Designed to avoid trivial anomalies, which makes it good for rigour. |
| **SMD (Server Machine Dataset)**, OmniAnomaly repo | **Repo MIT, VERIFIED. No separate data license** | 28 machines × 38 dims, 5 weeks. Train 708,405 / test 708,420 points. Point labels plus interpretation labels | Minute-level (not stated on the page) | Yes | Point-adjust evaluation inflates scores. Use range-aware or VUS metrics (TSB-AD argues this). |
| **SMAP / MSL** (NASA JPL telemanom) | **Code Apache-2.0, VERIFIED.** The repo names no separate data license. The Kaggle mirror says "Data files © Original Authors" (VERIFIED) | 82 channels, 105 labeled anomaly sequences, ~496k values | Telemetry, anonymised in time | Results published widely | Known label and triviality issues. Unclear data license. |
| **TSB-AD** (TheDatumOrg, 2024) | **Curation and preprocessing Apache-2.0, VERIFIED.** Per-dataset licenses are on the project homepage (unreachable, so **PARTIAL**). Asks users to cite original sources | **1,070 curated series from 40 datasets** (TSB-AD-U / TSB-AD-M) | Mixed | Yes for metrics | The best "rigorous" AD benchmark today (VUS-PR etc.). Constituent licenses vary: some upstreams, e.g. Yahoo, are restricted. Filter by license before shipping. |
| **TSB-UAD** (older) | **Code Apache-2.0, VERIFIED. Data terms not stated** | 12,686 series (README; counts don't reconcile) | Mixed | Metrics yes | Includes Yahoo, NASA, MIT-BIH and synthetic transforms. Superseded by TSB-AD. |
| **SKAB** (Skoltech) | **GPL-3.0, VERIFIED** (repo) | 34-35 CSV experiments, 8 sensors, anomaly and changepoint labels | Sub-second testbed (rate not stated) | Yes | GPL on data is unusual. Using it for evaluation is fine, but re-hosting carries copyleft. Real physical testbed. |
| **Yahoo S5 (Webscope)** | **UNVERIFIED** (Webscope host unreachable) | 367 series (commonly cited; not re-verified) | Hourly | Unknown | Webscope datasets generally need an access agreement. Treat as research-only until verified. |

---

## 8. Fraud / financial crime

| Dataset | License (status) | Size | Granularity | Derived results OK? | Gotchas |
|---|---|---|---|---|---|
| **PaySim (Kaggle "ealaxi/paysim1")** | **CC BY-SA 4.0, VERIFIED** (Kaggle metadata). Simulator code GPL-3.0 (VERIFIED) | 493.5 MB CSV (~6.4M rows widely reported, UNVERIFIED) | Transaction steps (hourly "step") | Yes, commercial OK; SA applies to republished adapted data | **Synthetic.** Fraud label strongly tied to the transaction type and the balance-emptying pattern, so models score near-perfect. Not a credible rigour benchmark on its own. |
| **ULB Credit Card Fraud (Kaggle "mlg-ulb/creditcardfraud")** | **Declared on Kaggle: "Database: Open Database, Contents: Database Contents"** (ODbL + DbCL), VERIFIED as declared. OpenML #1597 lists licence "Public". Citation of ULB/Worldline papers requested | 150.8 MB (284,807 tx / 492 frauds widely reported, UNVERIFIED) | Transaction-level (2 days, Sept 2013 is widely reported, UNVERIFIED) | Yes | PCA-anonymised features (V1-V28) limit explainability demos. Use PR-AUC, not ROC-AUC. |
| **Feedzai Bank Account Fraud (BAF) suite, NeurIPS 2022** | **CC BY-NC-SA 4.0, VERIFIED** (Kaggle). Repo code Apache-2.0 with "For commercial uses of the code please contact" Feedzai | **6 variants × 1M rows**. 1.36 GB | Application-level, with month column | Non-commercial only | Excellent for **fairness plus temporal drift** evaluation, but NC-SA rules out a paid SaaS. |
| **IBM AML (AMLworld)** | **CDLA-Sharing-1.0, VERIFIED** (GitHub README and Kaggle). Code Apache-2.0 | Kaggle bundle 41.6 GB (HI/LI × Small/Medium/Large) | Transaction graph | **Yes: CDLA "imposes no obligations or restrictions on… Publication of Results"** | Synthetic but realistic laundering patterns (GNN-friendly). The best commercially usable fraud/AML benchmark found. |
| **Elliptic Bitcoin** (Kaggle) | **CC BY-NC-ND 4.0, VERIFIED** | 697 MB | Transaction graph, 49 time steps | Non-commercial; no adapted redistribution | Avoid for SaaS. |
| **IEEE-CIS Fraud Detection** (Kaggle competition) | Competition rules, **UNVERIFIED** | n/a | n/a | n/a | Treat as competition or non-commercial only. |

---

## 9. Search / ranking

| Dataset | License (status) | Size | Derived results OK? | Gotchas |
|---|---|---|---|---|
| **Amazon ESCI Shopping Queries** | **Apache-2.0, VERIFIED** ("This project is licensed under the Apache-2.0 License") | Reduced (Task 1): **48,300 queries, 1,118,011 judgments**. Full: **130,652 queries, ~2.62M judgments**. Locales US/ES/JP. Labels: Exact/Substitute/Complement/Irrelevant | Yes, including commercial | The README's totals disagree slightly (2,621,738 vs 2,621,288). Product text is Amazon catalog content released under the repo license. |
| **Wayfair WANDS** | **MIT, VERIFIED** | 42,994 products, 480 queries, 233,448 judgments (Exact/Partial/Irrelevant) | Yes | Small query set but dense judgments. Pairs well with ESCI. |
| **MS MARCO** (passage/doc ranking, ORCAS) | **Non-commercial research only, VERIFIED.** "intended for non-commercial research purposes only" and "made available free of charge without extending any license or other intellectual property rights"; "we may not own the underlying rights in the documents" | Passages 8.8M. Docs 3.2M. ORCAS 20M clicks | Research papers yes; **commercial no** | Fine for a non-commercial portfolio leaderboard, but don't bake into a paid product. Many embedding models are trained on it, so it is contaminated for zero-shot claims. |
| **BEIR** | **Code Apache-2.0. Datasets mixed, VERIFIED.** BEIR states it does not "vouch for their quality or fairness, or claim that you have license to use the dataset". Per paper Appendix E: NQ, FEVER and DBPedia "CC BY-SA 3.0"; HotpotQA "CC BY-SA 4.0"; ArguAna and Touché "CC BY 4.0"; CQADupStack "Apache License 2.0"; SCIDOCS "GNU GPL v3.0"; **SciFact "CC BY-NC 2.0"**; TREC-COVID "Dataset License Agreement"; MS MARCO non-commercial; NFCorpus, FiQA, Quora and Climate-FEVER "not reported"; BioASQ, Signal-1M, TREC-NEWS and Robust04 not public (copyrighted archives) | 18-19 datasets | Metrics yes | For a commercial-clean subset use ArguAna, Touché, HotpotQA, NQ, FEVER, DBPedia, CQADupStack and SCIDOCS (SA/GPL obligations only if you redistribute data). Exclude MS MARCO, SciFact and the "not reported" sets. |

---

## 10. Churn / uplift (causal)

| Dataset | License (status) | Size | Derived results OK? | Gotchas |
|---|---|---|---|---|
| **Criteo Uplift Prediction** | **CC BY-NC-SA 4.0, VERIFIED** | v1: 25,309,483 rows (459 MB). **v2.1 "unbiased": 13,979,592 rows (297 MB)**. 12 anonymised features f0-f11, treatment, exposure, visit, conversion. Treatment ratio ≈0.85. Visit ≈4.7%, conversion ≈0.29% (v2.1) | Non-commercial only | **v1 has a documented leak** ("Non uniformity of the incrementality level across advertisers…"), so use v2.1. NC-SA blocks commercial SaaS use. |
| **Hillstrom MineThatData E-mail** | **No license stated, VERIFIED absence** on the original 2008 blog post | 64,000 customers. 3 randomised arms (Mens email / Womens email / no email). Outcomes: visit, conversion, spend (2 weeks) | Results published widely; rights unclear | Small. Re-hosted by uplift libraries, but the original grants no license. Ask the author for commercial use. |
| **Churn sets** (IBM Telco sample, KKBox Kaggle competition, etc.) | **UNVERIFIED** | n/a | n/a | No verified open, real churn dataset was found this session. For a commercial churn demo, consider simulated data or **Online Retail II-derived churn labels (CC BY 4.0)**, defining churn as no purchase in N days. |

---

## 11. Document AI

| Dataset | License (status) | Size | Derived results OK? | Gotchas |
|---|---|---|---|---|
| **FUNSD** | **Non-commercial, VERIFIED.** "Use of the FUNSD Dataset is solely for non-commercial, research and educational purposes." Images from RVL-CDIP, "governed by a copyright". 18+ only | 199 forms. 31,485 words. 9,707 entities. 5,304 relations | Research only | Tiny (score variance is high). Not usable in a paid product. |
| **CORD** (Clova AI receipts) | **CC BY 4.0, VERIFIED** | Public release: **1,000 receipts (800/100/100)**. The paper claims 11k+ but only 1k is public | Yes, including commercial | Some classes removed "due to Indonesian legal issues". Indonesian receipts. |
| **SROIE** (ICDAR 2019) | **UNVERIFIED** (RRC portal TLS error; registration-based) | 1,000 scanned receipts. 3 tasks: text localisation, OCR, key information extraction (VERIFIED from arXiv 2103.10213) | Unknown | Many GitHub re-uploads with unclear rights. Avoid bundling. |
| **XFUND** (multilingual FUNSD-style) | **CC BY-NC-SA 4.0, VERIFIED** | 7 languages (ZH, JA, ES, FR, IT, DE, PT) | Non-commercial | NC-SA. |
| **DocLayNet** (IBM) | **CDLA-Permissive-1.0, VERIFIED** (LICENSE) | 80,863 pages (69,375 / 6,489 / 4,999). 11 classes. 6 categories (financial, scientific, laws, tenders, manuals, patents) | Yes. CDLA "Results" unrestricted | The best commercially usable layout benchmark found. |
| **RVL-CDIP** | **No standalone license, VERIFIED.** It points to the Legacy Tobacco Document Library copyright page | 400k images, 16 classes | Research use common | Underlying tobacco-litigation documents. Avoid in commercial products. |
| **PubLayNet** | **UNVERIFIED** (LICENSE.md not read). Images come from PMC OA "commercial use collection" | Large (not re-verified) | Likely | Verify LICENSE.md (commonly reported as CDLA-Permissive). |
| **VRDU** (Google) | **UNVERIFIED** (no LICENSE file visible; repo archived) | Registration Forms (DOJ FARA) plus Ad-buy forms (FCC). STL/MTL/UTL tasks | Unknown | The underlying documents are US-government public filings, but the annotation license was not found. |

---

## 12. Cross-cutting gotchas

1. **Re-uploads don't carry rights.** Kaggle, HF, Zenodo and OpenML uploaders choose a license label themselves. Examples: M5 on Zenodo labelled CC BY 4.0 with "Taken over from Kaggle"; Monash wrapping Dominick's as CC BY 4.0; GIFT-Eval tagged Apache-2.0 while containing CC BY-ND (ETT) and Kaggle-competition series. Trace each dataset to the **original owner's** terms.
2. **Competition data ≠ open data.** Kaggle competition sets (M5, Favorita, Rossmann, IEEE-CIS, Web Traffic) are governed by per-competition rules, generally limited to competition plus non-commercial or academic use (exact text UNVERIFIED here). Publishing your scores is normal. Re-hosting files is not.
3. **"ND" is easy to miss.** ETT (CC BY-ND) and Elliptic (CC BY-NC-ND) prohibit sharing *adapted* data. A pre-processed, windowed or cleaned release of your benchmark splits would breach them, even though publishing metrics is fine.
4. **Non-commercial means a paid SaaS can't use the data in the product.** That includes Criteo, BAF, LargeST, MS MARCO, FUNSD, XFUND, Olist, RetailRocket, SciFact and Elliptic. Using them for a public, non-commercial portfolio benchmark page is the normal academic pattern. Tying them into a paid product's onboarding or default models is not.
5. **CDLA's "Results" carve-out is your friend.** IBM AML (CDLA-Sharing) and DocLayNet (CDLA-Permissive) explicitly put no obligations on publishing results of computational use.
6. **Foundation-model contamination.** GIFT-Eval's pretrain corpus explicitly includes M5, Favorita, LargeST, London smart meters, BDG-2, Wiki-Rolling and PEMS. Chronos models were trained on `chronos_datasets`. MS MARCO is in most embedding models' training data. For credible zero-shot claims, evaluate on **fresh time windows** from EIA-930, Wikimedia pageviews and Backblaze, after the model's release date.
7. **Label quality and metric traps.** NAB, Yahoo and SMAP/MSL are criticised for trivial or mislabeled anomalies, and SMD results are inflated by point-adjust scoring. Use UCR Anomaly or TSB-AD with VUS-PR or range-based F1. PaySim is near-trivially separable. Criteo v1 leaked, so use v2.1.
8. **Attribution chores.** EIA wants "Source: U.S. Energy Information Administration (date)". NASA PCoE asks for acknowledgement of the repository and donors. Backblaze requires citation. OpenAQ requires attribution to OpenAQ plus the original providers. CC BY requires attribution plus a change notice.

---

## 13. Suggested "commercial-clean" evaluation stacks per project idea

| Project idea | Primary (commercial-clean) eval data | Academic comparability (non-commercial, user-supplied) | Rigour hook |
|---|---|---|---|
| **Demand forecasting / inventory SaaS** | Online Retail II (CC BY), FreshRetailNet-50K (CC BY, confirm), Wikimedia pageviews (CC0) | M5 (WRMSSE/WSPL), Favorita | Censored-demand recovery with stockout labels. Hierarchical reconciliation. Rolling-origin backtests. |
| **Energy load forecasting SaaS** | EIA-930 (public domain, live), UCI Electricity (CC BY), London smart meters (CC BY) | ETT (ND), GIFT-Eval energy subsets | Beat EIA's own day-ahead forecast. Leak-free live windows. |
| **Observability anomaly detection** | NAB (MIT), SMD (MIT repo), Backblaze (permissive) | TSB-AD full, UCR Anomaly | VUS-PR. Range metrics. Per-dataset license filter. |
| **Predictive maintenance** | Backblaze (sell derivative works OK), C-MAPSS (US Gov) | N-CMAPSS / PHM | Quarterly rolling evaluation on new Backblaze drops. |
| **Product search relevance** | Amazon ESCI (Apache-2.0), WANDS (MIT), BEIR permissive subset | MS MARCO, full BEIR | nDCG@10 with graded labels. Multilingual (ES/JP). |
| **Fraud / AML** | IBM AML (CDLA-Sharing), PaySim (CC BY-SA), ULB (ODbL/DbCL) | BAF (fairness and drift), Elliptic | Temporal splits. PR-AUC. Cost-weighted metrics. |
| **Document AI extraction** | CORD (CC BY), DocLayNet (CDLA-P) | FUNSD, XFUND, SROIE | Field-level F1. Layout mAP. |
| **Uplift / marketing** | (weak) Online Retail II-derived proxies | Criteo v2.1, Hillstrom | Qini/AUUC. Note that no commercial-clean real RCT dataset was verified. |

---

## Sources

**Retail**
- UCI Online Retail II: https://archive.ics.uci.edu/dataset/502/online+retail+ii
- M5 Competitors' Guide (organizers; data stats, no license): https://raw.githubusercontent.com/Mcompetitions/M5-methods/master/M5-Competitors-Guide.pdf
- M5-methods repo (no LICENSE; Google Drive data link): https://github.com/Mcompetitions/M5-methods
- M5 at University of Nicosia (no license terms): https://www.unic.ac.cy/iff/research/forecasting/m5-competition/
- M5 Kaggle rules (JS-rendered; not readable): https://www.kaggle.com/competitions/m5-forecasting-accuracy/rules
- Zenodo M5 copy labelled CC BY 4.0: https://zenodo.org/records/12636070
- Third-party M5 project citing rules (secondary): https://github.com/aradhyachandra/demand-forecasting
- Rossmann Kaggle rules (JS-rendered; not readable): https://www.kaggle.com/c/rossmann-store-sales/rules
- FreshRetailNet-50K paper: https://arxiv.org/abs/2505.16319
- FreshRetailNet-50K baseline repo: https://github.com/Dingdong-Inc/frn-50k-baseline
- FreshRetailNet-50K HF card (official, unreachable): https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K
- FreshRetailNet-50K mirror card (license text seen via search): https://huggingface.co/datasets/sky5268/FreshRetailNet-50K/blob/main/README.md
- Olist (Kaggle API metadata): https://www.kaggle.com/api/v1/datasets/view/olistbr/brazilian-ecommerce
- RetailRocket (Kaggle API metadata): https://www.kaggle.com/api/v1/datasets/view/retailrocket/ecommerce-dataset
- REES46 eCommerce behaviour (Kaggle API metadata): https://www.kaggle.com/api/v1/datasets/view/mkechinov/ecommerce-behavior-data-from-multi-category-store
- Dominick's (Kilts Center): https://www.chicagobooth.edu/research/kilts/datasets/dominicks
- Dominick's manual: https://chicagobooth.edu/-/media/enterprise/centers/kilts/datasets/dominicks-dataset/dominicks-manual-and-codebook_kiltscenter
- dunnhumby Source Files: https://www.dunnhumby.com/source-files/

**Energy / traffic / web / air**
- UCI ElectricityLoadDiagrams20112014: https://archive.ics.uci.edu/dataset/321/electricityloaddiagrams20112014
- EIA copyright and reuse: https://www.eia.gov/about/copyrights_reuse.php
- EIA-930 about: https://www.eia.gov/electricity/930-content/about.html
- London smart meters (London Datastore): https://data.london.gov.uk/dataset/smartmeter-energy-use-data-in-london-households
- BuildingsBench data.gov record: https://catalog.data.gov/dataset/buildingsbench-a-large-scale-dataset-of-900k-buildings-and-benchmark-for-short-term-load-f
- BuildingsBench paper: https://arxiv.org/html/2307.00142v3
- BuildingsBench software (OSTI): https://www.osti.gov/biblio/1996926
- ETT repo: https://github.com/zhouhaoyi/ETDataset
- ETT LICENSE: https://raw.githubusercontent.com/zhouhaoyi/ETDataset/main/LICENSE
- ENTSO-E 2019 open data note: https://www.entsoe.eu/news/2019/02/01/tsos-increase-number-of-open-data-available-through-entso-e-s-transparency-platform/
- Open Power System Data legal notes: https://open-power-system-data.org/legal
- ENTSO-E republishing discussion (secondary): https://speakerdeck.com/voltstack/can-you-republish-european-power-prices
- PeMS data source (Caltrans): https://dot.ca.gov/programs/traffic-operations/mpr/pems-source
- Caltrans conditions of use: https://dot.ca.gov/conditions-of-use
- LargeST repo: https://github.com/liuxu77/LargeST
- Wikimedia pageviews readme: https://dumps.wikimedia.org/other/pageviews/readme.html
- Wikimedia dumps legal page: https://dumps.wikimedia.org/legal.html
- Wikimedia pageviews directory (hourly files): https://dumps.wikimedia.org/other/pageviews/2024/2024-01/
- UCI Beijing Multi-Site Air Quality: https://archive.ics.uci.edu/dataset/501/beijing+multi+site+air+quality+data
- UCI Air Quality: https://archive.ics.uci.edu/dataset/360/air+quality
- OpenAQ terms: https://docs.openaq.org/about/terms

**Aggregators**
- Monash archive site: https://forecastingdata.org/
- Monash code repo: https://github.com/rakshitha123/TSForecasting
- Zenodo, Electricity Hourly: https://zenodo.org/records/4656140
- Zenodo, Kaggle Wikipedia Web Traffic Daily: https://zenodo.org/records/4656080
- Zenodo, Traffic Hourly: https://zenodo.org/records/4656132
- GIFT-Eval repo: https://github.com/SalesforceAIResearch/gift-eval
- GIFT-Eval paper (abstract): https://arxiv.org/abs/2410.10393
- GIFT-Eval paper (HTML, Appendix D/E): https://arxiv.org/html/2410.10393
- GIFT-Eval HF dataset (unreachable; license seen via search): https://huggingface.co/datasets/Salesforce/GiftEval
- GIFT-Eval pretrain HF dataset (license seen via search): https://huggingface.co/datasets/Salesforce/GiftEvalPretrain
- Chronos datasets HF (license "other" seen via search): https://huggingface.co/datasets/autogluon/chronos_datasets
- Chronos datasets extra builder (per-config licenses seen via search): https://huggingface.co/datasets/autogluon/chronos_datasets_extra/blob/main/chronos_datasets_extra.py
- Chronos-2 model card (seen via search): https://huggingface.co/amazon/chronos-2/blob/main/README.md
- Chronos repo: https://github.com/amazon-science/chronos-forecasting
- fev repo: https://github.com/autogluon/fev
- fev-bench paper: https://arxiv.org/abs/2509.26468

**Predictive maintenance**
- C-MAPSS on catalog.data.gov: https://catalog.data.gov/dataset/cmapss-jet-engine-simulated-data
- C-MAPSS on data.nasa.gov: https://data.nasa.gov/dataset/cmapss-jet-engine-simulated-data
- PHM 2008 challenge record: https://data.nasa.gov/dataset/phm-2008-challenge
- NASA PCoE data set repository: https://www.nasa.gov/intelligent-systems-division/discovery-and-systems-health/pcoe/pcoe-data-set-repository/
- PHM Society 2021 Data Challenge: https://data.phmsociety.org/wp-content/uploads/sites/9/2021/08/2021_Data_Challenge.pdf
- Backblaze Drive Stats: https://www.backblaze.com/cloud-storage/resources/hard-drive-test-data
- UCI AI4I 2020: https://archive.ics.uci.edu/dataset/601/ai4i+2020+predictive+maintenance+dataset

**Anomaly detection**
- NAB repo: https://github.com/numenta/NAB
- NAB LICENSE: https://raw.githubusercontent.com/numenta/NAB/master/LICENSE.txt
- NAB data README: https://github.com/numenta/NAB/blob/master/data/README.md
- CrateDB copy of NAB data (lists AGPL-3.0; secondary): https://cdn.crate.io/downloads/datasets/cratedb-datasets/timeseries/README.md
- UCR archive page (anomaly archive download): https://www.cs.ucr.edu/~eamonn/time_series_data_2018/
- Wu & Keogh paper: https://arxiv.org/abs/2009.13807
- OmniAnomaly / SMD: https://github.com/NetManAIOps/OmniAnomaly
- Telemanom / SMAP-MSL: https://github.com/khundman/telemanom
- SMAP/MSL Kaggle copy (API metadata): https://www.kaggle.com/api/v1/datasets/view/patrickfleith/nasa-anomaly-detection-dataset-smap-msl
- TSB-AD: https://github.com/TheDatumOrg/TSB-AD
- TSB-UAD: https://github.com/TheDatumOrg/TSB-UAD
- SKAB: https://github.com/waico/SKAB

**Fraud / AML**
- PaySim (Kaggle API metadata): https://www.kaggle.com/api/v1/datasets/view/ealaxi/paysim1
- PaySim simulator repo: https://github.com/EdgarLopezPhD/PaySim
- ULB credit card fraud (Kaggle API metadata): https://www.kaggle.com/api/v1/datasets/view/mlg-ulb/creditcardfraud
- ULB credit card fraud (OpenML 1597 API): https://www.openml.org/api/v1/json/data/1597
- Feedzai BAF repo: https://github.com/feedzai/bank-account-fraud
- Feedzai BAF LICENSE: https://raw.githubusercontent.com/feedzai/bank-account-fraud/main/LICENSE
- Feedzai BAF (Kaggle API metadata): https://www.kaggle.com/api/v1/datasets/view/sgpjesus/bank-account-fraud-dataset-neurips-2022
- IBM AML repo: https://github.com/IBM/AML-Data
- IBM AML (Kaggle API metadata): https://www.kaggle.com/api/v1/datasets/view/ealtman2019/ibm-transactions-for-anti-money-laundering-aml
- Elliptic (Kaggle API metadata): https://www.kaggle.com/api/v1/datasets/view/ellipticco/elliptic-data-set
- CDLA-Sharing-1.0: https://cdla.dev/sharing-1-0/
- CDLA-Permissive-1.0: https://cdla.dev/permissive-1-0/

**Search / ranking**
- Amazon ESCI: https://github.com/amazon-science/esci-data
- Wayfair WANDS: https://github.com/wayfair/WANDS
- MS MARCO: https://microsoft.github.io/msmarco/
- BEIR repo: https://github.com/beir-cellar/beir
- BEIR paper (Appendix E licenses): https://arxiv.org/html/2104.08663v4

**Churn / uplift**
- Criteo Uplift: https://ailab.criteo.com/criteo-uplift-prediction-dataset/
- Hillstrom MineThatData: https://blog.minethatdata.com/2008/03/minethatdata-e-mail-analytics-and-data.html

**Document AI**
- FUNSD: https://guillaumejaume.github.io/FUNSD/
- FUNSD license and terms: https://guillaumejaume.github.io/FUNSD/work/
- CORD: https://github.com/clovaai/cord
- SROIE portal (TLS error): https://rrc.cvc.uab.es/?ch=13
- SROIE paper: https://arxiv.org/abs/2103.10213
- XFUND: https://github.com/doc-analysis/XFUND
- DocLayNet repo: https://github.com/DS4SD/DocLayNet
- DocLayNet LICENSE: https://raw.githubusercontent.com/DS4SD/DocLayNet/main/LICENSE
- RVL-CDIP: https://adamharley.com/rvl-cdip/
- PubLayNet: https://github.com/ibm-aur-nlp/PubLayNet
- VRDU: https://github.com/google-research-datasets/vrdu

**License references**
- CC BY-NC 4.0 legal code (NonCommercial definition): https://creativecommons.org/licenses/by-nc/4.0/legalcode
