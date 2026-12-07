# ADR-0010: Full-scale experiments run as Kaggle kernels; in-product compute bounded by plan quotas

Status: accepted (2026-12-07)

## Context
The reference development machine is a shared laptop. Full experiments (24 origins × ~2,800 SKUs × 9 models,
500+ gate replays, foundation-model inference) would monopolise it for hours. The owner asked for heavy work to run
elsewhere. Hugging Face is also unreachable from the development network.

## Decision
- Experiments are plain scripts in `experiments/`, using the same library code as the product.
- They run as Kaggle kernels: the `kaggle/` folder packages the wheel and the pinned dataset and pushes the
  kernel. Outputs come back as artifacts.
- Local runs use small fixtures.
- In the product, backtest size is bounded by plan entitlements (SKUs, runs per month).

## Consequences
- Results come from a documented, reproducible environment with its hardware recorded. Anyone can re-run them on
  Kaggle or locally.
- Runtime figures in reports state which hardware produced them.
