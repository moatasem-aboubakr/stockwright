# Stockwright

**Calibrated replenishment for small retailers.** Stockwright turns a shop's order history into probabilistic
weekly demand forecasts and order proposals, and proves, on the shop's own history and before anyone buys stock,
whether those proposals beat the rule of thumb the shop already uses.

It is a complete multi-tenant SaaS: ingestion with data contracts, a model ladder with conformal calibration,
inventory decisions under uncertainty, a statistical promotion gate with human approval, coverage monitoring with
automatic rollback, and the platform around them (accounts, MFA, organisations and roles, row-level security, API
keys, plans and billing, audit, export, deletion, retention).

> Portfolio project. It is not offered as a hosted service; the Stripe integration is built for test-mode keys and
> no payment has ever been taken. Security testing was authorised testing of local instances with synthetic data
> and is reported with its limits ([SECURITY_TESTING](docs/security/SECURITY_TESTING.md)); nothing here claims the
> system is secure or compliant.

## The problem

Owners of small shops reorder by rules such as "keep four weeks of average sales on the shelf". Those rules ignore
that demand is lumpy and that lead times vary, so they tie up cash in slow movers and still run out of the items
that sell in bursts. Forecasting tools exist, but they show single numbers, hide their uncertainty, and ask the
owner to trust a model they cannot check.

Stockwright's answer is evidence before trust:

1. **Forecast ranges, not points.** Every SKU gets weekly quantiles (1 % to 99 %) whose coverage is calibrated and
   then measured, not assumed.
2. **Proof before purchase.** Before a model drives any order, a backtest replays the shop's own history and
   compares the proposed policy with the shop's N-weeks rule at the same average stock, with confidence intervals
   that say plainly when the history cannot tell them apart.
3. **A model changes only with evidence and a human.** A one-sided block-bootstrap test with alpha spending must
   pass on held-out weeks, and an admin approves. A champion whose intervals stop covering reality is rolled back.

## How it works

```mermaid
flowchart LR
  A["Order lines<br/>(CSV upload or API)"] --> B["Data contracts<br/>quarantine with reasons"]
  B --> C["Weekly demand panel<br/>closures, demand classes"]
  C --> D["Model ladder<br/>baselines · Croston/TSB · ETS ·<br/>LightGBM quantile · Chronos"]
  D --> E["Conformal calibration<br/>class × horizon bins,<br/>scale-normalised residuals"]
  E --> F["Sample paths<br/>Gaussian copula"]
  F --> G["(R,S) order-up-to<br/>MOQ · case packs · budget"]
  G --> H["Order proposal<br/>four-eyes approval · CSV"]
  C --> I["Backtest: selection window,<br/>held-out evaluation window"]
  I --> J["Replay vs the shop's<br/>N-weeks rule"]
  I --> K["Promotion gate<br/>preview · admin approval"]
  K --> D
  H --> L["Weekly cycle: score,<br/>monitor coverage, roll back"]
  L --> K
```

- **Ingestion.** Uploads are content-addressed, size- and decompression-limited, validated row by row, and
  quarantined with a reason code; the weekly panel is rebuilt in SQL.
- **Forecasting.** A fixed ladder from naive baselines to a global LightGBM quantile model and zero-shot foundation
  models (Chronos-2, Chronos-Bolt; optional, loaded offline from pinned weights). Every model's output goes through
  the same conformal layer ([ADR-0005](docs/adr/0005-conformal-calibration-layer.md)).
- **Decisions.** Calibrated quantiles become correlated weekly sample paths; the order-up-to level covers demand
  over the review period plus a sampled lead time at the chosen service level, then MOQ, case packs and a budget
  shape the order. Each line explains itself: stock position, protection demand, rounding, expected fill and cost,
  and what the shop's own rule would have ordered.
- **Evidence.** The in-app backtest picks a model on an earlier window and reports everything (accuracy, coverage,
  the stock replay and the gate's input) on a later window the choice never saw.
- **Lifecycle.** Candidates, champion, archive; a gate preview before an admin approves; rollback by hand or by the
  weekly cycle's breach rule ([ADR-0006](docs/adr/0006-promotion-gate.md)).

## Screenshots

Real data from the seeded demo tenant (42 SKUs of UCI Online Retail II), not mock-ups.

| Proof before purchase | Forecast with calibrated bands |
|---|---|
| ![Evidence report comparing Stockwright with the shop's 4-week rule at the same average stock, with confidence intervals](docs/screenshots/06-evidence-headline.png) | ![Fan chart of weekly demand with 50, 80 and 95 percent bands](docs/screenshots/08-forecast-fan-chart.png) |

| Why this order? | Models, gate and monitoring |
|---|---|
| ![Step-by-step explanation of one order line](docs/screenshots/10-order-explanation.png) | ![Model registry with the promotion gate's decisions](docs/screenshots/11-models-gate.png) |

More in [docs/screenshots](docs/screenshots/), including dark theme and a 390 px phone layout.

## Features

**Product**

- Uploads of orders, products and inventory (CSV or gzip); API ingest with scoped keys; quarantine with reasons.
- Catalogue with demand classes (smooth, erratic, intermittent, lumpy), history and data-quality flags.
- In-app backtests with bootstrap confidence intervals, per-class breakdowns and a stock replay against the shop's
  N-weeks rule at matched inventory.
- Model registry, gate preview, admin-approved promotion, rollback; gate decisions recorded with their statistics.
- Forecasts with fan charts and accessible data tables; order proposals with explanations, four-eyes approval and
  formula-safe CSV export.
- Weekly cycle: score last week's forecasts, check the coverage breach rule, roll back, forecast, draft a proposal.

**Platform**

- Accounts with argon2id passwords, e-mail verification, password reset, opaque server-side sessions in a
  `__Host-` cookie, CSRF tokens plus an Origin check, TOTP MFA with encrypted secrets and recovery codes.
- Organisations with owner, admin, analyst and viewer roles; invitations; ownership transfer.
- Multi-tenancy enforced twice: in every query and by PostgreSQL row-level security (`FORCE`) on every tenant
  table, with composite tenant foreign keys ([ADR-0002](docs/adr/0002-row-level-security.md),
  [ADR-0012](docs/adr/0012-schema-level-tenant-integrity.md)).
- Plans with entitlements (SKUs, members, backtests, API keys), Stripe Checkout and Customer Portal, verified and
  idempotent webhooks; usage metering.
- Audit log, organisation export (ZIP), organisation and account deletion, retention jobs for personal data.
- Postgres job queue (`SKIP LOCKED`, heartbeats, reaper, per-job child processes with time limits).
- Rate limits in Postgres token buckets for sign-in, registration, e-mails, MFA, uploads and proposals.

## Architecture

A modular monolith: one FastAPI application and one worker image over PostgreSQL 17, plus a React SPA served by
nginx ([ADR-0001](docs/adr/0001-modular-monolith-postgres-queue.md)). The ML library (`src/stockwright/ml`)
imports nothing from the web platform, so the same code runs in the product and in the offline experiments.

- [ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md): the binding contract (modules, schema, API, jobs, security
  model, configuration, failure handling).
- [Architecture decision records](docs/adr/README.md) (13), [product requirements](docs/product/PRD.md),
  [threat model](docs/security/THREAT_MODEL.md).

## Evaluation

Two protocols use the same library code.

- **In-app backtests** run per tenant on its own data: family chosen on a selection window, every reported figure
  and the gate's evidence from a held-out evaluation window, bootstrap intervals over SKUs.
- **A pre-registered offline experiment** on UCI Online Retail II (2,739 SKUs after the frozen cleaning rules and
  filter, three synthetic tenants with disclosed lead-time and cost profiles, 24 weekly origins split into warm-up,
  development and confirmation). The protocol was committed before any model was fit:
  [PREREGISTRATION.md](docs/experiments/PREREGISTRATION.md). Every later change is a dated entry in its
  Deviations section. How to reproduce it: [RUNNING.md](docs/experiments/RUNNING.md).

Primary metric: scaled quantile loss over levels 0.1–0.9 (fev-bench); also WQL, MASE, WAPE, CRPS from quantiles,
interval coverage, Winkler scores and PIT histograms. Paired comparisons use SKU bootstraps, Wilcoxon-Holm and
Diebold-Mariano-HLN tests. Model and data documentation: [MODEL_CARD](docs/models/MODEL_CARD.md),
[DATA_CARD](docs/data/DATA_CARD.md).

**Results of the full pre-registered run** (2026-12-07, run `full-c9dffc8`, all stages at one clean commit;
[published report](docs/experiments/results/full-c9dffc8/README.md)). Confirmation origins, 2,739 SKUs, 95 %
bootstrap intervals over SKUs:

| Hypothesis | Outcome |
|---|---|
| H3: best model beats seasonal naive | **Met.** Chronos-2's per-SKU SQL is 0.623 lower [0.582, 0.665], fev skill score 0.77, better on 90 % of SKUs; LightGBM is statistically tied with it |
| H2: champion intervals within ±3 pp | **Not met.** 95 % intervals cover 96.9 %; 80 % intervals over-cover at 87.4 % |
| H1: more demand filled than the 4-week rule at the same stock | **Not met.** Per tenant −0.8, +1.6 and +1.2 points; every interval includes zero |
| H4: gate promotes an equal challenger ≤ 5 % of the time | **Not met.** 5 % to 14 % per tenant at a single look (0.2 % to 1 % across a lineage of looks) |
| H5: injected ingest faults caught | **Met.** 100 of 100 trials |

The forecasts are strong; turning them into better orders than a 4-week rule at the same stock is not shown on
this dataset, and the promotion gate needs re-calibrating. Each outcome is reported as pre-registered.

Why this project was chosen over ten others: [PROJECT_SELECTION](docs/research/PROJECT_SELECTION.md).

## Engineering

| | |
|---|---|
| Python tests | 1,887 (`pytest --co -q`): ML 423, platform 307, product 73, security 753, reliability 49, operations 217, experiments 65 |
| Web tests | 421 Vitest; 13 Playwright against a mocked API under the production CSP (axe checks in light and dark, 360 px); 11 Playwright against the real API, worker and database |
| Static checks | ruff, `mypy --strict`, ESLint (typescript-eslint strict, jsx-a11y), Prettier, bandit, pip-audit, npm audit, gitleaks |
| CI (GitHub Actions, actions pinned by commit SHA) | lint, typecheck, tests with a PostgreSQL 17 service, slow tests, Python security, web checks and build, secret scan, Docker build with a compose smoke test, Playwright against the compose stack |

- **Security testing** ([SECURITY_TESTING](docs/security/SECURITY_TESTING.md),
  [issue register](docs/security/ISSUES.md)): every route against every role and API-key scope, cross-tenant id
  substitution, CSRF and Origin, headers, input and upload abuse, MFA and reset flows, webhook signatures, direct
  RLS probes, plus GitHub CodeQL. 17 findings recorded: 13 fixed with regression tests, 3 accepted with reasons,
  1 open (mitigated).
- **Reliability** ([RELIABILITY](docs/operations/RELIABILITY.md)): worker SIGKILL and SIGTERM mid-job, time
  limits, database connection loss and outage, disk full, corrupt artifacts, concurrent promotion; migration round
  trips, schema drift and constraint audits; tested backup and restore. RPO is the backup interval (24 h by
  default).
- **Performance** ([BENCHMARKS](docs/benchmarks/BENCHMARKS.md), one laptop, load recorded): rebuilding weekly
  demand from 100,000 order lines went from 10.22 s to 0.96 s, bulk ingest of 300,000 lines from 16.42 s to
  9.31 s, and `GET catalog/{sku}` at 1,000 SKUs from a p50 of 21.47 ms to 9.02 ms.
- **Operations:** [RUNBOOK](docs/operations/RUNBOOK.md) (deployment, secrets and rotation, backups and restore,
  incident playbooks), [OBSERVABILITY](docs/operations/OBSERVABILITY.md) (metrics, alerts, operator queries).
- **Privacy:** [PRIVACY_REVIEW](docs/privacy/PRIVACY_REVIEW.md), an engineering review of data inventory,
  retention, export and deletion; not legal advice.
- **Readiness:** [SaaS_Production_Readiness_Report.md](SaaS_Production_Readiness_Report.md)
  ([PDF](SaaS_Production_Readiness_Report.pdf)): scorecard, release gates and a CONDITIONAL GO recommendation
  with the conditions for a paid launch.

## Quick start

Requirements: Docker with Compose v2.

```sh
make env                                  # deploy/.env, .env.postgres, .env.migrate with fresh secrets
make up                                   # build, migrate, start; http://localhost:8080 (WEB_PORT)
make seed-demo DEMO_EMAIL=you@example.com # demo tenant; the password is read from the terminal
```

`make help` lists every target. The demo tenant loads the bundled 42-SKU sample through the real ingest pipeline,
runs a backtest, promotes a champion through the gate, forecasts and drafts a proposal.

### Development

Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 24, and a PostgreSQL 17 server for the database tests:

```sh
make setup                                # Python deps from uv.lock, web deps, git hooks
docker run -d --name stockwright-pg -p 127.0.0.1:54329:5432 \
  -e POSTGRES_PASSWORD=devpostgres postgres:17-alpine
make test                                 # Python tests (STOCKWRIGHT_TEST_DATABASE_URL selects another server)
make web                                  # web install, typecheck, lint, unit tests, build
make e2e-fullstack                        # throwaway database, seeded demo, API, worker, SPA, Playwright
```

On macOS LightGBM needs an OpenMP runtime: `make setup` finds the one shipped with torch, scikit-learn or Homebrew
(`brew install libomp`), or stops and says how to install one.

### Configuration

Settings are environment variables with the `STOCKWRIGHT_` prefix, all documented in
[deploy/.env.example](deploy/.env.example). In `production` the application refuses to start with unsafe values
(weak encryption key, file outbox, insecure cookies, a non-HTTPS origin, the owner database role).

## Repository layout

```
src/stockwright/ml/     ML library: data contracts, features, models, calibration, metrics, statistics,
                        sample paths, decisions, replay simulator, promotion gate, artifacts
src/stockwright/app/    FastAPI platform and product: models, security, services, API, worker
migrations/             Alembic migrations, including row-level security and grants
web/                    React + TypeScript SPA, Vitest and Playwright tests
experiments/            Pre-registered offline pipeline and design studies
kaggle/                 Packaging to run the offline pipeline as Kaggle kernels
deploy/                 Dockerfile, compose, nginx, Postgres bootstrap, backup and restore
benchmarks/             Benchmark scripts and raw results
tests/                  Python test suites (ML, platform, product, security, reliability, operations)
docs/                   Product, architecture, ADRs, experiments, models, data, security, operations, privacy
```

## Limitations and roadmap

- **The promotion gate is oversized at a single look** on real losses (H4): fix its size with larger blocks or a
  SKU-clustered bootstrap before reading its p-values at face value. Promotions also need an admin's approval.
- **No demonstrated gain over the shop's rule at matched stock** on the public dataset (H1); the in-app replay
  re-measures this for each tenant before any model drives orders.
- **Order proposals are computed inside the request** (rate-limited per organisation). Catalogues near the plan
  limits need proposal creation moved into a job (ISSUES SEC-08).
- **Calibration is marginal over bins, not per SKU**, and on synthetic lumpy panels the order-up-to level comes
  out above the level the true demand would need (median 1.1 to 1.4 times it at a 95 % target); the decision
  replay measures the effect on real data instead of assuming it away ([MODEL_CARD](docs/models/MODEL_CARD.md)).
- **Rollback needs a previous champion.** A first champion that breaches stays in place, flagged on the Forecasts
  and Orders pages. Breaches are detected by the weekly cycle, and rollback latency has not been measured.
- **No point-in-time recovery** (backups are nightly), no WebAuthn (TOTP only), and no load testing beyond the
  single-machine benchmarks.
- **Integrations** (Stripe, SMTP) are tested against local fakes; the compose stack and Docker build run in CI.

## Data and licence

- Demo data and the offline experiment use the [UCI Online Retail II](https://doi.org/10.24432/C5CG6D) dataset by
  Daqing Chen, licensed CC BY 4.0. The demo sample drops customer identifiers; how it was derived is in
  [src/stockwright/app/demo/README.md](src/stockwright/app/demo/README.md).
- Code: Apache License 2.0, see [LICENSE](LICENSE).
- Security issues: please report them privately through a GitHub security advisory on this repository rather than
  a public issue.
