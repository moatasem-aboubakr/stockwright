# ADR-0006: Model promotion via a block-bootstrap gate with alpha spending plus human approval

Status: accepted (2026-12-07). Refined by [ADR-0013](0013-studentised-block-bootstrap-gate.md) (test statistic,
look numbering).

## Context
Swapping a tenant's champion on noise changes order quantities without a real improvement. Repeated weekly checks
inflate false promotions if each check uses a fixed significance level. A gate that tests the same origins the
family was chosen on is optimistic: choosing the best of several families on those origins inflates the
false-promotion rate above alpha.

## Decision
- **Held-out evidence.** The in-app backtest runs three consecutive windows of weekly origins: warm-up
  (calibration residuals only, never scored), selection, then evaluation (`STOCKWRIGHT_BACKTEST_WARMUP_ORIGINS`,
  `..._SELECTION_ORIGINS`, `..._SCORED_ORIGINS`; defaults 4, 6, 12).
  - The family is chosen on the selection window. The candidate with the lowest mean scaled quantile loss wins,
    and only forecast weeks observed by the first evaluation origin count, so no actual that the evaluation
    window scores influences the choice. The calibration variant is fixed (`mondrian`) and is not selected.
  - Every reported figure (headline, family table, per-class breakdown, decision replay) comes from the
    evaluation window only. So do the per-origin losses stored with the candidate for the gate.
  - The summary reports `data.selection_origins`, `data.evaluation_origins` (also kept as `data.scored_origins`),
    `data.selection_cutoff` and each family's `selection_sql`.
- **Gate.** A challenger is promoted only if a one-sided moving-block bootstrap of the per-origin, SKU-averaged
  scaled-quantile-loss difference rejects "not better" at `alpha_k = 0.05 · 2^-k` for the k-th look in its
  lineage. Looks are numbered from 1, so the sum over looks is ≤ 0.05 (ADR-0013).
  - The reference is the current champion, replayed on the same origins and SKUs in the same backtest. With no
    champion it is the seasonal-naive benchmark (naive when the candidate is seasonal naive).
  - With block 3 the gate needs at least 6 evaluation origins to run (fewer gives `insufficient_data`). It can
    practically promote only from 9 on: at T = 6 or 7 the bootstrap p-value cannot fall below `alpha_1`, and at
    T = 8 promotions are rare (see `ml/gate.py`). The one exception is when every block mean is exactly equal,
    for example a constant loss difference. There is then no variance to bootstrap, the sign alone decides, and a
    positive difference promotes at any T ≥ 6.
- **Human approval after the gate, in two steps:**
  1. **Preview (read only).** `GET /orgs/{org_id}/models/{model_id}/gate-preview` returns what the gate would
     decide now: reference, look, `alpha_k`, statistic, p-value, interval, number of evaluation origins, outcome and
     `would_promote`. It writes nothing: no decision row, no stage change, no audit entry, and no look is used
     up. Viewers and above, and API keys with the `read` scope, may call it. It reveals nothing beyond the
     backtest evidence and gate decisions those readers already see, and its cost is one bootstrap bounded by
     `STOCKWRIGHT_GATE_BOOTSTRAP_RESAMPLES`.
  2. **Approval.** `POST /orgs/{org_id}/models/{model_id}/promote` (admin or owner, session only) is the human
     approval.
     - Under the organisation row lock it re-runs the gate on the same evidence and seed and records the
       decision. That gives the preview's numbers unless something changed in between: a different champion
       (`stale_evidence`), or another candidate's decision against the same champion. That decision uses up the
       look, so this one is tested at the next look's smaller `alpha_k`.
     - A passing gate promotes the candidate and records the admin as `approved_by`. A failing gate keeps the
       champion and marks the candidate rejected; `approved_by` stays empty.
     - The gate can veto an admin's approval; an admin cannot override the gate.
     - Each (champion, challenger) pair is decided once (`gate_already_decided`). Evidence produced against a
       different champion is refused (`stale_evidence`).
- Every recorded decision and its statistics are audit-logged (`model.promoted`, `model.promotion_refused`).
- The gate's false-promotion rate is measured with A/A replays, and its power with injected improvements.

## Alternatives considered
- **Promote on any point improvement.** Promotes noise.
- **A paired t-test per check.** Ignores serial dependence between overlapping horizons and the repeated looks.
- **Select and test on the same origins.** Simpler and uses every origin for both. The selection effect biases
  the evidence towards the chosen family, so the gate's size no longer holds.
- **Gate inside a single promote call with no preview.** The admin would approve without seeing the evidence the
  gate will use. The preview costs one read-only endpoint.

## Consequences
- Promotions are rarer and defensible. Small genuine gains may take several weeks to clear the gate, which is
  acceptable for weekly replenishment.
- A backtest needs `warm-up + selection + evaluation` origins plus the horizon and the minimum history: 43 weeks
  with the defaults (4 + 6 + 12 origins, horizon 8, 13 weeks of history), up from 37. That means 22 origins per
  backtest instead of 16.
- The selection window uses truncated horizons (only weeks up to the first evaluation origin), so the choice
  rests on fewer forecast weeks than the evaluation. That is the price of keeping the evaluation window
  untouched.
