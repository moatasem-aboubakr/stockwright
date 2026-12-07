# ADR-0006: Model promotion via a block-bootstrap gate with alpha spending plus human approval

Status: accepted (2026-12-07)

## Context
Swapping a tenant's champion on noise changes order quantities without a real improvement. Repeated weekly checks
inflate false promotions if each check uses a fixed significance level.

## Decision
- A challenger is promoted only if a one-sided moving-block bootstrap of the per-origin, SKU-averaged
  scaled-quantile-loss difference rejects "not better" at `alpha_k = 0.05 · 2^-k` for the k-th look in its lineage.
  The sum over looks is ≤ 0.05.
- An admin then approves. Every decision and its statistics are audit-logged.
- The gate's false-promotion rate is measured with A/A replays, and its power with injected improvements.

## Alternatives considered
- **Promote on any point improvement.** Promotes noise.
- **A paired t-test per check.** Ignores serial dependence between overlapping horizons and the repeated looks.

## Consequences
Promotions are rarer and defensible. Small genuine gains may take several weeks to clear the gate, which is
acceptable for weekly replenishment.
