# R5: Compute feasibility on an Apple M5 laptop (16 GB, no CUDA)

**As of:** 2026-12-07
**Question:** What can a portfolio-grade AI/ML SaaS run locally on an Apple M5 laptop with 16 GB unified memory, using CPU and PyTorch MPS only? Covered: zero-shot time-series foundation models (TSFMs), classical and GBDT forecasting at thousands of series, TabPFN, small cross-encoder rerankers, small local LLMs, and the Python package ecosystem and its licenses.

**Evidence labels used in this report**
- **[V]**: verified from a primary source fetched in this session (repo, paper, official docs, PyPI or GitHub API).
- **[S]**: secondary source (news site, mirror, aggregator), or a primary source seen only through a search snippet.
- **[M]**: measured on the target machine in this session. **Important caveat:** the machine was under heavy load from other processes during every measurement (load average 34 to 69 on 10 cores). Treat every [M] number as a **pessimistic upper bound on latency** and a lower bound on throughput.
- **[E]**: my estimate, extrapolated from the cited numbers. Not measured.
- **UNVERIFIED**: I could not confirm it from a primary source in this session.

**Session limitations:** Hugging Face (`huggingface.co`, web pages and API) timed out for the whole session, so some model-card license fields come from mirrors, search snippets, or the license layers on Ollama pages. The web-search budget ran out near the end of the research. Nothing that needed only one more search was left out on purpose; those gaps are marked UNVERIFIED.

---

## 0. Bottom line

1. **Zero-shot TSFM inference is easily feasible on the M5.** Every candidate model has at most about 230M parameters and fits in at most 1 GB of weights. Published CPU-only laptop numbers put Chronos-2 at about 0.09 s and Chronos-Bolt-small at about 0.10 s per forecast on a Ryzen 7 8845HS with 16 GB [V]. On this M5, TimesFM 2.5 ran at 24 to 37 ms per series batched, even under heavy load [M]. Forecasting about 5,000 series takes minutes, not hours [E].
2. **License, not compute, is what separates the models.** Apache-2.0: Chronos-Bolt, Chronos-2, the new Chronos-3, TimesFM 2.5 and TiRex-2. Non-commercial: TimesFM 3.0 weights and Moirai 2.0 (CC-BY-NC-4.0 [S]). TiRex 1.x is under the NXAI Community License: commercial use is allowed with attribution, and a paid license is required above €100M revenue [V].
3. **Classical baselines are cheap enough to always run.** In fev-bench on a 16-vCPU box, AutoETS took 3.5 s, AutoTheta 3.3 s and AutoARIMA 19.5 s per 100 series [V]. A full AutoETS + AutoTheta + MSTL baseline on 1k to 10k series runs in minutes on the M5 [E]. AutoARIMA is the slow one, at tens of minutes for about 10k series [E].
4. **LightGBM is CPU-only on macOS (no GPU build) and needs `libomp`.** On this machine, `import lightgbm` fails until `libomp` is installed [M][V]. A global model over thousands of series, with about 1M rows, trains in a few minutes at most [E][M proxy].
5. **TabPFN v2** is commercially usable (Apache-2.0 plus attribution) but limited to 10k rows, 500 features and 10 classes, and on CPU it defaults to a 1,000-sample cap [V]. Every newer local TabPFN (2.5, 2.6 and 3) has non-commercial weights [V]. TabPFN-3.5's weight license is described inconsistently [S]. TabPFN-TS is about 100× slower than other TSFMs in fev-bench [V].
6. **MiniLM cross-encoder reranking is fine for interactive use.** It scores about 100 to 150 query-passage pairs per second on MPS at about 200 tokens, even under load [M]. Reranking the top 20 to 50 candidates fits a sub-second budget [E].
7. **Local LLMs: 3B to 9B models at 4-bit are the practical ceiling for 16 GB.** On the base M5, llama.cpp runs a 7B Q4_0 model at **31.9 tok/s generation and 723 tok/s prompt processing** [V]. Apache-2.0 or MIT options include Qwen3, Qwen3.5, Gemma 4 and Phi-4-mini [V]. gpt-oss-20b (14 GB) and 30B MoE models do not fit comfortably [V][E].

---

## 1. Target machine profile

| Item | Value | Label |
|---|---|---|
| SoC | Apple M5: 10 CPU cores (4 performance + 6 efficiency) | [M] (`sysctl`) |
| Memory | 16 GB unified (17,179,869,184 bytes) | [M] |
| OS | macOS 26.7.1 | [M] |
| Memory bandwidth | 153 GB/s (M4: 120 GB/s) | [V] Apple newsroom and Apple ML research |
| GPU | 10-core GPU with a "Neural Accelerator" in each core. MLX needs macOS 26.2 or later to use them. | [V] Apple ML research |
| Default Python | 3.14.6 (python.org framework build) | [M] |
| PyTorch / MPS | torch 2.12.1, `torch.backends.mps.is_available() == True`, default 4 intra-op threads | [M] |
| transformers / sentence-transformers | 5.12.1 / installed | [M] |
| LightGBM | Installed, but **import fails**: `Library not loaded: @rpath/libomp.dylib` | [M] |

**Usable memory budget [E]:** Of the 16 GB, plan on about 9 to 11 GB for ML work once macOS, an IDE, a browser, Docker or Postgres and the app server are running. The Metal/MPS GPU working-set limit on 16 GB Macs is commonly reported as about two-thirds to three-quarters of RAM by default (UNVERIFIED in this session). This matters for LLMs, not for TSFMs.

**Apple's own M5 LLM numbers (MLX, MacBook Pro M5 24 GB) [V]:**
- Compared with M4: time-to-first-token is 3.3× to 4.1× faster, and generation is 1.19× to 1.27× faster (generation is bandwidth-bound).
- Peak memory: Qwen3-1.7B BF16 4.40 GB; Qwen3-8B 4-bit 5.61 GB; Qwen3-14B 4-bit 9.16 GB; gpt-oss-20b MXFP4 12.08 GB; Qwen3-30B-A3B 4-bit 17.31 GB (does not fit in 16 GB).

---

## 2. Zero-shot time-series foundation models

### 2.1 Model facts (size, license, context)

| Model | Params | Weights on disk | Max context | Weights license | OK for a commercial SaaS? | Label |
|---|---|---|---|---|---|---|
| Chronos-Bolt tiny / mini / small / base | 9M / 21M / 48M / 205M | base ≈ 0.38 GB (bf16) | 2,048 (UNVERIFIED this session) | Apache-2.0 | Yes | Params [V] (chronos README); license [S] (model card via search, AlphaSignal), repo Apache-2.0 [V] |
| Chronos-2 | 120M (plus `chronos-2-small` at 28M) | 0.45 GB (small 0.10 GB) | 8,192 (post-training) | Apache-2.0 | Yes | [V] tech report; license [S] (HF card via search) |
| **Chronos-3** (released 4 Dec 2026) | tiny 25M, mini 46M, small 156M, base 473M, large 1.5B | 49.5 MB / 92.9 MB / 311 MB / 947 MB / 3.02 GB | 32K | Apache-2.0 | Yes | [V] README and Amazon Science blog |
| TimesFM 2.5 | 200M, plus an optional 30M quantile head (I measured 231.3M with the head loaded [M]) | 925 MB safetensors (0.86 GB) | 16k | Apache-2.0 | Yes | [V] README |
| TimesFM 3.0 (Aug 2026) | 330M | n/a | Contexts over 15,360 are truncated | **Non-commercial, non-production** (commercial use only through Google Cloud) | **No** (self-hosted) | [V] README |
| Moirai 2.0 (R-small; only small is clearly released) | 11.4M (base 87.1M, large 305M per paper) | ~0.05 GB [E] | not stated | **CC-BY-NC-4.0** (repo says "research purposes only") | **No** | Params [V] paper; license [S] (mirror of official card; live HF page unreachable) |
| TiRex (1.x) | 35M | 0.13 GB | not stated | NXAI Community License: commercial use allowed with "Built with technology from NXAI" attribution; a commercial license is needed if consolidated revenue exceeds €100M | Yes, with conditions | [V] LICENSE on GitHub |
| TiRex-2 (Jul 2026, NeurIPS 2026 oral) | 38.4M univariate path plus 44.1M multivariate (82.5M total) | 0.32 GB | not stated | Apache-2.0 | Yes | [V] GitHub, PyPI, edge paper |

Weight sizes come from the edge-deployment paper (arXiv 2611.30404, Table 1) unless noted [V].

### 2.2 Latency and throughput evidence

**A. CPU-only consumer laptop (closest analogue to the M5): AMD Ryzen 7 8845HS, 16 GB RAM, no GPU** (arXiv 2602.10848, Table 4, mean inference time per forecast across contexts of 24 to 2,048 hours) [V]

| Model | Time per forecast (CPU) |
|---|---|
| TinyTimeMixer r2 (<1M params) | 0.003 s |
| Moirai-2 small (11M) | 0.025 s |
| Chronos-2 (120M) | 0.090 s |
| Chronos-Bolt small (48M) | 0.100 s (about 31 ms at a 512-hour context) |
| Prophet (fit + predict) | 0.708 s |
| SARIMA (fit + predict) | 6.2 s (over 10 s at a 2,048 context) |

The authors left TimesFM out because it "needs GPU for reasonable runtime" on their setup. My M5 measurement below disagrees with that for 2.5.

**B. Edge CPUs, batch 1, single refresh** (arXiv 2611.30404, Table 3, Raspberry Pi 5 with 4× Cortex-A76) [V]: TiRex 100 ms; TiRex-2 120 ms; Chronos-2-small 72 ms; Chronos-2 262 ms; Chronos-Bolt-base 428 ms; TimesFM-2.5 1,002 ms.
On an Intel i5-1145G7E (4 cores) with a 2,048-step window: Chronos-2 478 ms; Chronos-2-small 96 ms; TiRex-2 268 ms; TimesFM-2.5 886 ms [V].
Recurrent models (TiRex, TiRex-2) keep latency and memory constant when streaming. Attention models' KV caches grow [V].

**C. fev-bench** (arXiv 2509.26468v2). Pretrained models ran on one A10G GPU; statistical models ran on an m6i.4xlarge with 16 vCPUs. The figure is median end-to-end runtime per 100 series, across all evaluation windows [V].

| Model | s / 100 series | Hardware |
|---|---|---|
| Chronos-Bolt | 0.2 | A10G |
| TiRex | 0.2 | A10G |
| Moirai-2.0 | 0.3 | A10G |
| Chronos-2 | 0.8 | A10G |
| TimesFM-2.5 | 1.9 | A10G |
| Toto-1.0 | 22.1 | A10G |
| TabPFN-TS | 88.9 | A10G |
| AutoETS | 3.5 | 16 vCPU |
| AutoTheta | 3.3 | 16 vCPU |
| AutoARIMA | 19.5 | 16 vCPU |

The Chronos-2 report gives fev-bench median runtimes with the hardware unstated: Chronos-Bolt 1.0 s, TiRex 1.4 s, Moirai-2.0 2.5 s, Chronos-2 3.6 s, TimesFM-2.5 16.9 s, TabPFN-TS 305.5 s. Chronos-2 throughput is about 300 series/s on one A10G (batch 1,024, context 2,048, horizon 64) [V].

**D. Measured on this M5 [M]** (TimesFM 2.5 through `transformers` 5.12.1 `TimesFm2_5ModelForPrediction`; context 512; horizon 128; fp32; machine heavily loaded)

| Device | Batch 1 | Batch 64 (per series) |
|---|---|---|
| CPU (4 threads) | 338 ms | 37 ms (2.39 s total) |
| MPS | 55 ms | 24 ms (1.54 s total) |

TimesFM 2.5 is the slowest model in sections B and C, yet it still handles about 5,000 series in about 2 to 3 minutes on this machine under load [M→E].

**E. Other Apple-silicon data point:** the TimesFM README's MLX backend, running TimesFM **3.0** on an M4 **Max** (context 512, horizon 64, fp32), reached 11.1 ms p50 at batch 1, 406 series/s at batch 8 and 666 series/s at batch 32 [V]. The base M5 has far fewer GPU cores and less bandwidth than an M4 Max, so expect several times lower throughput [E]. The weights are also non-commercial.

### 2.3 Estimated M5 numbers for planning [E]

These extrapolate from sections A to D: the M5 is a laptop-class chip comparable to or faster than the Ryzen 7 8845HS, and far faster than the Pi 5 or the i5-1145G7E. They are **estimates**.

| Model | Batch-1 latency, CPU | Batched per-series cost, CPU or MPS | 5,000 series, one forecast each | Peak RAM |
|---|---|---|---|---|
| Chronos-Bolt tiny / mini | ~5 to 20 ms | a few ms | under 1 min | <0.5 GB |
| Chronos-Bolt small | ~30 to 100 ms | ~5 to 20 ms | ~0.5 to 2 min | <1 GB |
| Chronos-Bolt base | ~100 to 250 ms | ~15 to 40 ms | ~1.5 to 4 min | ~1 to 2 GB |
| Chronos-2 (120M) | ~60 to 120 ms | ~10 to 30 ms | ~1 to 3 min | ~1 to 2 GB |
| Chronos-2-small / Chronos-3-tiny/mini | ~20 to 60 ms | ~5 to 15 ms | <1.5 min | <1 GB |
| TimesFM 2.5 | 55 to 340 ms [M, under load] | 24 to 37 ms [M] | ~2 to 3 min [M→E] | ~1.5 to 3 GB |
| Moirai-2 small | ~25 ms | a few ms | <1 min | <0.5 GB |
| TiRex / TiRex-2 | ~20 to 60 ms | a few ms | ~1 min | <1 GB |

**Conclusion:** any of these can serve an interactive "forecast this series" endpoint (under 0.5 s) and nightly batch jobs over thousands of series on the laptop. Running more than one TSFM in an ensemble is also affordable. Fine-tuning is a different matter: full fine-tuning of the 100 to 200M models on MPS is plausible for small datasets but slow (UNVERIFIED; not benchmarked).

### 2.4 Practical notes and gotchas
- **MPS support:** TimesFM 2.5 runs on MPS through `transformers` [M]. The chronos-forecasting README shows only `device_map="cuda"` and never mentions MPS [V]. Chronos on MPS should work through PyTorch but is **UNVERIFIED**. CPU alone is fast enough, so MPS is optional for TSFMs.
- **TiRex:** its custom sLSTM CUDA kernels are optional (they need CUDA compute capability 8.0 or higher). The README says it is "only tested on Linux and MacOS" [V].
- **Moirai 2 dependency trap:** `uni2ts` 2.0.0 pins `torch<2.5`, `numpy~=1.26`, `scipy~=1.11` and `gluonts~=0.14.3` [V, PyPI]. That conflicts with `chronos-forecasting` 3.0 (`torch>=2.7`, `numpy>=2`, `transformers>=5`) and effectively requires Python ≤3.12 in a separate environment [E]. Combined with its non-commercial weights, **Moirai 2 is a poor choice** for this project.
- **Chronos-3 text steering** (new, 4 Dec 2026): it is optional, and the model is accurate without it. The only documented translator is `BedrockTranslator`, which calls Claude on Amazon Bedrock and needs AWS credentials. Amazon puts the cost at about $27 per 1,000 forecasts with an Opus-class translator [V]. It is **not offline or local**. Whether a local-LLM translator can be plugged in is UNVERIFIED. The model was released three days before this report, so independent evaluations do not exist yet.
- **TimesFM versioning trap:** the `timesfm` package (3.0.2) serves both 2.5 (Apache-2.0) and 3.0 (non-commercial) weights [V]. Pin the 2.5 checkpoint explicitly.

---

## 3. Statistical and GBDT forecasting at thousands of series

### 3.1 statsforecast (AutoETS, AutoARIMA, AutoTheta, MSTL)
- **Speed claims (Nixtla README; hardware unstated):** AutoARIMA about 20× faster than pmdarima and about 1.5× faster than R; ETS about 4× faster than statsmodels; about 500× faster than Prophet. "10 benchmark models on 1,000,000 series in under 5 minutes" (that figure is for a cluster) [V].
- **Independent anchor (fev-bench, 16 vCPU):** AutoETS 3.5 s, AutoTheta 3.3 s and AutoARIMA 19.5 s per 100 series, across all evaluation windows [V].
- **Nixtla M3 experiment:** an ensemble of AutoARIMA, ETS, CES and DynamicOptimizedTheta on all 3,003 M3 series took about 5.6 minutes on an AWS c5d.24xlarge (96 vCPU). By Nixtla's estimate, a deep-learning ensemble needed more than 14 days and about $11k for a SMAPE gain of only 0.36 points [V].
- **M4 AutoARIMA experiment (times without units in the source):** on Daily (4,227 series), statsforecast took 1.41, pmdarima 27.61, R 1.81 and Prophet 514.33 [V]. Use these as ratios only.

**M5 estimates for one fit-and-forecast pass, all cores, `n_jobs=-1` [E]** (extrapolated from the fev-bench 16-vCPU figures. A single window is cheaper than fev-bench's multi-window protocol, and the M5's 10 cores are roughly comparable to 16 Ice Lake vCPUs):

| Series (length ~100 to 500) | AutoETS | AutoTheta | MSTL (ETS trend) | AutoARIMA | Seasonal naive |
|---|---|---|---|---|---|
| 1,000 | ~10 to 40 s | ~10 to 40 s | ~20 to 60 s | ~1 to 4 min | <1 s |
| 5,000 | ~1 to 3 min | ~1 to 3 min | ~2 to 5 min | ~5 to 20 min | ~1 s |
| 10,000 | ~2 to 6 min | ~2 to 6 min | ~4 to 10 min | ~10 to 40 min | ~2 s |

Long hourly series with multiple seasonalities (MSTL with 24/168 periods) and AutoARIMA on long seasonal series are the slow cases. Budget for AutoARIMA or exclude it from interactive paths. MSTL timings are an **estimate with no direct benchmark found**. The first call also pays a numba JIT compile cost of several seconds [E].

### 3.2 LightGBM and mlforecast
- **No GPU on macOS:** the LightGBM docs state "The GPU version is not supported on macOS," and neither are CUDA or ROCm [V]. Training is CPU-only (OpenMP), which is fine at this scale.
- **Install gotcha [M][V]:** the pip wheel links `libomp.dylib`. On this machine `import lightgbm` fails until you run `brew install libomp` (or use conda-forge). The install guide lists `brew install cmake libomp` for Apple Clang builds [V].
- **Proxy measurement [M]:** I used scikit-learn `HistGradientBoostingRegressor`, a LightGBM-style histogram GBDT, on 1M rows × 30 features with 200 trees and 63 leaves. It took **146.6 s** under heavy machine load, and predicting 100k rows took 0.81 s. LightGBM is usually at least as fast as this, and an unloaded machine would be faster [E]. **Estimate:** a global LightGBM model over 5,000 daily series × 1 to 2 years (about 2 to 4M rows, 30 to 60 lag and calendar features) trains in about 1 to 5 minutes. Feature engineering memory, not training, is the main RAM risk. The Nixtlaverse paper (Sep 2026) reports that "feature construction dominates ML memory" in its M5-data profiling (100 to 30,490 series) [V].
- **mlforecast** (Apache-2.0) builds lag and rolling features fast (its README claims "fastest implementations of feature engineering for time series forecasting in Python"), supports pandas, polars, Spark, Dask and Ray, and has built-in conformal prediction intervals [V].

---

## 4. TabPFN

| Version | Max rows | Max features | Max classes | Weights license | Local? | Label |
|---|---|---|---|---|---|---|
| **TabPFN v2** | 10,000 | 500 | 10 | **Prior Labs License: Apache-2.0 plus an attribution requirement** (commercial use permitted with attribution) | Yes | [V] docs.priorlabs.ai; [S] HF card |
| TabPFN-2.5 (Nov 2025) | 50k (changelog); 100k (docs table) | 2,000 | 10 | TABPFN-2.5 license: **non-commercial** | Yes | [V] |
| TabPFN-2.6 (Mar 2026) | 100k | 2,000 | 10 | **Non-commercial** | Yes | [V] |
| TabPFN-3 (May 2026) | 1M | 2,000 | 160 | **Non-commercial** | Yes | [V] |
| TabPFN-3.5 (Sep 2026) | 1M | 20,000 (6,000 recommended) | 160 | TABPFN-3-5 License v1.0. **Conflicting descriptions:** the tech report calls it permissive for research and evaluation in commercial settings; PyPI and AWS listings describe the weights as non-commercial. Treat it as **not for production** unless you buy a commercial license. | Yes | [S] |
| TabPFN-4 | 10M (API limit) | 23,000 | 160 | n/a (API only) | No | [V] docs |

- **Code license:** `tabpfn` package code was relicensed to plain Apache-2.0 in 9.0.0 (2026-09-15). The weight licenses did not change [V]. Version 7.1+ requires accepting the model license and authenticating with Prior Labs before weights download; v10 says "your datasets stay local" [V].
- **CPU and MPS limits [V]:** on CPU, the default sample limit is 1,000 rows (5,000 for v3). Beyond that, the package warns "may be slow" and requires `ignore_pretraining_limits=True` or `TABPFN_ALLOW_CPU_LARGE_DATASET=1`. MPS needs torch ≥2.6. On Apple arm64, `tabpfn` 10.3.0 also depends on `mlx` [V, PyPI].
- **Feasibility on M5 [E]:** TabPFN v2 on CPU or MPS is fine for small tabular problems (≤ a few thousand rows): seconds per fit-and-predict. Near its 10k-row limit, expect tens of seconds to minutes per call on CPU (UNVERIFIED, not benchmarked). **TabPFN-TS** is the slowest model in fev-bench (88.9 s per 100 series even on an A10G) [V], so it is **not feasible** for thousands of series on a laptop.

---

## 5. Small cross-encoders for reranking (MiniLM)

**Reference quality and speed (sentence-transformers docs; throughput hardware not stated)** [V]

| Model | NDCG@10 (TREC DL19) | MRR@10 (MS MARCO dev) | Docs/s |
|---|---|---|---|
| ms-marco-MiniLM-L2-v2 | 71.01 | 34.85 | 4,100 |
| ms-marco-MiniLM-L4-v2 | 73.04 | 37.70 | 2,500 |
| **ms-marco-MiniLM-L6-v2** | **74.30** | **39.01** | **1,800** |
| ms-marco-MiniLM-L12-v2 | 74.31 | 39.02 | 960 |

L6 matches L12's quality at about twice the speed, which makes it the default choice.

**Measured on this M5 [M]** (`cross-encoder/ms-marco-MiniLM-L6-v2`, sentence-transformers, batch 32 to 64, heavy machine load)

| Device | ~67-token pairs | ~198-token pairs |
|---|---|---|
| CPU, 4 threads | 72 pairs/s | 27 pairs/s |
| CPU, 10 threads | 90 pairs/s | 50 pairs/s |
| MPS | 144 pairs/s | 106 to 156 pairs/s |

- **Implication [E]:** reranking the top 20 to 50 retrieved chunks per query takes about 0.15 to 0.5 s on MPS even under load. That is fine for an interactive RAG or search feature. An unloaded machine should do 2 to 4× better [E].
- **License:** the MS MARCO MiniLM cross-encoders are Apache-2.0 per their HF cards (UNVERIFIED this session, HF unreachable). Newer small alternatives in the local HF cache, `cross-encoder/ettin-reranker-17m-v1` and `-32m-v1`, are Apache-2.0 per their cached model cards [M]. `Qwen/Qwen3-Reranker-0.6B` is Apache-2.0 [M, cached card] but about 25× larger than MiniLM-L6.

---

## 6. Small local LLMs (llama.cpp, Ollama, MLX)

**Base M5 llama.cpp numbers (official Apple Silicon benchmark thread, LLaMA 7B)** [V]

| Chip (BW) | Q8_0 prompt processing | Q8_0 generation | Q4_0 prompt processing | Q4_0 generation |
|---|---|---|---|---|
| M4 base, 10-core GPU (120 GB/s) | 223.6 t/s | 13.5 t/s | 221.3 t/s | 24.1 t/s |
| **M5 base, 10-core GPU (154 GB/s)** | **715.4 t/s** | **18.4 t/s** | **722.8 t/s** | **31.9 t/s** |

The M4 and M5 rows were measured on different llama.cpp builds [V].

**Candidate models (Ollama default Q4_K_M tags; license read from the Ollama license layer)** [V]

| Model | Params | Download | Context | License | Fits a 16 GB laptop? | Expected generation speed on M5 [E] |
|---|---|---|---|---|---|---|
| Qwen3 8B (`qwen3:8b`) | 8.19B | 5.2 GB | 40K | Apache-2.0 | Yes | ~25 to 30 tok/s |
| Qwen3.5 9B (`qwen3.5:9b`, vision) | 8.95B + 0.46B projector | 6.6 GB | 256K | Apache-2.0 | Yes, but tight with long context | ~22 to 28 tok/s |
| Qwen3.5 4B (`qwen3.5:4b`) | ~4B | 3.3 to 4.0 GB | 256K | Apache-2.0 [E: same family license] | Yes | ~45 to 60 tok/s |
| Gemma 4 E4B (`gemma4:e4b`) | 7.52B stored (4.5B effective) | 6.6 GB | 128K | **Apache-2.0** | Yes | ~30 to 45 tok/s |
| Phi-4-mini (`phi4-mini:3.8b`) | 3.8B | 2.5 GB | 128K | MIT | Yes | ~50 to 65 tok/s |
| Llama 3.2 3B (`llama3.2:3b`) | 3.21B | 2.0 GB | n/a | Llama 3.2 Community License (custom; terms UNVERIFIED this session) | Yes | ~55 to 70 tok/s |
| gpt-oss-20b (`gpt-oss:20b`) | 20.9B MoE | 14 GB | n/a | Apache-2.0 | **No** in practice (MLX peak 12.08 GB) | n/a |
| Qwen3-30B-A3B 4-bit | 30B MoE | ~17 GB peak (MLX) | n/a | Apache-2.0 [E] | **No** | n/a |

- **Throughput logic [E]:** generation is memory-bandwidth-bound. 31.9 t/s for a 3.8 GB 7B Q4_0 scales roughly inversely with model bytes. Apple estimates M5 generation at about 1.2× to 1.27× the M4 [V].
- **Prompt processing (time to first token) [E]:** about 700 t/s (pp512, 7B Q4) works out to about 6 to 10 s for a 4k-token RAG prompt on a 7 to 9B model. Use 3 to 4B models, or keep prompts short, for snappy UX. MLX uses the M5 Neural Accelerators (macOS ≥26.2) and Apple reports 3.3× to 4.1× faster time to first token than the M4 [V].
- **Suitable uses:** structured extraction, explaining forecasts in natural language, query rewriting, and LLM-as-judge on small batches. Unsuitable: long-context agentic loops at production concurrency. A SaaS demo should use a local model for privacy and cost, with an optional hosted-API fallback [E].
- **Runtime licenses:** llama.cpp is MIT, Ollama is MIT, mlx-lm is MIT, and llama-cpp-python is MIT [V, GitHub and PyPI].

---

## 7. Python package ecosystem: maturity and licenses

Data pulled live from the PyPI JSON API and GitHub REST API on 2026-12-07 [V].

| Package | Latest | Released | First release | License | GitHub stars | Python | Notes |
|---|---|---|---|---|---|---|---|
| statsforecast | 2.1.1 | 2026-07-16 | 2021-11 | Apache-2.0 | 5,011 | ≥3.10 | numba-based; pins `pandas<3.0.0` |
| mlforecast | 1.1.0 | 2026-07-10 | 2021-04 | Apache-2.0 | 1,313 | ≥3.10 | LightGBM/sklearn global models, conformal intervals |
| neuralforecast | 3.4.0 | 2026-11-24 | 2022-02 | Apache-2.0 | 4,335 | ≥3.11 | Heavy dependencies (`torch>=2.9.1`, `ray[train,tune]>=2.58`, lightning) |
| hierarchicalforecast | 1.5.3 | 2026-09-24 | 2022-06 | Apache-2.0 | n/a | 3.10 to <4 | Reconciliation |
| sktime | 1.3.0 | 2026-11-08 | 2019-03 | BSD-3-Clause | 10,117 | 3.11 to <3.16 | Broad unified API; reached 1.x |
| darts | 0.48.1 | 2026-10-16 | 2020-06 | Apache-2.0 | 9,611 | ≥3.11 | Still 0.x; `u8darts` (light variant) last released 0.41.0, 2026-02 |
| gluonts | 0.17.0 | 2026-07-31 | 2019-06 | Apache-2.0 | 5,269 | 3.10 to <3.15 | Still 0.x; slower cadence (last push 2026-10-13) |
| MAPIE | 1.6.0 | 2026-10-19 | 2021-04 | BSD-3-Clause | 1,718 | ≥3.10 | v1 API (breaking change from 0.x); scikit-learn-contrib |
| crepes | 0.9.1 | 2026-06-12 | 2021-11 | BSD-3-Clause | 587 | ≥3.10 | Tiny dependency set (numpy, pandas, scipy); conformal predictive systems |
| lightgbm | 4.7.0 | 2026-07-18 | 2017-06 | MIT | 19,053 (repo moved to `lightgbm-org/LightGBM`) | ≥3.10 | macOS needs `libomp`; no macOS GPU |
| chronos-forecasting | 3.0.0 | 2026-12-04 | 2024-11 | Apache-2.0 | 6,436 | ≥3.10 | `torch>=2.7`, `transformers>=5`, `numpy>=2` |
| timesfm | 3.0.2 | 2026-09-09 | 2024-05 | Apache-2.0 (code) | 36,050 | ≥3.10 | Weights: 2.5 Apache, 3.0 non-commercial; `[mlx]` extra for Apple |
| tirex-ts | 1.4.2 | 2026-06-09 | 2025-10 | NXAI Community License | 314 | ≥3.10 | |
| tirex-2 | 0.5.0 | 2026-11-09 | 2026-07 | Apache-2.0 | 174 | ≥3.11 | Young (0.x, launched Jul 2026) |
| uni2ts (Moirai) | 2.0.0 | 2025-11-04 | 2024-08 | Apache-2.0 (code) | 1,638 | ≥3.10 | **Pins torch<2.5, numpy~=1.26**; no release in over a year |
| tabpfn | 10.3.0 | 2026-11-26 | 2022-10 | Apache-2.0 (code) | 8,597 | ≥3.10 | Weights licensed separately (see section 4) |
| autogluon.timeseries | 1.6.3 | 2026-09-18 | 2022-06 | Apache-2.0 | 10,857 (monorepo) | **3.10 to <3.14** | Will not install on this machine's default Python 3.14 |
| sentence-transformers | 6.3.0 | 2026-11-11 | 2019-07 | Apache-2.0 | 19,347 | ≥3.10 | |
| skforecast | 0.27.0 | 2026-11-11 | 2021-08 | BSD-3-Clause | n/a | ≥3.10 | Alternative ML-forecasting wrapper |
| llama-cpp-python | 0.3.38 | 2026-11-23 | 2023-03 | MIT | n/a | ≥3.8 | |

**Maturity read [E]:**
- **Production-grade and permissive:** statsforecast, mlforecast, lightgbm, sktime, MAPIE (post-1.0), sentence-transformers, chronos-forecasting.
- **Solid but 0.x:** darts, gluonts.
- **Young:** tirex-2.
- **Stale or pinned:** uni2ts.
- Every package listed is under a permissive license (Apache-2.0, BSD-3 or MIT). Model-weight licenses are the only licensing risk.

**Environment recommendation [E]:** this machine's default Python is 3.14.6. Use `uv` with **Python 3.12 or 3.13** for the main environment: autogluon.timeseries excludes 3.14, and some scientific wheels lag. torch 2.15, numba 0.68.1 and coreforecast 0.0.20 already ship cp314 wheels [V]. If Moirai is needed at all, put it in a separate environment.

---

## 8. License matrix for a commercial SaaS portfolio project

| Status | Components |
|---|---|
| **Green (permissive, use freely)** | Chronos-Bolt, Chronos-2, Chronos-3 (Apache-2.0); TimesFM **2.5** (Apache-2.0); TiRex-2 (Apache-2.0); statsforecast, mlforecast, neuralforecast, darts, gluonts, chronos-forecasting, sentence-transformers (Apache-2.0); sktime, MAPIE, crepes, skforecast (BSD-3); LightGBM, llama.cpp, Ollama, mlx-lm (MIT); Qwen3 and Qwen3.5, Gemma 4, gpt-oss (Apache-2.0); Phi-4-mini (MIT) |
| **Yellow (conditions)** | TiRex 1.x (NXAI Community License: attribution required, commercial license above €100M revenue); TabPFN v2 (Apache-2.0 plus attribution); Llama 3.2 (Llama Community License); MS MARCO MiniLM cross-encoders (Apache-2.0 per HF card, UNVERIFIED this session) |
| **Red (non-commercial for self-hosted production)** | TimesFM **3.0** weights; Moirai 1.x and 2.0 (CC-BY-NC-4.0 [S]); TabPFN-2.5, 2.6 and 3 (non-commercial); TabPFN-3.5 (treat as non-production unless licensed) |

For a **portfolio** (non-revenue) demo, red-zone models are usable for benchmarking comparisons. Keep them out of the "product" inference path and document why. That is a good signal of engineering judgment [E].

---

## 9. Feasibility verdict for an ambitious-but-feasible project [E]

**Feasible locally on the M5 (16 GB):**
- A forecasting SaaS backend serving **1k to 10k series**:
  - a statsforecast baseline tier (SeasonalNaive, AutoETS, AutoTheta, MSTL);
  - a LightGBM global model through mlforecast;
  - a zero-shot TSFM tier (Chronos-2 or Chronos-Bolt, TimesFM 2.5, TiRex-2), with ensembling;
  - conformal intervals through MAPIE or crepes, or the built-in intervals in statsforecast and mlforecast.

  A full nightly backtest over several windows fits in **under an hour**. Single-series interactive forecasts take **under 1 s**.
- A RAG or "explain this forecast" layer: MiniLM-L6 reranking (sub-second) plus a 3 to 9B Apache or MIT LLM through Ollama or MLX at 25 to 60 tok/s.
- TabPFN v2 for small tabular side-tasks, such as churn or classification on 10k rows or fewer.

**Not feasible, or a poor use of the laptop:**
- TSFM pretraining.
- Fine-tuning models of 200M+ parameters on large corpora.
- TabPFN-TS at scale.
- Larger LLMs: 14B or more dense, 20B or more MoE.
- AutoARIMA on tens of thousands of long seasonal series inside an interactive request.
- Anything CUDA-only, such as TiRex's custom kernels or vLLM.

**Design implications:**
- Make the compute story explicit: a "laptop-scale" mode plus a documented path to a cloud CPU or GPU worker.
- Pin model versions with their license.
- Keep a separate environment for any conflicting research model.

---

## 10. Unverified items and caveats

- Every [M] number was taken while the machine had a load average of 34 to 69, so it is pessimistic. Re-run on an idle machine before quoting it publicly.
- Chronos-Bolt maximum context (2,048) and horizon: UNVERIFIED this session.
- Chronos and TiRex on MPS: UNVERIFIED (CPU is sufficient anyway).
- The live Hugging Face license fields for Moirai-2.0-R-small, Chronos-Bolt, Chronos-2 and the MiniLM cross-encoders could not be fetched (HF unreachable). The licenses come from mirrors, search snippets and the repo licenses.
- Llama 3.2 Community License terms (MAU threshold, attribution): name verified, terms UNVERIFIED this session.
- Default Metal GPU memory limit on 16 GB Macs: UNVERIFIED.
- FETS benchmark (arXiv 2604.22328): desktop-CPU medians of about 1.1 s (TiRex-2) and 1.4 s (Chronos-2) for covariate-informed forecasts were seen only in a search snippet. The PDF did not render, so they are UNVERIFIED.
- The units in Nixtla's M4 AutoARIMA and ETS experiment tables are not stated in the source.
- TabPFN-3.5 weight license: sources conflict. Read the license text before any use beyond evaluation.
- Chronos-3 was released 2026-12-04. All of its benchmark claims are Amazon's own, with no independent replication yet.

---

## Sources

**Time-series foundation models**
- Chronos-forecasting README (model table, Chronos-3, Bolt claims): https://raw.githubusercontent.com/amazon-science/chronos-forecasting/main/README.md
- Chronos-forecasting repo (Apache-2.0, stars): https://github.com/amazon-science/chronos-forecasting
- Amazon Science, "Introducing Chronos-3": https://www.amazon.science/blog/introducing-chronos-3-steering-forecasts-with-natural-language
- Chronos-2 technical report (arXiv 2510.15821): https://arxiv.org/html/2510.15821v1
- Chronos-2 HF card (license apache-2.0, seen through search): https://huggingface.co/autogluon/chronos-2/blob/main/README.md
- Chronos-Bolt model table (HF mirror): https://huggingface.co/CollectionStudio/chronos-bolt-tiny/blob/main/README.md
- Chronos-Bolt official card: https://huggingface.co/amazon/chronos-bolt-tiny
- AlphaSignal on Chronos-Bolt (250× and 20× claims, Apache-2.0): https://alphasignal.ai/news/amazon-s-chronos-bolt-mini-runs-250x-faster-with-zero-training-required
- TimesFM README (2.5 and 3.0 licenses, MLX benchmark): https://raw.githubusercontent.com/google-research/timesfm/master/README.md
- TimesFM 2.5 weights: https://huggingface.co/google/timesfm-2.5-200m-pytorch/tree/main
- Moirai 2.0 paper (arXiv 2511.11698): https://arxiv.org/html/2511.11698v3
- uni2ts repo: https://github.com/SalesforceAIResearch/uni2ts
- Moirai 2.0-R-small official card (unreachable this session): https://huggingface.co/Salesforce/moirai-2.0-R-small
- Moirai 2.0-R-small card mirror (cc-by-nc-4.0): https://huggingface-bo5.pages.dev/Salesforce/moirai-2.0-R-small/raw/main/README.md
- Salesforce Moirai 2.0 blog: https://www.salesforce.com/blog/moirai-2-0/
- TiRex PyPI: https://pypi.org/p/tirex-ts
- TiRex LICENSE (NXAI Community License): https://github.com/NX-AI/tirex/blob/main/LICENSE
- TiRex-2 repo: https://github.com/NX-AI/tirex-2
- TiRex-2 PyPI: https://pypi.org/project/tirex-2/

**Benchmarks and latency**
- TSFMs on consumer hardware, Ryzen 7 8845HS, 16 GB, CPU-only (arXiv 2602.10848): https://arxiv.org/html/2602.10848v1
- TSFMs on the edge (arXiv 2611.30404): https://arxiv.org/html/2611.30404
- fev-bench (arXiv 2509.26468): https://arxiv.org/html/2509.26468v2
- FETS benchmark (arXiv 2604.22328, snippet only): https://arxiv.org/pdf/2604.22328

**Statistical and GBDT forecasting**
- statsforecast repo and README: https://github.com/Nixtla/statsforecast
- statsforecast M3 experiment: https://github.com/Nixtla/statsforecast/tree/main/experiments/m3
- statsforecast ETS experiment: https://github.com/Nixtla/statsforecast/tree/main/experiments/ets
- statsforecast ARIMA experiment: https://github.com/Nixtla/statsforecast/tree/main/experiments/arima
- mlforecast repo: https://github.com/Nixtla/mlforecast
- Nixtlaverse paper (arXiv 2609.39741): https://arxiv.org/abs/2609.39741
- LightGBM installation guide: https://lightgbm.readthedocs.io/en/latest/Installation-Guide.html

**TabPFN**
- Prior Labs models page: https://docs.priorlabs.ai/models
- TabPFN changelog: https://github.com/PriorLabs/TabPFN/blob/main/CHANGELOG.md
- TabPFN-2.5 paper: https://arxiv.org/pdf/2511.08667
- TabPFN-3.5 technical report (seen through search): https://arxiv.org/pdf/2609.17895
- TabPFN on Wikipedia (secondary): https://en.wikipedia.org/wiki/TabPFN
- TabPFN v2 classifier card (unreachable this session): https://huggingface.co/Prior-Labs/TabPFN-v2-clf

**Rerankers**
- sentence-transformers pretrained cross-encoders: https://sbert.net/docs/cross_encoder/pretrained_models.html

**Apple M5 and local LLMs**
- Apple newsroom, M5 launch: https://www.apple.com/newsroom/2025/10/apple-unleashes-m5-the-next-big-leap-in-ai-performance-for-apple-silicon/
- Apple ML research, LLMs with MLX on M5: https://machinelearning.apple.com/research/exploring-llms-mlx-m5
- llama.cpp Apple Silicon benchmark thread: https://github.com/ggml-org/llama.cpp/discussions/4167
- Ollama `qwen3`: https://ollama.com/library/qwen3
- Ollama `qwen3:8b`: https://ollama.com/library/qwen3:8b
- Ollama `qwen3.5`: https://ollama.com/library/qwen3.5
- Ollama `qwen3.5:9b`: https://ollama.com/library/qwen3.5:9b
- Ollama `gemma4`: https://ollama.com/library/gemma4
- Ollama `gemma4:e4b`: https://ollama.com/library/gemma4:e4b
- Ollama `phi4-mini`: https://ollama.com/library/phi4-mini
- Ollama `phi4-mini:3.8b`: https://ollama.com/library/phi4-mini:3.8b
- Ollama `llama3.2:3b`: https://ollama.com/library/llama3.2:3b
- Ollama `gpt-oss:20b`: https://ollama.com/library/gpt-oss:20b

**Package metadata (queried 2026-12-07)**
- PyPI JSON API, pattern `https://pypi.org/pypi/<package>/json`. Example: https://pypi.org/pypi/statsforecast/json
- GitHub REST API, pattern `https://api.github.com/repos/<owner>/<repo>`. Example: https://api.github.com/repos/Nixtla/statsforecast
- LightGBM repo: https://github.com/lightgbm-org/LightGBM
