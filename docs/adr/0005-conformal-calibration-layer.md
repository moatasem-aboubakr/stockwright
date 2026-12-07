# ADR-0005: Calibration as a separate conformal layer, binned by demand class and horizon

Status: accepted (2026-12-07)

## Context
Order-up-to levels are quantiles. If the 95 % quantile is really an 85 % quantile, the merchant runs out of
stock. Raw quantile models (gradient boosting, foundation models) are often miscalibrated, and point models
(Croston, ETS used as a point method) have no distribution at all.

## Decision
- A model-agnostic calibration layer. For each quantile level and bin (Syntetos-Boylan class × horizon), it adds
  the finite-sample conformal quantile of past residuals `y − q̂`. The residuals come only from origins whose
  targets were already observed.
- Residuals are normalised by the SKU's scale at the origin (mean absolute one-step naive error) before the
  quantile is taken, and the offset is multiplied back by the SKU's scale when applied (normalised conformal).
  *Amended 2026-12-07:* the first implementation pooled residuals in demand units, so a bin mixing slow and
  fast sellers gave a SKU selling a few units a week the spikes of SKUs selling hundreds (orders many times
  too large) and gave fast lumpy SKUs intervals that were too narrow, while pooled coverage still looked nominal.
  *Amended 2026-12-07 (later the same day):* the scale winsorises each week-to-week change at 3 times the SKU's
  median non-zero change. The plain mean let one wholesale-sized week multiply that SKU's offsets and orders;
  `experiments/studies/calibration_scale.py` compares the candidates (MODEL_CARD, Calibration).
- Small bins fall back to coarser bins.
- An online quantile-tracking variant adapts to drift.
- The variant is chosen on development origins only, using target weeks before the first confirmation origin.

## Alternatives considered
- **Per-SKU calibration.** Too few residuals per SKU (one per week per horizon).
- **Parametric distributions** (negative binomial around a mean). Easy to misspecify for lumpy wholesale demand.

## Consequences
- Every model in the ladder produces a calibrated predictive distribution through the same code.
- The guarantee is marginal over the bin: normalising by scale makes SKUs of different volume comparable but does
  not make coverage hold per SKU. A bin that falls back to a coarser bin still pools demand classes.
- Exchangeability does not hold for time series, so coverage is measured, not assumed. It is monitored after
  go-live and triggers rollback when it breaks.
