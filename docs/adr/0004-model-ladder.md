# ADR-0004: A model ladder from naive baselines to a zero-shot foundation model; no LLM

Status: accepted (2026-12-07)

## Context
Weekly retail demand for small merchants is short (about 1–2 years) and mostly intermittent or lumpy. Published
benchmarks show that no single model family wins everywhere. Foundation models are strong zero-shot but sometimes
lose to simple methods on intermittent data. Gradient-boosted global models are strong when tuned.

## Decision
Every backtest runs a fixed, pre-registered ladder:
- naive, seasonal naive and moving average;
- Croston-SBA and TSB for intermittent demand;
- non-seasonal AutoETS;
- a global LightGBM quantile model per tenant;
- Chronos-2 zero-shot when the optional `tsfm` extra and weights are present.

The champion is chosen per tenant from evidence. Models are never trained across tenants. Foundation models are
not fine-tuned.

## Alternatives considered
- **A single model** (only LightGBM or only a foundation model). Untested assumptions about which family wins.
- **An LLM-based explanation layer.** It adds cost and an unverifiable failure surface without improving the
  decision. Explanations are deterministic (drivers, class, coverage history).

## Consequences
The product can say which method won for this merchant and by how much, with confidence intervals. Foundation
models are optional, so the core image stays small and runs without a GPU.
