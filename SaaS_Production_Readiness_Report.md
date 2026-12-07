# Stockwright: SaaS Production Readiness Report

**Product:** Stockwright, calibrated replenishment for small retailers.
**Date:** 7 December 2026. **Scope:** the `main` branch of this repository, its tests, its pre-registered
experiment run `full-c9dffc8`, and the documents it links. **Recommendation: CONDITIONAL GO** (section 36).

Every number in this report comes from a file in this repository or from a command run on 7 December 2026 and
named where it is used. Security findings are summarised without exploit detail; the issue register holds the
rest. Nothing here describes production customers, revenue or a deployed service: there are none.

---

## 1. Executive summary

Stockwright turns a small shop's order history into calibrated weekly demand forecasts and order proposals, and
shows the shop, on its own history and before it buys anything, whether those proposals beat the reorder rule it
already uses. It is a complete multi-tenant SaaS: data contracts, a model ladder from naive baselines to zero-shot
foundation models, a conformal calibration layer, inventory decisions under uncertainty, a statistical promotion
gate with human approval, coverage monitoring with automatic rollback, and the platform around them (accounts,
MFA, organisations and roles, PostgreSQL row-level security, API keys, plans and Stripe billing in test mode,
audit, export, deletion and retention).

**What was demonstrated.**

- **Forecast accuracy (pre-registered H3, met).** On 2,739 SKUs of UCI Online Retail II, on confirmation origins
  touched once after every choice was fixed, Chronos-2's mean per-SKU scaled quantile loss (SQL) was 0.623 lower
  than seasonal naive [95 % CI 0.582, 0.665], with lower error on 90 % of SKUs. LightGBM was statistically tied
  with it.
- **Engineering quality.** 1,887 Python tests (1,882 passed and 5 skipped in the final run; 94 % statement and
  branch coverage), 421 web unit tests (88.7 % statement coverage), 13 browser tests against a mocked API and 11
  against the real stack, strict typing and linting, and a clean secret scan of the git history.
- **Security.** Automated authorisation checks of every route against every role and key scope, cross-tenant
  probes, abuse and input tests, plus GitHub CodeQL: 17 findings, 13 fixed with regression tests, 3 accepted,
  1 open (Medium, mitigated). No Critical or High finding is open.
- **Measured performance and reliability.** Data-path fixes cut the weekly demand rebuild from 10.22 s to 0.96 s
  at 100,000 order lines; failure injection covered worker kills, timeouts, database outages, disk-full uploads,
  corrupt artifacts and races; backup and restore were exercised end to end.

**What was not demonstrated.** Three pre-registered hypotheses failed and are reported as such: the champion's
80 % intervals over-cover (87.4 %), the calibrated policy did not fill more demand than a 4-week rule at the same
average stock, and the promotion gate's single-look false-promotion rate on real losses (5 % to 14 % per tenant)
is above its 5 % target. The system has never been deployed, and no external penetration test or legal review
has taken place. Its CI is green on GitHub, including the Docker image build and browser tests against the compose
stack (section 25).

**Readiness score: 81.6 / 100** (section 31). **Recommendation: CONDITIONAL GO** for a controlled pilot in a staging
environment with test-mode billing and consenting design partners. A general paid launch needs the conditions in
section 36 first.

## 2. Professional portfolio assessment

The project owner works towards AI engineer and data scientist roles. Their existing public repositories show
supervised deep learning in notebooks, a retrieval-augmented chatbot demo, a conventional CRUD web application
with authentication and CI, and small scraping and dashboard tools. Against what hiring teams expect in 2026
([role research](docs/research/01_role_expectations.md)), the gaps a reviewer would notice were:

- no machine-learning system that runs end to end (ingest, train, serve, monitor, roll back);
- no rigorous experiment write-up with baselines, confidence intervals, significance tests and ablations;
- no time-series or uncertainty-quantification work;
- no typed modern stack (FastAPI, TypeScript, React) and no multi-tenant database security;
- no security-testing, performance or reliability evidence.

Stockwright was chosen to close those gaps at once rather than add another model demo. It deliberately avoids
repeating what already exists in the owner's portfolio (CRUD project boards, image classification, chatbots).
Private CV details are not part of this report.

## 3. Project selection research

Five research sweeps ran before any design: [role expectations](docs/research/01_role_expectations.md),
[applied ML trends](docs/research/02_ml_trends.md), [commercial landscape](docs/research/03_market_landscape.md),
[datasets and licences](docs/research/04_datasets_and_licenses.md) and
[compute feasibility on a 16 GB laptop](docs/research/05_compute_feasibility.md). Each report labels its claims as
verified, secondary or unverified and lists its sources. Two independent ideation passes (one from portfolio gaps,
one from documented customer pain) produced 16 concepts, merged into 11 candidates.

## 4. Candidate project evaluation

Three independent judging perspectives (engineering manager, staff ML research engineer, startup product lead)
scored each candidate from 0 to 10 per criterion. Weights: relevance to target roles 20 %, ML depth 20 %,
software-engineering depth 15 %, commercial usefulness 15 %, originality 10 %, data-science opportunity 10 %,
feasibility 5 %, demonstrable results 5 %. Full matrix: [PROJECT_SELECTION](docs/research/PROJECT_SELECTION.md).

| Rank | Candidate | Total (0–100) |
|---|---|---|
| 1 | Probabilistic replenishment with proof-before-purchase (Stockwright) | **77.2** |
| 2 | Search-relevance regression testing with a calibrated LLM judge | 73.3 |
| 3 | Live-scored probabilistic electricity-load forecasting with an MLOps lifecycle | 72.7 |
| 4 | Label-free performance estimation and retrain decisions | 72.5 |
| 5 | Carbon-intensity forecasting and deadline-aware load shifting | 68.2 |

The winner kept first place when feasibility was raised to 15 % or commercial weight cut to 5 %; it dropped to
third under equal weights. The lifecycle ideas of candidates 3 and 4 (registry, statistical promotion gate, A/A
test of the gate, post-go-live monitoring) were grafted onto it.

## 5. Selected product and its differentiation

Small shops reorder by rules such as "keep four weeks of average sales". Forecasting tools exist but show single
numbers and ask for trust. Stockwright's differentiators:

1. **Forecast ranges with measured coverage**, not point forecasts.
2. **Proof before purchase:** a replay of the shop's own history compares the proposed policy with the shop's own
   N-weeks rule at the same average stock, with confidence intervals that say plainly when the two cannot be told
   apart ([screenshot](docs/screenshots/06-evidence-headline.png)).
3. **A model changes only with evidence and a human:** held-out evaluation, a block-bootstrap gate with alpha
   spending, admin approval, monitoring and rollback.
4. **Explanations per order line:** stock position, protection demand, rounding, expected fill and cost, and what
   the shop's rule would have ordered.

## 6. Product requirements

[PRD](docs/product/PRD.md): personas (owner, analyst, admin), workflows, 12 functional requirements (ingest with
quarantine, catalogue, backtests, model lifecycle, forecasts, proposals with approval, monitoring, weekly cycle,
platform), 6 non-functional requirements, plans, non-goals (no connectors, no LLM features) and acceptance
criteria. Implemented-versus-planned statements in the PRD are checked by a test
(`tests/ops/test_implementation_status_docs.py`).

## 7. Architecture overview

![Architecture: browser, nginx, FastAPI API, worker, PostgreSQL, artifact volume, ML library, offline pipeline](docs/report/figures/architecture.svg)

A modular monolith ([ADR-0001](docs/adr/0001-modular-monolith-postgres-queue.md)): one FastAPI application and one
worker image over PostgreSQL 17, and a React SPA served by nginx. The ML library imports nothing from the web
platform, so the product and the offline experiment run the same code. Tenancy is enforced in every query and by
row-level security (`FORCE`) on every tenant table, with composite tenant foreign keys
([ADR-0002](docs/adr/0002-row-level-security.md), [ADR-0012](docs/adr/0012-schema-level-tenant-integrity.md)).
Jobs run from a PostgreSQL queue (`SKIP LOCKED`, heartbeats, reaper, one child process per job with a time limit).
The binding contract is [ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md); 13 decision records are indexed in
[docs/adr](docs/adr/README.md).

## 8. Technology selection rationale

| Choice | Why | Alternative rejected |
|---|---|---|
| FastAPI, Pydantic v2, SQLAlchemy 2 | typed request/response contracts, generated OpenAPI for the web client | Django (heavier ORM coupling) |
| PostgreSQL 17 with RLS, queue in Postgres | one stateful dependency; isolation enforced by the database | Redis/Celery (second stateful service) |
| Opaque server-side sessions, argon2id, TOTP | revocable sessions, no token-forgery class ([ADR-0003](docs/adr/0003-server-side-sessions.md)) | JWT access tokens |
| statsforecast, LightGBM, Chronos | strong classical, global and zero-shot baselines on a CPU laptop ([ADR-0004](docs/adr/0004-model-ladder.md)) | deep models trained from scratch |
| Conformal calibration layer | one model-agnostic route to calibrated quantiles ([ADR-0005](docs/adr/0005-conformal-calibration-layer.md)) | parametric distributions per family |
| Safe artifacts (JSON, LightGBM text, SHA-256 addressed) | no pickle deserialisation ([ADR-0008](docs/adr/0008-safe-artifacts.md)) | joblib/pickle |
| React, TypeScript strict, generated types, SVG charts | type-safe client, no UI kit, honest uncertainty visuals ([ADR-0011](docs/adr/0011-spa-with-generated-types.md)) | server-rendered templates |

## 9. Data engineering methodology

- **Contracts, not schemas from a library** ([ADR-0009](docs/adr/0009-hand-written-data-contracts.md)): uploads
  are content-addressed, limited in size, rows, columns, cell length and decompressed size, decoded as strict
  UTF-8, and validated row by row; failing rows are quarantined with one of 11 reason codes.
- **Frozen cleaning rules** for the offline data ([PREREGISTRATION §2](docs/experiments/PREREGISTRATION.md)):
  1,067,371 raw rows became 967,697 clean order lines; each rule's row count is reported (published report, Data).
- **Weekly panel** in SQL (sums per SKU and Monday week), closures kept as zero weeks with a flag.
- **Integrity in the database:** bounded order-line quantities and prices (migration 0004), composite tenant
  foreign keys, partial unique indexes (one champion, one running heavy job per organisation).

## 10. Machine learning methodology

- **Model ladder** ([MODEL_CARD](docs/models/MODEL_CARD.md)): naive, seasonal naive, moving average, Croston-SBA,
  TSB, ETS, a global LightGBM quantile model, and zero-shot Chronos-2 and Chronos-Bolt.
- **Calibration:** split-conformal offsets per quantile level, binned by demand class and horizon, on residuals
  normalised by each SKU's scale. The scale is a winsorised mean absolute week-to-week change; a study on
  synthetic lumpy SKUs with known demand chose it over four alternatives (section 14).
- **Decisions:** calibrated quantiles become Gaussian-copula sample paths; an (R,S) order-up-to level covers
  demand over the review period plus a sampled lead time; MOQ, case packs and a budget shape the order.
- **Lifecycle:** the in-app backtest selects a family on an earlier window and reports everything on a held-out
  window; a studentised moving-block bootstrap gate with alpha spending, a preview and admin approval decides
  promotion ([ADR-0006](docs/adr/0006-promotion-gate.md), [ADR-0013](docs/adr/0013-studentised-block-bootstrap-gate.md));
  a coverage breach rule rolls a champion back.

## 11. Dataset characteristics and provenance

[DATA_CARD](docs/data/DATA_CARD.md): UCI Online Retail II (Daqing Chen, CC BY 4.0, DOI 10.24432/C5CG6D), a UK
online giftware retailer, December 2009 to December 2011, largely wholesale customers. Pinned by SHA-256. After
the frozen filter: 2,739 SKUs (the pre-registration said 2,775; deviation D2), 104 weekly periods, classes 1,659
lumpy, 821 erratic, 162 intermittent and 97 smooth. Three synthetic tenants with disclosed lead-time profiles
(effective means 1.49, 2.49 and 3.49 weeks) and simulated costs. Customer identifiers are dropped from the demo
sample and stored only as keyed hashes in the product.

## 12. Baseline models and experimental methodology

The protocol was committed before any model was fit ([PREREGISTRATION](docs/experiments/PREREGISTRATION.md)):
24 weekly origins (8 warm-up, 12 development, 4 confirmation), horizon 8, LightGBM refit every 4 origins, a
calibration window of 8 origins, primary metric SQL over levels 0.1–0.9, five hypotheses with stated tests, and
paired statistics (SKU bootstraps, Wilcoxon-Holm, Diebold-Mariano-HLN). 18 dated deviation entries record every
later change and its expected effect, including the two choices fixed after a review found leakage and a
calibration defect (D14, D15). The run executed every stage at one commit (`c9dffc8`) from a clean worktree; its
manifest records host, CPU count, load and peak memory per stage ([ADR-0010 amendment](docs/adr/0010-offline-experiments-on-kaggle.md)).

## 13. Model evaluation results

Published report: [docs/experiments/results/full-c9dffc8](docs/experiments/results/full-c9dffc8/README.md).
Confirmation origins, calibration variant `global`, 95 % bootstrap intervals over SKUs.

![Mean per-SKU SQL difference against seasonal naive with 95 % intervals, by model](docs/report/figures/h3_forest.svg)

| Model | SQL | WQL | MASE | 80 % coverage | 95 % coverage |
|---|---|---|---|---|---|
| Chronos-2 | 0.669 | 0.544 | 0.785 | 0.842 | 0.965 |
| LightGBM quantile | 0.699 | 0.584 | 0.818 | 0.883 | 0.969 |
| Chronos-Bolt small | 0.709 | 0.578 | 0.819 | 0.849 | 0.954 |
| TSB | 0.778 | 0.639 | 0.857 | 0.780 | 0.938 |
| Moving average | 0.783 | 0.644 | 0.859 | 0.782 | 0.940 |
| ETS | 0.796 | 0.687 | 0.891 | 0.767 | 0.936 |
| Naive | 0.898 | 0.788 | 0.956 | 0.765 | 0.934 |
| Croston SBA | 1.080 | 0.843 | 1.250 | 0.750 | 0.932 |
| Seasonal naive (baseline) | 1.292 | 1.066 | 1.489 | 0.745 | 0.932 |

| Hypothesis | Outcome | Evidence |
|---|---|---|
| H3 best model beats seasonal naive | **met** | Chronos-2 −0.623 [−0.665, −0.582]; fev skill score 0.766; better on 90.0 % of SKUs; vs LightGBM Wilcoxon-Holm p = 0.246 |
| H2 champion coverage within ±3 pp | **not met** | 80 %: 0.874 [0.867, 0.880]; 95 %: 0.969 [0.965, 0.972] |
| H1 policy fills more than the N = 4 rule at its average stock | **not met** | per tenant −0.008 [−0.019, 0.004], +0.016 [−0.003, 0.038], +0.012 [−0.008, 0.032] |
| H4 gate A/A rate ≤ 5 % | **not met** | look 1: 25/500, 72/500, 37/500; pooled 75/500; lineage of looks 0.2–1.0 %; power 82–100 % at a 5 % improvement |
| H5 ingest faults caught | **met** | 100 of 100 trials over five fault types; weekly cycle 1.25 s for 929 SKUs |

![Interval coverage by model](docs/experiments/results/full-c9dffc8/figures/coverage.png)

![Fill rate against average stock: calibrated policy and the N-weeks rule, per tenant](docs/experiments/results/full-c9dffc8/figures/frontiers.png)

## 14. Ablation studies

**Calibration variants** (selection window, mean over the 9 ladder models):

| Variant | mean \|coverage − nominal\| | mean SQL |
|---|---|---|
| global | 0.0111 | 0.5819 |
| mondrian (class × horizon) | 0.0116 | 0.5769 |
| tracking | 0.0136 | 0.5771 |
| none (raw model quantiles) | 0.4836 | 0.6870 |

Any conformal variant removes almost all of the raw miscalibration; the binned variants are indistinguishable
from global on this data. **Normalising scale** ([study](experiments/studies/calibration_scale.py),
[raw output](experiments/studies/results/calibration_scale.csv)): with heavy-tailed synthetic SKUs and one 50x
spike in every sixth SKU, the order-up-to level divided by its true value had a worst case of 11.55 with the
unwinsorised scale and 4.87 with the winsorised one chosen; pooled coverage stayed near nominal for all five
candidates. **Uncalibrated versus calibrated** for the champions: raw LightGBM 80 % coverage 0.883, raw Chronos-2
0.805 (published report, H2).

## 15. Model limitations and failure cases

- **No demonstrated decision gain** over a 4-week rule at matched stock on this dataset (H1); the product re-measures
  this per tenant and tells the merchant when the difference cannot be told apart from zero.
- **Conservative 80 % intervals** (H2): more stock than the target needs, not stockouts.
- **Gate oversized at a single look** (H4): per-SKU arm swaps in the A/A replay and autocorrelation beyond the
  3-week block inflate the rate; promotions also need an admin's approval.
- **Lumpy SKUs** get wide protection-demand tails and large orders when their history has bursts; the explanation
  shows why (for one demo SKU the 95 % protection quantile, 864 units, matches the 95th percentile of its own
  3- to 4-week sales, 682 to 898).
- **Sales, not demand:** stockouts in history censor demand and bias forecasts down.
- **One public dataset**, synthetic tenants, simulated costs and lead times.

## 16. Software engineering decisions

- Routers stay thin; services own logic; the ML library has no web dependency.
- Idempotency everywhere it matters: uploads by content hash, jobs by key, webhooks by event id, handlers by job id.
- Concurrency handled in the database: advisory locks for ingests and backtest requests, row locks for promotion,
  partial unique indexes for one champion and one running heavy job.
- Long work never holds a transaction (idle-in-transaction timeout 60 s); work runs in child processes with limits.
- Configuration refuses unsafe production values (weak keys, file outbox, insecure cookies, non-HTTPS origin, owner
  database role).
- Every material decision is an ADR; every post-freeze ML change is a dated pre-registration deviation.

## 17. Testing methodology and scope

| Suite | Tests | What it covers |
|---|---|---|
| ML library | 423 | contracts, cleaning, metrics, statistics, models, calibration, backtest, leakage, decisions, gate |
| Platform | 307 | auth flows, sessions, CSRF, MFA, orgs and roles, API keys, billing, export, deletion, retention, worker |
| Product | 73 | ingest pipeline, backtests, gate, forecasts, proposals, approval, monitoring, rollback, demo, scale |
| Security | 753 | route-by-role matrix, cross-tenant probes, input and upload abuse, disclosure, RLS probes |
| Reliability | 49 | worker kill and stop, time limits, database outage, storage errors, races, migrations, backups |
| Operations | 217 | Docker and compose files, env documentation, CI workflow rules, backup scripts, docs links |
| Experiments | 65 | pipeline smoke run, manifests and deviations, Kaggle packaging |
| Web unit (Vitest) | 421 | components, API client, screens with a mocked API, chart logic |
| Browser, mocked API | 13 | production build under the production CSP, axe in light and dark, 360 px, keyboard |
| Browser, real stack | 11 | sign-up to approved and exported order, roles, data export, MFA, axe, screenshots |

Regression tests for fixed defects were checked to fail on the code before the fix.

## 18. Identified bugs and vulnerabilities

Independent review passes ran after each build stage; the final multi-lens review confirmed 54 defects (each
confirmed by two independent reviewers; 8 more were rejected) and all 54 were fixed. The most consequential:

| Defect | Severity | Area |
|---|---|---|
| Conformal offsets pooled in demand units across SKUs of different volume (orders 10–18x too large for slow movers) | High | calibration |
| One historical demand spike multiplied a SKU's calibrated quantiles and order | High | calibration |
| Experiment choices saw 7 of the 11 confirmation target weeks | Medium | evaluation |
| In-app backtest chose and reported on the same origins | Medium | evaluation |
| Two huge order lines broke every later demand rebuild | High | data integrity |
| Organisation switch kept the old page state; rows of one organisation shown under another | High | web |
| Stolen session could enrol its own authenticator or delete an organisation without the password | Medium | auth |
| Paid re-subscription ignored when Stripe delivered events out of order | Medium | billing |
| Postgres bootstrap printed role passwords to the container log | High | operations |
| CI would have failed on first run (missing dev dependencies, mypy config, bandit findings) | High | CI |
| Forecast list's horizon total summed weekly medians (0 for slow movers) | Medium | product |
| Quadratic e-mail redaction regex | Informational | robustness |

## 19. Severity classifications

Security findings use a qualitative CVSS-style scale (attack vector, privileges, confidentiality, integrity,
availability), as defined in the [issue register](docs/security/ISSUES.md). Distribution of the 17 security
findings: **0 Critical, 0 High, 6 Medium, 7 Low, 4 Informational.** Non-security defects were rated by user impact
(High: wrong money or stock decisions, data loss, a broken release path; Medium: wrong figures or flows with a
workaround; Low: cosmetic or rare).

## 20. Root cause analysis

| Root cause | Defects it produced | Remedy |
|---|---|---|
| Statistical units mixed across heterogeneous items | pooled offsets in demand units; unwinsorised scale | normalised and winsorised residuals; a study with known truth |
| Evaluation windows not separated by target week | backtest selection bias; experiment leakage | selection window ends at the first evaluation or confirmation origin, enforced by tests |
| Unordered external events treated as ordered | Stripe re-subscription, second Checkout | state rules keyed on subscription identity; first linked subscription wins |
| Client state outliving its scope | organisation switch, in-flight requests after a switch | pages keyed by organisation; active-organisation check before navigation |
| Unbounded inputs reaching aggregates | huge order lines, wide CSV headers | bounds in the contract and the database; header width checked before parsing |
| Operational scripts printing query results | passwords in logs | output of secret-bearing statements discarded; healthcheck requires bootstrap |

## 21. Security testing findings

[SECURITY_TESTING](docs/security/SECURITY_TESTING.md) records every test with its method, expectation, result and
evidence; testing was authorised and limited to local instances with synthetic data. Coverage: static analysis
(bandit, semgrep, pip-audit, npm audit, gitleaks), authentication (enumeration, lockout, session fixation and
revocation, MFA bypass and replay, reset tokens), authorisation (every route against owner, admin, analyst,
viewer, non-member, anonymous and both API-key scopes; id substitution across organisations; mass assignment),
CSRF and Origin, CORS, security headers, input abuse (SQL injection probes, path traversal, formula injection,
oversized and malformed uploads, NUL bytes, numeric edge values, ReDoS candidates), rate limits, webhook signatures
and replay, and direct row-level-security probes as the application role. After publication, GitHub CodeQL
scanned the code on every push; its first run raised three log-injection alerts (fixed, SEC-17) and one false
positive.

## 22. Implemented fixes

| Finding | Fix |
|---|---|
| SEC-01 wide CSV headers kept a worker busy (Medium) | header width counted in linear time before parsing |
| SEC-12 huge order lines broke demand rebuilds (Medium) | bounds in the contract and as database checks |
| SEC-13 MFA enrolment without the password (Medium) | re-authentication; other sessions revoked on enable |
| SEC-14 organisation deletion with only the slug (Medium) | password and second factor required |
| SEC-15/16 Stripe re-subscription and second Checkout (Medium/Low) | subscription-identity rules; duplicate canceled |
| SEC-02–05, 09 robustness and disclosure (Low/Info) | non-ASCII and NUL handling, secrets out of start-up output, SQL out of job errors, linear redaction |
| SEC-17 webhook values in plain-text logs (Low, CodeQL) | line breaks escaped and length capped in log fields |
| SEC-08 synchronous proposals (Medium, open) | per-organisation rate limit (mitigation); job conversion pending |

## 23. Important modified files

| File | Change |
|---|---|
| `src/stockwright/ml/calibration.py` | normalised conformal offsets, winsorised scale, format 3 |
| `src/stockwright/app/services/backtests.py` | selection and held-out windows, dependence-aware coverage intervals, replay timing |
| `experiments/pipeline/calibration.py`, `scoring.py` | choices limited to pre-confirmation target weeks |
| `src/stockwright/app/services/billing.py` | subscription-identity rules for webhooks |
| `src/stockwright/app/services/uploads.py` | header-width check, bounded lines, serialised ingests, SQL weekly rebuild |
| `src/stockwright/app/services/mfa.py`, `orgs.py`, `account.py` | re-authentication for MFA and deletion |
| `migrations/versions/0004_order_line_bounds.py` | quantity and price checks |
| `web/src/app/OrgLayout.tsx`, `features/orders/ProposalsPage.tsx` | per-organisation remount, guarded navigation |
| `deploy/postgres/init.sh`, `deploy/docker-compose.yml` | no secrets in logs; bootstrap-aware healthcheck |

## 24. Before-and-after performance benchmarks

[BENCHMARKS](docs/benchmarks/BENCHMARKS.md): one laptop (Apple M5, 10 cores, 16 GiB), PostgreSQL 17 in a VM capped
at 1 CPU and 512 MiB, load average recorded before and after every measurement.

![Wall-time speed-up of data-path steps at 300,000 order lines, with unchanged steps as controls](docs/report/figures/speedups.svg)

| Problem | Before | After |
|---|---|---|
| Demand rebuild, 100,000 order lines / 1,000 SKUs | 10.22 s | 0.96 s |
| Demand rebuild, 300,000 lines | 9.61 s, peak RSS +166.1 MB | 1.09 s, +8.2 MB |
| Bulk order ingest, 300,000 lines | 16.42 s | 9.31 s |
| Weekly upload onto 296,860 stored lines | 0.56 s | 0.25 s |
| `GET catalog/{sku}`, 1,000 SKUs, concurrency 1 | p50 21.47 ms, 45.38 req/s | p50 9.02 ms, 106.34 req/s |

API latency after the fixes (one API process; 500 requests per level for reads, 100 for sign-in at concurrency 4,
10 sequential proposal requests; no errors at any level):

| Endpoint | Concurrency | p50 ms | p95 ms | p99 ms | req/s |
|---|---|---|---|---|---|
| `GET /auth/me` | 4 | 4.96 | 7.50 | 7.89 | 747.11 |
| `GET forecasts/latest` | 4 | 11.89 | 14.50 | 17.47 | 324.81 |
| `GET catalog/{sku}` | 4 | 11.88 | 43.82 | 49.13 | 239.00 |
| `GET catalog` (page) | 4 | 89.46 | 102.54 | 105.73 | 51.64 |
| `POST /auth/login` (argon2id) | 4 | 57.63 | 65.49 | 70.08 | 68.37 |
| `POST order-proposals`, 1,000 SKUs | 1 | 711.53 | 728.87 | 728.87 | 1.40 |

## 25. Automated test results

Final runs on 7 December 2026 (after the last code change):

| Check | Result |
|---|---|
| `pytest tests` | 1,882 passed, 5 skipped (live-server security tests that need a running instance), 0 failed; 186 s |
| `vitest run` | 421 passed (31 files) |
| Playwright, mocked API, production CSP | 13 passed |
| Playwright, real API, worker and database (`make e2e-fullstack`) | 7 passed; the 4 screenshot specs passed in `make screenshots` |
| Production web build; OpenAPI types in sync | succeeded; `schema.d.ts` up to date |
| ruff, ruff format, `mypy --strict` (package, deploy scripts, 26 experiment files) | clean |
| ESLint (strict type-checked, jsx-a11y), Prettier, `tsc -b` | clean |

Two intermittent fixture set-up errors appeared once each in earlier combined runs under heavy machine load; they
did not recur in three later runs of the affected suites, two of them full runs, and their root cause was not
identified (section 32).

**GitHub Actions** ([Actions tab](https://github.com/moatasem-aboubakr/stockwright/actions)): green on `main`
after publication. All jobs passed: lint, `mypy --strict`, pytest with coverage against a PostgreSQL 17 service,
pip-audit and bandit, web checks and build, gitleaks, the Docker BuildKit image build with a compose smoke test,
and Playwright against the compose stack; the slow statistical tests run on the weekly schedule. The first runs
on Linux failed and were fixed: `ps` truncated process listings to 80 columns when piped (three reliability
tests), and uv wrapped exported requirement annotations in colour codes under the CI's forced colour, which would
also have broken the Kaggle bundle (`kaggle/build.py` now exports with `--color never`). CodeQL runs on every push
(section 21).

## 26. Test coverage metrics

| Scope | Coverage |
|---|---|
| Python, `src/stockwright` (statements and branches, `pytest --cov`) | **94 %** (9,850 statements, 1,866 branches) |
| ML library / security / services / API / worker | 95 % / 100 % / 94 % / 98 % / 86 % |
| Web, `web/src` (`npm run test:coverage`, V8) | statements 88.71 %, branches 79.88 %, functions 88.16 %, lines 90.96 % |

## 27. Security regression testing results

Every fixed security finding has a regression test that fails on the earlier code; the security suite (753 tests)
and the platform suite run in every CI build. Final static results: bandit reported no medium or high issue;
pip-audit found no known vulnerability in the locked runtime dependencies; npm audit found 0 vulnerabilities;
gitleaks found no leak in the git history; CodeQL's alerts were resolved (SEC-17 and one false positive). The open finding SEC-08 is covered by a rate-limit regression test.

## 28. UI/UX improvements and screenshots

The interface is a calm, data-dense tool with honest uncertainty: fan charts with table alternatives, plain-language
confidence intervals, caveats generated from each backtest, and step-by-step order explanations. Accessibility:
axe checks on the main screens in light and dark themes, 360 px layouts, keyboard navigation of charts (roving
focus), focus management in dialogs, skip link. Improvements made in review include per-organisation page state,
sign-aware skill wording, an expected horizon total, and a breach warning on Forecasts and Orders.

| Evidence | Order explanation |
|---|---|
| ![Evidence report against the 4-week rule](docs/screenshots/06-evidence-headline.png) | ![Why order this quantity](docs/screenshots/10-order-explanation.png) |

| Forecast | Models and gate |
|---|---|
| ![Fan chart](docs/screenshots/08-forecast-fan-chart.png) | ![Model registry and gate decisions](docs/screenshots/11-models-gate.png) |

## 29. Database improvements

Migrations 0001–0004 (Alembic, owner role): forced row-level security with a NULL-safe policy on all tenant tables,
composite tenant foreign keys, enum CHECK constraints, partial unique indexes, retention support, and order-line
bounds. Migration round trips (upgrade, downgrade, upgrade) and a schema-drift check against the ORM run in the
reliability suite; `scripts/db_integrity.sql` gives operators an integrity check
([RELIABILITY §4](docs/operations/RELIABILITY.md)).

## 30. Infrastructure and deployment improvements

Multi-stage Docker image (non-root, read-only root filesystem, no secrets baked in), compose stack with Postgres,
one-shot migration, API, worker and nginx, health checks (Postgres healthy only once its roles exist), resource
limits, least-privilege env files per service, backup and restore scripts with checksums, a Makefile for every
operation, and GitHub Actions pinned by commit SHA with Dependabot. [RUNBOOK](docs/operations/RUNBOOK.md) covers
deployment, secrets and rotation, backups and restore, 16 incident playbooks and releases;
[OBSERVABILITY](docs/operations/OBSERVABILITY.md) defines metrics, alert rules and operator queries.

## 31. Production readiness scorecard

Scores are 0–100 against what a commercial launch would need, not against a portfolio bar. All categories apply.

| Category | Weight | Score | Weighted |
|---|---|---|---|
| AI/ML engineering | 12 % | 82 | 9.84 |
| Data science and evaluation rigor | 10 % | 88 | 8.80 |
| Security | 12 % | 80 | 9.60 |
| Functionality | 8 % | 85 | 6.80 |
| Code quality | 7 % | 85 | 5.95 |
| Architecture | 7 % | 85 | 5.95 |
| Performance | 7 % | 72 | 5.04 |
| Scalability | 4 % | 60 | 2.40 |
| Reliability | 5 % | 80 | 4.00 |
| Database integrity | 4 % | 90 | 3.60 |
| Testing quality | 6 % | 88 | 5.28 |
| UI/UX | 4 % | 82 | 3.28 |
| Accessibility | 2 % | 80 | 1.60 |
| SaaS business functionality | 3 % | 80 | 2.40 |
| Privacy | 2 % | 80 | 1.60 |
| Deployment readiness | 3 % | 70 | 2.10 |
| Maintainability | 4 % | 85 | 3.40 |
| **Overall** | **100 %** | | **81.6** |

Evidence and the reasons each score is not higher:

- **AI/ML engineering (82).** Achieved: a ladder of ten models behind one interface, conformal calibration, copula
  paths and (R,S) decisions, a gate with preview and approval, monitoring and rollback, safe artifacts. Not higher:
  the gate is oversized at a single look (H4); foundation models run only offline; no gain over a 4-week rule at
  matched stock was shown (H1).
- **Data science and evaluation rigor (88).** Achieved: a pre-registration frozen before any fit, 18 dated
  deviations, a confirmation window touched once, bootstrap intervals, Holm-corrected tests, ablations, a
  reproducible manifest. Not higher: one public dataset with simulated costs; the A/A design (per-SKU arm swaps)
  is not an exact null; two leakage-type defects were found late, though before the reported run.
- **Security (80).** Achieved: exhaustive authorisation matrix, RLS probes, abuse tests, CodeQL, 13 fixes with
  regression tests, no open Critical or High finding. Not higher: SEC-08 open; no external penetration test; TOTP only (no
  WebAuthn); no WAF or bot protection beyond rate limits.
- **Functionality (85).** Achieved: every PRD workflow end to end, verified by a real-stack browser journey. Not
  higher: proposals are synchronous; no connectors (CSV and API ingest only, by decision).
- **Code quality (85).** Strict typing, linting and small services; some service modules are large.
- **Architecture (85).** Clear boundaries, database-enforced tenancy and integrity, idempotent jobs. Not higher:
  single PostgreSQL instance; no horizontal scaling story beyond more workers.
- **Performance (72).** Measured and improved hot paths. Not higher: a single laptop; 0.7–0.9 s proposals at 1,000
  SKUs; multi-minute backtests at 200 SKUs; no load test.
- **Scalability (60).** Not tested beyond 1,000 SKUs and 300,000 order lines; plan limits reach 20,000 SKUs.
- **Reliability (80).** Failure injection and tested backup and restore. Not higher: RPO 24 h, no point-in-time
  recovery, rollback latency unmeasured.
- **Database integrity (90).** Constraints, composite keys, round-trip migrations, drift and integrity checks.
- **Testing quality (88).** 1,887 + 421 + 24 browser tests, 94 % and 89 % coverage, revert-checked regression
  tests. Not higher: two unexplained intermittent set-up errors; worker coverage 86 %.
- **UI/UX (82).** Professional, honest, explained. Not higher: no usability study with merchants.
- **Accessibility (80).** Automated axe, keyboard and 360 px checks. Not higher: no screen-reader or manual audit.
- **SaaS business functionality (80).** Plans, entitlements, metering, Checkout, Portal, verified webhooks. Not
  higher: Stripe only in test mode against fakes; refunds manual.
- **Privacy (80).** Review, retention, export and deletion. Not higher: no legal review or processing agreements.
- **Deployment readiness (70).** Image, compose, runbook; the BuildKit image build, a compose smoke test and
  browser tests against the compose stack pass in CI. Not higher: never deployed; no staging environment.
- **Maintainability (85).** ADRs, contract docs, tests, typed code; the documentation set is large to keep current.

### Release gates

| Gate | Status |
|---|---|
| No unresolved Critical or High security or correctness issue | met for security; the gate's oversize (H4) is an open Medium correctness issue |
| Critical user journeys pass | met (real-stack journey from sign-up to an approved, exported order) |
| Critical automated tests pass | met |
| Production builds succeed | met (web build locally and in CI; Docker BuildKit image build and compose stack in CI) |
| AI/ML evaluation reproducible | met (one commit, seeds, config hash, manifest) |
| Authentication and authorisation enforced | met (route-by-role matrix) |
| Tenant isolation verified | met (RLS probes, id substitution on every route) |
| Sensitive data and credentials protected | met (hashing, encryption, no secrets in logs, clean secret scan) |
| Database operations preserve integrity | met |
| Meaningful security testing | met internally; no external test |
| Deployment, monitoring, backup, recovery addressed | partly: compose stack verified in CI, backup and restore tested locally, never deployed, alerts defined but not wired |
| Known limitations documented and acceptable | documented; acceptable for a pilot, not for a paid launch |
| No unfinished production-critical functionality | not met for a paid launch (gate size, synchronous proposals) |

## 32. Remaining risks and unresolved issues

| Risk | Severity | Status |
|---|---|---|
| Promotion gate oversized at a single look on real losses (H4) | Medium | open; mitigated by admin approval and low lineage rate |
| Proposals computed in the request (SEC-08) | Medium | open; rate-limited per organisation |
| No demonstrated fill-rate gain over a 4-week rule (H1) | Product risk | reported; re-measured per tenant |
| Never deployed; no staging environment | Delivery | open |
| No external penetration test, no legal privacy review | Assurance | open |
| RPO 24 h, no point-in-time recovery | Medium | accepted for a pilot |
| Two intermittent test set-up errors, cause unknown | Low | open |
| Kaggle packaging never exercised on Kaggle | Low | open; the full run ran locally |
| First champion in breach cannot be rolled back | Low | documented; flagged in the UI |

## 33. Required manual actions and external dependencies

- Choose hosting, a domain and a TLS terminator; any cloud spend needs the owner's authorisation.
- Provision a managed PostgreSQL 17 with point-in-time recovery and off-site encrypted backups.
- Create Stripe products and prices; switch to live keys only after a legal and tax review.
- Configure an SMTP provider with SPF, DKIM and DMARC.
- Enable GitHub branch protection and private security advisories on the repository (Dependabot alerts and the
  dependency graph are enabled).
- Review the open Dependabot pull requests; several are major-version upgrades (TypeScript, Vite, React Router,
  PostgreSQL 19, statsforecast) and none was merged, because the published experiment ran on the locked versions.
- Commission an external penetration test and a privacy review before real merchant data.
- Optional: sign in to Kaggle to re-run the protocol there (`kaggle/` packaging).

## 34. Recommended future improvements

1. Re-size the promotion gate (SKU-clustered or larger-block bootstrap, or a stricter look-1 alpha) and re-run the
   A/A study until the single-look rate is within 5 %.
2. Move proposal creation into a job (202 with a job id), as backtests and forecasts already work.
3. Improve decisions where H1 failed: per-class service targets, cost-aware targets, censoring-aware demand.
4. Point-in-time recovery, a staging environment, and alerts wired to the documented rules.
5. Measure rollback latency and schedule weekly cycles per organisation.
6. WebAuthn, a screen-reader audit and a usability study with merchants.
7. Load tests at the 5,000- and 20,000-SKU plan limits.

## 35. Production deployment checklist

- [ ] CI green on the release commit, including the Docker build, compose smoke test and browser tests
- [ ] `make env` secrets generated and stored in a secret manager; `SECRET_ENCRYPTION_KEY` backed up offline
- [ ] `STOCKWRIGHT_ENVIRONMENT=production`; HTTPS origin; secure cookies; trusted proxy count set
- [ ] Managed PostgreSQL with PITR; migrations applied by the owner role only
- [ ] Nightly `make backup` to off-site encrypted storage; a restore drill completed on staging
- [ ] Alert rules from OBSERVABILITY wired to an on-call channel; metrics token set
- [ ] SMTP verified; Stripe test mode exercised end to end; webhook secret set
- [ ] Rate limits reviewed for the expected traffic; upload limits sized for the plans sold
- [ ] Gate re-sized (H4) and proposal creation moved to a job (SEC-08)
- [ ] External penetration test passed; privacy review completed

## 36. Final release recommendation

**CONDITIONAL GO.** Stockwright is ready for a controlled pilot in a staging environment, with billing in test
mode and design partners who consent to their data being used: its critical journeys pass, authentication,
authorisation and tenant isolation are verified, its evaluation is reproducible, and no Critical or High security
issue is open. It is **not** ready for a general paid launch. The conditions for GO are:

1. GitHub Actions green on the release commit, including the Docker build and compose-based browser tests (met on
   the current `main`; keep it met for the release commit).
2. The promotion gate re-sized and its A/A false-promotion rate at or below 5 %.
3. Proposal creation moved into a job before onboarding catalogues above 1,000 SKUs.
4. A staging deployment with TLS, point-in-time recovery, off-site backups, wired alerts and a restore drill.
5. An external penetration test and a privacy review before handling real merchant data.
