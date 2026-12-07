# Stockwright product requirements

## Problem

A retailer with a few hundred to a few thousand SKUs decides every week what to reorder. Most do it with a
spreadsheet rule: "order enough to cover N weeks of recent average sales". The rule ignores uncertainty. Steady
sellers end up overstocked, erratic sellers run out, and nobody can say which N is right.

Forecasting tools exist, but the market has thinned out and changed shape:

- Amazon Forecast closed to new customers in July 2024, and AWS discontinued Lookout for Metrics.
- Shopify's Stocky was retired in August 2026.
- Mid-market planners are priced for larger teams, and reviewers complain about opaque recommendations and price increases.

The research behind this choice is in [`docs/research/`](../research/).

Small teams lack three things:

1. **Calibrated uncertainty.** If a tool says it is 90 % confident, stock should cover demand nine weeks in ten.
2. **A decision, not a chart.** The output they need is how many units to order, why, and what that buys in fill rate.
3. **Evidence before trust.** Before relying on a tool, they want a replay on their own history comparing it with
   the rule they use today.

## Users

| Persona | Needs |
|---|---|
| Owner / buyer at a small retailer or wholesaler (200–5,000 SKUs) | a weekly order list they can trust and export to their supplier |
| Operations analyst | upload data, inspect forecasts and quality issues, propose orders |
| Finance or second approver | approve orders over budget, see the expected service level and cost |

## Value proposition

From the merchant's own order history, Stockwright:

- produces **calibrated weekly demand ranges**;
- turns them into **reorder quantities** under the merchant's lead times, pack sizes and budget;
- **proves the benefit on their own history** before they rely on it.

Each tenant's model is promoted only through a statistical gate, and it rolls back automatically if its live
coverage drifts.

## Core workflows

1. **Onboard.** Create an organisation, invite teammates with roles, upload order history (CSV template or API key).
2. **Validate.** Data contracts accept, quarantine or reject rows. The quality report explains every quarantined
   row and every rejected file.
3. **Prove.** Run a rolling-origin backtest. The evidence report compares models, checks calibration, and shows the
   fill rate the calibrated policy reaches against the merchant's current rule at matched inventory.
4. **Decide.** Generate an order proposal from the champion model, current stock and supply settings. Per SKU it
   shows quantity, order-up-to level, expected fill rate and expected cost.
5. **Approve and export.** An analyst proposes and an admin approves. The PO CSV export is audit-logged.
6. **Operate.** Each week new actuals arrive and the cycle runs: score last week's forecasts, update coverage
   monitoring, roll the champion back to the previous one on a breach, forecast again and draft an order
   proposal. The cycle never promotes: promotion is a separate admin action that runs the statistical gate.
   Scoring a shadow challenger in the cycle is planned.

## Functional requirements

| ID | Requirement |
|---|---|
| FR-1 | Email/password accounts with email verification, password reset, TOTP MFA with recovery codes, session list and revocation, account deletion |
| FR-2 | Organisations with owner/admin/analyst/viewer roles, invitations, ownership transfer, audit log |
| FR-3 | Scoped API keys for programmatic ingest |
| FR-4 | CSV ingest of order lines, products and inventory snapshots through data contracts, with a quarantine report and idempotent re-upload |
| FR-5 | Catalogue with demand class, history and data-quality flags per SKU |
| FR-6 | Backtest over the model ladder (baselines, intermittent-demand methods, ETS, LightGBM quantile, optional foundation model) with conformal calibration and a decision replay against the merchant's rule |
| FR-7 | Model registry with candidate/champion/archived/rejected stages (a `shadow` stage is reserved in the schema but nothing assigns it yet; shadow scoring is planned), a statistical promotion gate requiring admin approval, manual and automatic rollback |
| FR-8 | Forecast runs with calibrated quantiles per SKU and horizon; SKU drill-down |
| FR-9 | Order proposals with (R,S) policy, MOQ and case-pack rounding, budget cap, approve/reject, formula-safe CSV export |
| FR-10 | Weekly cycle: scoring, rolling 80 %/95 % coverage monitoring, breach-triggered rollback |
| FR-11 | Plans with entitlements (SKUs, members, backtests per month, API keys), usage metering, Stripe checkout and webhooks when configured |
| FR-12 | Organisation data export and deletion |

## Non-functional requirements

| ID | Requirement | Verification |
|---|---|---|
| NFR-1 Security | OWASP ASVS-aligned controls: argon2id, secure sessions, CSRF, MFA, rate limiting, RLS tenant isolation, audit logging | security test suite, scanners, threat model |
| NFR-2 Correctness | ML results reproducible from pinned data, seeds and code; leakage tests in CI | experiment reports, CI |
| NFR-3 Performance | p95 < 300 ms for read endpoints at 20 concurrent users on the reference machine; weekly cycle for 3k SKUs bounded and reported | benchmark scripts |
| NFR-4 Reliability | durable jobs with retries, timeouts and idempotency; no partial writes; graceful shutdown | failure-injection tests |
| NFR-5 Accessibility | WCAG 2.2 AA for core screens; keyboard operable | axe checks, manual review |
| NFR-6 Operability | health/readiness endpoints, Prometheus metrics, JSON logs, documented backup and restore | runbook, CI |

## Plans

| Plan | SKUs | Members | Backtests / month | API keys |
|---|---|---|---|---|
| Free | 500 | 2 | 10 | 1 |
| Team | 5,000 | 10 | 100 | 5 |
| Business | 20,000 | 50 | 1,000 | 20 |

## Non-goals

- **Integrations.** No Shopify, POS or ERP connectors. The CSV template and the ingest API are the integration
  path; ADR-0007 describes how a connector would be added.
- **Planning scope.** No multi-location network optimisation, no pricing or markdown optimisation, no daily
  granularity.
- **Content.** No LLM chatbot or generated narratives.
- **Claims.** No claims about realised savings. Simulated money figures are labelled as simulated.
- **Infrastructure.** No Kubernetes, message broker or vector database.

## Success metrics

- **Product.** On the merchant's own history, the backtest shows a fill-rate improvement over their rule at matched
  inventory, or honestly shows none.
- **ML.** Post-calibration coverage within ±3 pp of nominal; the best model beats seasonal naive on scaled quantile
  loss. Both are pre-registered in [`PREREGISTRATION.md`](../experiments/PREREGISTRATION.md).
- **Operations.** 100 % of injected data faults are caught at ingest; a coverage breach is rolled back by the
  weekly cycle that detects it (target: within 60 s of detection). Breaches are only detected in weekly cycles,
  and rollback latency has not been measured yet.

## Acceptance criteria (release gates)

1. All critical journeys pass end-to-end: sign up, verify, create org, upload, backtest, promote, forecast,
   propose, approve, export, weekly cycle, rollback.
2. Cross-tenant access tests pass through both the API and raw SQL as the application role.
3. No known unresolved Critical or High security or correctness issue.
4. Experiment results reproduce from the documented commands.
