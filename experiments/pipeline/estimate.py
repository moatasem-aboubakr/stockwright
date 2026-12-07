"""``estimate``: Kaggle runtime per kernel, scaled from the measured timings of a (smoke) run.

Every number is ``measured seconds x work ratio x CPU factor`` with the basis written next to it:

- local models (naive ... ets): fit + predict seconds scale with SKU-origins. Per-call overheads are scaled
  too, so for statsforecast the estimate is an upper bound;
- LightGBM fit: training rows x boosting rounds (rows recomputed from each panel: every SKU week whose target
  week is at or before the refit cutoff, summed over horizons and refits), divided by a thread speed-up; the
  full panel is bounded above by assuming every SKU has history from the panel start;
- foundation models: no GPU here, so they use an assumed T4 throughput (``CHRONOS_SERIES_PER_SECOND``) taken
  from published A10G numbers divided by three (docs/research/05_compute_feasibility.md); flagged as assumed;
- analysis stages: the smoke stage's wall time times the ratio of its dominant work term.

``KAGGLE_CPU_FACTOR`` (how much slower a Kaggle CPU core is than the measuring machine) and
``THREAD_SPEEDUP`` are assumptions, printed with the result. The output is a planning number, not a
measurement.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Final

import pandas as pd

from experiments.pipeline.config import FULL_CONFIG, ExperimentConfig, load_config
from experiments.pipeline.forecasts import forecast_timings
from experiments.pipeline.runctx import RunContext

FULL_SKUS: Final[int] = 2739
"""SKUs passing the filter on the real data (stage-1 real-data run of the library; pre-registered: 2,775)."""
PANEL_START: Final[pd.Timestamp] = pd.Timestamp("2009-12-07")
KAGGLE_CPU_FACTOR: Final[float] = 2.0
THREAD_SPEEDUP: Final[float] = 2.5
CHRONOS_SERIES_PER_SECOND: Final[dict[str, float]] = {"chronos2": 100.0, "chronos_bolt_small": 300.0}
SETUP_SECONDS: Final[dict[str, float]] = {"cpu": 600.0, "gpu": 1200.0}
"""Python bootstrap, dependency install, data download and the prepare stage (assumed, per kernel)."""


@dataclass(frozen=True)
class Work:
    skus: int
    origins: int
    training_rows: float
    rounds: int


def training_rows(
    first_weeks: pd.Series, origins: tuple[pd.Timestamp, ...], refit_every: int, horizon: int
) -> float:
    """Rows LightGBM trains on, summed over refits: per SKU and horizon h, weeks t with t + h <= cutoff."""
    total = 0.0
    for k, cutoff in enumerate(origins):
        if k % refit_every:
            continue
        weeks = ((cutoff - pd.to_datetime(first_weeks)).dt.days / 7.0).clip(lower=0) + 1
        total += float(sum((weeks - h).clip(lower=0).sum() for h in range(1, horizon + 1)))
    return total


def _rounds(config: ExperimentConfig) -> int:
    return int(config.model(config.gate.arm_a).params.get("n_estimators", 300))


def measured_work(ctx: RunContext) -> Work:
    skus = pd.read_parquet(ctx.root / "prepare" / "skus.parquet")
    cal = ctx.config.calendar
    rows = training_rows(skus["first_week"], cal.origins, ctx.config.backtest.refit_every, cal.horizon)
    return Work(skus=len(skus), origins=cal.n_origins, training_rows=rows, rounds=_rounds(ctx.config))


def full_work(full: ExperimentConfig) -> Work:
    cal = full.calendar
    first = pd.Series([PANEL_START] * FULL_SKUS)
    rows = training_rows(first, cal.origins, full.backtest.refit_every, cal.horizon)
    return Work(skus=FULL_SKUS, origins=cal.n_origins, training_rows=rows, rounds=_rounds(full))


def estimate(ctx: RunContext) -> dict[str, Any]:
    full = load_config(FULL_CONFIG).config
    measured, target = measured_work(ctx), full_work(full)
    timings = forecast_timings(ctx)
    per_model: dict[str, dict[str, Any]] = {}
    sku_origin_ratio = (target.skus * target.origins) / (measured.skus * measured.origins)
    for label, group in timings.groupby("model"):
        seconds = float(group["fit_seconds"].sum() + group["predict_seconds"].sum())
        name = full.model(str(label)).name if str(label) in {m.label for m in full.models} else str(label)
        if name == "lightgbm":
            fit = float(group["fit_seconds"].sum())
            predict = float(group["predict_seconds"].sum())
            ratio = (target.training_rows * target.rounds) / (measured.training_rows * measured.rounds)
            scaled = (
                fit * ratio + predict * sku_origin_ratio * target.rounds / measured.rounds
            ) / THREAD_SPEEDUP
            basis = (
                f"fit x {ratio:.0f} (training rows x rounds), predict x SKU-origins x rounds, "
                f"/ {THREAD_SPEEDUP} threads"
            )
        else:
            scaled = seconds * sku_origin_ratio
            basis = f"x {sku_origin_ratio:.0f} (SKU-origins; per-call overhead scaled too -> upper bound)"
        per_model[str(label)] = {
            "measured_seconds": round(seconds, 2),
            "estimated_kaggle_seconds": round(scaled * KAGGLE_CPU_FACTOR, 1),
            "basis": basis,
        }
    for label, rate in CHRONOS_SERIES_PER_SECOND.items():
        per_model[label] = {
            "measured_seconds": None,
            "estimated_kaggle_seconds": round(target.skus * target.origins / rate + 120.0, 1),
            "basis": f"assumed {rate:g} series/s on a T4 (A10G figures / 3) + 120 s weight load; not "
            "measured",
        }
    stages: dict[str, dict[str, Any]] = {}
    paths_ratio = (target.skus * full.decisions.n_paths) / (measured.skus * ctx.config.decisions.n_paths)
    boot_ratio = (target.skus * full.decisions.n_bootstrap) / (
        measured.skus * ctx.config.decisions.n_bootstrap
    )
    gate_ratio = (full.gate.n_replays * full.gate.n_boot) / (
        ctx.config.gate.n_replays * ctx.config.gate.n_boot
    )
    ratios = {
        "calibration": (sku_origin_ratio, "rows (SKU-origins)"),
        "scoring": (sku_origin_ratio, "rows (SKU-origins)"),
        "decisions": (max(paths_ratio, boot_ratio), "max(SKUs x paths, SKUs x bootstrap resamples)"),
        "gate": (gate_ratio, "replays x bootstrap resamples"),
        "ops": (sku_origin_ratio, "rows (upper bound: order lines grow with SKUs)"),
    }
    for record in ctx.records():
        stage = record["stage"]
        if stage in ratios and record.get("status") == "complete":
            ratio, basis = ratios[stage]
            stages[stage] = {
                "measured_seconds": record["wall_seconds"],
                "estimated_kaggle_seconds": round(record["wall_seconds"] * ratio * KAGGLE_CPU_FACTOR, 1),
                "basis": f"x {ratio:.0f} ({basis})",
            }
    host = (ctx.records("forecasts") or [{}])[-1].get("host", {})
    return {
        "measured_run": ctx.run_id,
        "measured_host": {
            k: host.get(k) for k in ("machine", "cpu_count", "load_average_start", "load_average_end")
        },
        "assumptions": {
            "full_skus": FULL_SKUS,
            "kaggle_cpu_factor": KAGGLE_CPU_FACTOR,
            "lightgbm_thread_speedup_4_cores": THREAD_SPEEDUP,
            "setup_seconds_per_kernel": SETUP_SECONDS,
        },
        "work": {"measured": asdict(measured), "full_upper_bound": asdict(target)},
        "models": per_model,
        "analysis_stages": stages,
    }


def per_kernel(result: dict[str, Any], kernels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sum model and stage estimates into the kernels defined by ``kaggle/common.py``."""
    rows = []
    for kernel in kernels:
        seconds = SETUP_SECONDS["gpu" if kernel["gpu"] else "cpu"]
        tenants_share = len(kernel.get("tenants") or [0, 1, 2]) / 3.0
        for label in kernel.get("models", []):
            model = result["models"].get(label)
            if model is not None:
                seconds += model["estimated_kaggle_seconds"] * tenants_share
        for stage in kernel.get("analysis_stages", []):
            entry = result["analysis_stages"].get(stage)
            if entry is not None:
                seconds += entry["estimated_kaggle_seconds"]
        rows.append({"kernel": kernel["name"], "estimated_hours": round(seconds / 3600.0, 2)})
    return rows
