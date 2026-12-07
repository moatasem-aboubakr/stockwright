# Running the experiments

The protocol is frozen in [PREREGISTRATION.md](PREREGISTRATION.md). The pipeline in `experiments/` implements it
with the `stockwright.ml` library, so the product and the experiments share their code. Full runs execute as
Kaggle kernels (ADR-0010). On a laptop you run only the smoke check, which uses a tiny panel and finishes in seconds.

## What the pipeline does

| Stage | Pre-registration | Output (`experiments/runs/<run_id>/`) |
|---|---|---|
| `prepare` | §2: cleaning rules 1–8, weekly panel, SKU filter at 2011-04-25, tenants by `sha256(stock_code) % 3`, lead-time profiles, unit cost = 0.6 × median price | `prepare/` |
| `forecasts` | §3–4: rolling-origin backtest over 24 origins, one tenant per call; LightGBM refit every 4 origins, local models at every origin, Chronos zero-shot | `forecasts/raw/<tenant>/<model>.parquet` |
| `calibration` | §3, §6: `none`, `global`, `mondrian`, `tracking` from the last 8 origins' observed residuals; variant chosen on development origins | `calibration/` |
| `scoring` | §5, §8 H2/H3, §9: metrics per period, model, variant, horizon, class and tenant; champion chosen on development origins; bootstrap CIs over SKUs (10,000 resamples), Wilcoxon–Holm, fev-style skill and win rate, PIT; supplementary DM–HLN | `scoring/` |
| `decisions` | §7, H1: service-level sweep against the N-weeks rule, lost-sales replay over the 16 development and confirmation weeks, frontiers, matched-inventory comparison with a bootstrap over SKUs, cost sensitivity | `decisions/` |
| `gate` | H4: A/A replays (≥ 500) and power for 5 % and 10 % improvements on real per-origin losses, plus a lineage replay across looks | `gate/` |
| `ops` | H5: five injected ingest-fault types on real order lines; runtime and peak memory of one weekly cycle | `ops/` |
| `report` | renders markdown tables and figures from whatever completed | `report/report.md`, `report/figures/` |

Development origins (9–20) and confirmation origins (21–24) are never pooled: every table has a `period`
column, and every choice (calibration variant, champion) reads development origins only.

Every stage writes a record to `stages/` with its status, start and end times, git commit, package versions,
config hash, input and output SHA-256, and host details (platform, CPU count, memory, GPUs, load average at
start and end, peak RSS). `manifest.json` merges these records and adds the machine-readable **deviations**
list (`id`, `kind`, PREREG section, expected, observed). That list covers where the library departs from the
frozen text (for example the 2,739 filtered SKUs against the pre-registered 2,775, or the studentised gate
bootstrap), the details the pre-registration leaves open, and the analyses added on top of it. The report
renders the list in full.

Each stage is resumable: if it has already completed under the same config hash it is skipped, unless you pass
`--force`. Forecasts resume per (tenant, model) unit. A run id is bound to the config it was created with, so
reusing an id with a different config is refused. All random streams derive from `constants.SEED`
(20261207) and a stable key, so a recomputed stage reproduces its output byte for byte.

## Locally: smoke check (synthetic data)

```bash
cd stockwright
# macOS only: LightGBM needs libomp; torch ships one
export DYLD_LIBRARY_PATH="$PWD/.venv/lib/python3.12/site-packages/torch/lib"
.venv/bin/python -m experiments.run all --run-id smoke-1 --smoke
open experiments/runs/smoke-1/report/report.md
```

`--smoke` selects `experiments/config/smoke.json`: 20 SKUs from a seeded synthetic order-line fixture in the
raw UCI schema, 6 origins (2 warm-up, 2 development, 2 confirmation), fast models (LightGBM with 20 rounds),
and few bootstrap and replay resamples. The report shows a "smoke run" banner, and the manifest marks the run
as `smoke_mode` and `synthetic_input`. Its numbers test the plumbing and are **not** results; `publish`
refuses smoke runs.

Measured on the development machine (Apple M5, 10 cores, shared with other work): about 12 s wall time with the
1-minute load average around 4–5, and about 0.4 GB peak RSS.

Useful options: `--set key.path=value` overrides any config value (model parameters by label, e.g.
`--set models.lightgbm.params.n_estimators=300`); `--origins N` and `--max-skus N` shorten a run;
`--input PATH` uses a real parquet written by `experiments/fetch_data.py` instead of the fixture. Full-protocol
stages are refused outside Kaggle unless you pass `--allow-local-full`. A full-mode run whose effective config
differs from `experiments/config/full.json` (any `--set`, `--origins`, `--max-skus` or other `--config`) gets a
`protocol_override` deviation listing every changed path. Such a run, like any run with synthetic input or a
SKU subset, carries a "not the pre-registered experiment" banner in its report, and `publish` refuses it.

Tests: `.venv/bin/python -m pytest tests/experiments -q` (with the same `DYLD_LIBRARY_PATH` on macOS; without
it, the end-to-end smoke test is skipped with the reason shown).

## On Kaggle: the full protocol

Requirements: the kaggle CLI 2.x (`uv tool install kaggle`) and `uv` to build the bundle. The bundle and the
kernels are private. Kaggle reaches the internet only from the kernels, which install packages from PyPI and
the PyTorch index, download UCI Online Retail II and check its SHA-256, and download the Chronos weights at
pinned revisions from Hugging Face.

1. **Authenticate** once: `kaggle auth login` (or put an API token in `~/.kaggle/`). The user name is read from
   `kaggle config view` or `KAGGLE_USERNAME`; it is never stored in the repository.
2. **Build** (offline):
   ```bash
   .venv/bin/python kaggle/build.py --run-id full-20261207 [--estimate-from <local run id>]
   ```
   This writes `kaggle/build/full-20261207/`: a dataset directory (stockwright wheel, hash-pinned requirements
   exported from `uv.lock`, the `experiments/` code and configs, `bundle.json` with per-file SHA-256) and one
   directory per kernel (`kernel.py` and a metadata template). The build fails if any file looks like a
   credential or contains a home-directory path. `--profile smoke` builds the same kernels with the smoke
   config, a cheap end-to-end rehearsal on Kaggle.
3. **Push the forecast kernels**: `.venv/bin/python kaggle/push.py --run-id full-20261207 --phase forecasts`
   (`--dry-run` prints the commands). This creates or versions the private dataset, waits until Kaggle has
   processed it, and pushes five kernels.
4. **Wait**: `.venv/bin/python kaggle/pull.py --run-id full-20261207 --status`.
5. **Push the analysis kernel** when all five are complete:
   `.venv/bin/python kaggle/push.py --run-id full-20261207 --phase analysis`. It reads the forecast kernels'
   outputs as kernel sources, merges them, and runs calibration through report.
6. **Pull**: `.venv/bin/python kaggle/pull.py --run-id full-20261207` downloads every complete kernel's output
   into `experiments/runs/full-20261207/`, merges it (identical files are skipped, colliding stage records are
   kept side by side, other conflicts are listed in `kaggle/merge_conflicts.json`), and rebuilds the manifest.
7. **Report and publish**: `report/report.md` arrives with the analysis kernel. After review, copy the curated
   report into the repository with
   `.venv/bin/python -m experiments.run publish --run-id full-20261207`. This writes to
   `docs/experiments/results/<run_id>/` and works only for complete full-protocol runs. Runs with a deviation
   of kind `smoke_mode`, `synthetic_input` or `protocol_override` are refused.

### Kernels

| Kernel | Hardware | Work |
|---|---|---|
| `forecasts-local` | CPU (4 cores) | prepare + naive, seasonal naive, moving average, Croston-SBA, TSB, ETS for all tenants |
| `forecasts-lightgbm-t0` / `-t1` / `-t2` | CPU (4 cores) | prepare + LightGBM and its second-seed A/A arm for one tenant (4 threads) |
| `forecasts-chronos` | GPU (T4) | prepare + Chronos-2 and Chronos-Bolt small for all tenants |
| `analysis` | CPU (4 cores) | merge, calibration, scoring, decisions, gate, ops, report |

Every forecast kernel runs `prepare` itself. Prepare is deterministic, so all five copies should be identical;
the merge reports any difference. The GPU kernel installs the pinned torch from the PyTorch CUDA index that
matches the driver (cu130 for driver ≥ 580, cu128 for ≥ 570, cu126 for ≥ 560), falling back to PyPI. The torch
probe is written to `kernels/forecasts-chronos.json`, and the device the models actually used is recorded in the
forecasts stage record. If CUDA is unavailable the models run on CPU, which is slower but still within the limits.

### Compute estimate

These are planning numbers, not measurements. `kaggle/build.py --estimate-from <run>` computes them from a
local run's measured timings (`experiments/pipeline/estimate.py`). The basis:

- **Measured:** a synthetic run with 100 SKUs, 6 origins and LightGBM at the pre-registered 300 rounds
  (`--smoke --set synthetic.n_skus=120 --max-skus 100 --set models.lightgbm.params.n_estimators=300 --set
  models.lightgbm_seed2.params.n_estimators=300`). It took 83 s wall time on the M5 at a load average of about
  4.3 (peak RSS 0.42 GB). LightGBM took 35.7 s per arm over the three tenants.
- **Scaled to full size:**
  - Local models scale with SKU-origins (×110, an upper bound because per-call overhead is scaled too).
  - LightGBM fits scale with training rows × rounds (×93). The full panel is bounded above by giving all 2,739
    SKUs history from 2009-12-07. Fits are then divided by an assumed 2.5× speed-up from 4 threads.
  - Each analysis stage scales by its dominant work term (rows, SKUs × paths or bootstrap resamples,
    replays × resamples).
  - Everything is multiplied by an assumed factor of 2 for a Kaggle CPU core against the M5.
  - Each kernel adds 10 minutes of setup (20 minutes on GPU) for Python, dependencies, the data download and
    `prepare`.
- **Chronos:** nothing was measured, because there is no GPU here. The estimate assumes 100 series/s (Chronos-2)
  and 300 series/s (Bolt small) on a T4, which is the published A10G throughput divided by 3.

| Kernel | Estimated hours | Kaggle limit |
|---|---|---|
| forecasts-local | 0.3 | 12 |
| forecasts-lightgbm-t0 / t1 / t2 | 0.7 each | 12 |
| forecasts-chronos | 0.6 (assumed throughput) | 12 (GPU quota applies) |
| analysis | 0.8 | 12 |

The split leaves at least a tenfold margin under each session limit, so an estimate that is off by several
times still fits. The real timings land in each stage record and in `kernels/<kernel>.json`, with the CPU count
and load average of the Kaggle host.

## Not covered here

- **Rollback latency.** H5's claim that rollback completes within 60 s of a coverage breach is not measured,
  here or in the product tests. The product detects a breach only inside a weekly-cycle job and rolls back in
  the same transaction, so the delay is set by the cycle schedule. The product tests check that a breach rolls
  the champion back and queues the notices, not the latency. The `ops` stage records the part as
  `not_evaluated_here` with the deviation `h5_rollback_out_of_scope` (PREREGISTRATION D18).
- **Timeouts.** A kernel that times out leaves its completed units in `/kaggle/working`. A re-pushed kernel
  starts from an empty working directory, so resuming across kernel versions needs the earlier output attached
  as a source.
