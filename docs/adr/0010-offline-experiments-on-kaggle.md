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

## Amendment (2026-12-07): the full run that the results report ran locally
Kaggle access was not available to the project when the full run was due, and the owner asked for it to run
locally instead. It ran on the development laptop (Apple M5, 10 cores, 16 GiB) at low priority (nice 15, four
threads for LightGBM and the numeric libraries), from a clean git worktree pinned to one commit so that every
stage record names that commit with a clean tree. The foundation models loaded their pinned weights from the
local Hugging Face cache with `HF_HUB_OFFLINE=1`. Each stage record holds the host, CPU count, load average and
peak memory. The `kaggle/` packaging is unchanged and still the route for re-running the protocol off this
machine; it has not been exercised on Kaggle.
