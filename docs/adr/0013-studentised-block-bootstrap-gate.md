# ADR-0013: Studentised moving-block bootstrap for the promotion gate; looks numbered from 1

Status: accepted (2026-12-07). Refines [ADR-0006](0006-promotion-gate.md).

## Context
ADR-0006 promotes a challenger when a one-sided moving-block bootstrap of the per-origin, SKU-averaged loss
difference rejects "not better" at `alpha_k = 0.05 · 2^-k`. Two problems appeared when the gate was implemented
and measured on synthetic A/A data:

1. **Size.** A plain (percentile) moving-block bootstrap of the mean ignores the uncertainty of the variance
   estimate. At the handful of origins a gate sees in practice (T = 8–12 weekly origins), it promoted an equally
   good challenger about 10 % of the time against a nominal 2.5 % at the first look. That fails the
   pre-registered target (H4: at most 5 % false promotions).
2. **Look numbering.** With `k` starting at 0 the first look alone spends the full `alpha` and the sum over looks
   is `2 · alpha`; the "sum ≤ 0.05" claim of ADR-0006 holds only if looks are numbered from 1.

## Decision
- The gate uses a **studentised moving-block bootstrap (bootstrap-t)** (Künsch 1989; Götze & Künsch 1996): with
  block length `b`, the observed mean is studentised by the overlapping-block standard error; each resample draws
  `T // b` blocks, is centred on the mean of the overlapping block means and studentised by its own block-means
  standard error. The p-value is `(1 + #{pivot* ≥ observed pivot}) / (1 + B)`.
- Resamples with no studentiser (the same block drawn every time) count as ±∞ pivots. This is conservative: with
  `b = 3` and only two blocks (T ≤ 8) the expected p-value is at least 1/36, above the first look's 0.025, so the
  gate practically always keeps the champion until more origins accumulate. The floor holds in expectation only:
  at T = 8 with a single block mean above the centre, Monte Carlo variation over the resamples can take the
  p-value just below 0.025. Fewer than `2b` origins gives `insufficient_data`.
- Looks are numbered from 1: `alpha_k = alpha · 2^-k`, `k ≥ 1`, so the spent alphas sum to at most `alpha`.
- The reported interval is the bootstrap-t interval at confidence `1 − 2·alpha_k`, whose lower end matches the
  one-sided test.

## Alternatives considered
- **Percentile moving-block bootstrap (as first specified).** Oversized at small T, as measured above.
- **Dropping degenerate resamples instead of counting them as ±∞.** Leaves a bootstrap distribution with very few
  support points; it promoted an equal challenger in about 16 % of replays at T = 6.
- **Diebold-Mariano with the HLN correction.** Available in `ml/stats.py` for reporting. It was not adopted for
  the gate because it would replace the pre-registered block-bootstrap family with a different test; its size in
  this setting was not measured.

## Consequences
- On iid synthetic nulls the measured first-look promotion rate is at or below the nominal 0.025 (about
  0.013–0.023 at T = 9–16). Pooled over 800 synthetic A/A replays it was 3.4 %, above the first-look nominal
  2.5 % but within H4's 5 % target. Real-data A/A rates are measured by the H4 experiment.
- The gate is still oversized (about 0.05–0.07 at the first look) when per-origin differences stay correlated
  beyond the 3-week block (AR(1) ρ = 0.5); this is recorded as a known limitation, and the block length remains
  the pre-registered 3.
- Promotions need more origins than before; small genuine gains take longer to clear the gate.
- The change is a deviation from the frozen protocol and is listed in the pre-registration's Deviations section.
