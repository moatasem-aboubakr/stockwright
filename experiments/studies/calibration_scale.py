"""Study: which per-SKU scale should normalise conformal residuals?

Conformal offsets are pooled over SKUs of different volume, so residuals are divided by a per-SKU scale before
pooling and the offsets are multiplied back by it (``stockwright.ml.calibration``). Every calibrated offset of
a SKU, and so its order-up-to level, is proportional to that scale. This study compares candidate scales on
synthetic lumpy SKUs whose true demand distribution is known:

- 60 SKUs, 110 weeks; each week is a hit with probability U(0.15, 0.45) and a hit's size is
  ceil(exp(mu + sigma * z)) with mu ~ U(1.5, 3.5); sigma is 1.0 or 1.6;
- optionally one wholesale-sized week (50x the SKU's typical size) early in the history of every sixth SKU;
- moving-average forecasts, Mondrian calibration over 20 rolling origins (the library's ``run_backtest``),
  then the final calibrator, sample paths and the (R, S) order-up-to level at a 95% service target with
  lead time 2.5 weeks (CV 0.4) and weekly review, as the product computes them.

For each scale it reports the pooled backtest coverage of the calibrated 80/95/99% quantiles, the spread of
per-SKU 90% coverage, and the ratio of each SKU's order-up-to level S to the true 95% quantile of its
protection-interval demand (simulated from the generating process). A ratio of 1 is exact; above 1 orders
too much.

Run from the repository root (LightGBM is not needed); the argument is the output CSV:

    .venv/bin/python -m experiments.studies.calibration_scale \
        experiments/studies/results/calibration_scale.csv

The candidate is injected where the backtest computes each origin's ``cal_scale`` column and where the final
calibrator is applied, so fitting and applying always use the same scale.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from stockwright.ml import backtest
from stockwright.ml.backtest import BacktestConfig, ModelSpec, calibration_window, run_backtest
from stockwright.ml.calibration import CAL_SCALE_COLUMN, Calibrator, normalising_scale
from stockwright.ml.constants import HORIZON, LEVELS, level_col, quantile_matrix
from stockwright.ml.data.classify import classify
from stockwright.ml.decision import LeadTime, order_up_to
from stockwright.ml.metrics import metric_scale
from stockwright.ml.models import build
from stockwright.ml.paths import lag1_autocorrelation, sample_paths

Scale = Callable[[pd.DataFrame, pd.Timestamp], pd.Series]
N_SKUS, N_WEEKS, N_ORIGINS, SEED = 60, 110, 20, 1
LEAD_TIME = LeadTime(2.5, 0.4)
SERVICE_LEVEL, REVIEW_PERIOD = 0.95, 1


def _steps(demand: pd.DataFrame, cutoff: pd.Timestamp, window: int | None) -> pd.DataFrame:
    history = demand.loc[demand["week"] <= cutoff, ["sku", "week", "y"]].sort_values(["sku", "week"])
    if window is not None:
        history = history.groupby("sku", sort=True).tail(window + 1)
    step = history.groupby("sku", sort=True)["y"].diff().abs()
    return pd.DataFrame({"sku": history["sku"].astype(str), "d": step}).dropna()


def _named(values: pd.Series) -> pd.Series:
    return values.where(values > 0).astype(np.float64).rename(CAL_SCALE_COLUMN).rename_axis("sku")


def trailing_mean(window: int) -> Scale:
    def scale(demand: pd.DataFrame, cutoff: pd.Timestamp) -> pd.Series:
        return _named(_steps(demand, cutoff, window).groupby("sku")["d"].mean())

    return scale


def trailing_capped(window: int, multiple: float) -> Scale:
    def scale(demand: pd.DataFrame, cutoff: pd.Timestamp) -> pd.Series:
        steps = _steps(demand, cutoff, window)
        cap = steps.loc[steps["d"] > 0].groupby("sku")["d"].median() * multiple
        clipped = steps["d"].clip(upper=steps["sku"].map(cap).fillna(0.0))
        return _named(clipped.groupby(steps["sku"]).mean())

    return scale


def trimmed(fraction: float) -> Scale:
    def one(d: pd.Series) -> float:
        values = np.sort(d.to_numpy(dtype=np.float64))
        drop = int(np.ceil(fraction * values.size))
        kept = values[: values.size - drop] if values.size - drop >= 2 else values
        return float(kept.mean())

    def scale(demand: pd.DataFrame, cutoff: pd.Timestamp) -> pd.Series:
        return _named(_steps(demand, cutoff, None).groupby("sku")["d"].apply(one))

    return scale


CANDIDATES: dict[str, Scale] = {
    "metric_scale (unwinsorised, whole history)": lambda d, c: metric_scale(d, c).rename(CAL_SCALE_COLUMN),
    "trailing 52 weeks, mean": trailing_mean(52),
    "whole history, capped at 3x median (normalising_scale)": normalising_scale,
    "trailing 52 weeks, capped at 3x median": trailing_capped(52, 3.0),
    "whole history, top 2% of steps trimmed": trimmed(0.02),
}


def synthetic_panel(
    sigma: float, spike: bool, rng: np.random.Generator
) -> tuple[pd.DataFrame, dict[str, tuple[float, float]], set[str]]:
    """Weekly demand panel, each SKU's (hit probability, log-size location) and the spiked SKUs."""
    weeks = pd.date_range("2022-01-03", periods=N_WEEKS, freq="7D")
    hit_probability = rng.uniform(0.15, 0.45, N_SKUS)
    location = rng.uniform(1.5, 3.5, N_SKUS)
    rows: list[tuple[str, pd.Timestamp, float, float, bool]] = []
    params: dict[str, tuple[float, float]] = {}
    spiked: set[str] = set()
    for i in range(N_SKUS):
        sku = f"S{i:03d}"
        hits = rng.random(N_WEEKS) < hit_probability[i]
        y = hits * np.ceil(np.exp(location[i] + sigma * rng.standard_normal(N_WEEKS)))
        y[0] = max(y[0], 1.0)
        if spike and i % 6 == 0:
            y[10 + i % 20] = 50 * np.ceil(np.exp(location[i]))
            spiked.add(sku)
        params[sku] = (float(hit_probability[i]), float(location[i]))
        rows.extend((sku, week, float(v), 1.0, False) for week, v in zip(weeks, y, strict=True))
    return pd.DataFrame(rows, columns=["sku", "week", "y", "price", "closed"]), params, spiked


def true_s(params: tuple[float, float], sigma: float, rng: np.random.Generator, n: int = 40_000) -> float:
    """True 95% quantile of demand over the protection interval (R + L weeks) for one SKU."""
    hit_probability, location = params
    lead = LEAD_TIME.sample(n, rng)
    hits = rng.random((n, LEAD_TIME.max_weeks + REVIEW_PERIOD)) < hit_probability
    weekly = hits * np.ceil(np.exp(location + sigma * rng.standard_normal(hits.shape)))
    cumulative = np.cumsum(weekly, axis=1)
    protection = cumulative[np.arange(n), lead + REVIEW_PERIOD - 1]
    return float(np.quantile(protection, SERVICE_LEVEL))


def evaluate(name: str, scale: Scale, sigma: float, spike: bool) -> dict[str, object]:
    rng = np.random.default_rng(SEED)
    demand, params, spiked = synthetic_panel(sigma, spike, rng)
    end = pd.Timestamp(demand["week"].max())
    origins = tuple(end - pd.Timedelta(weeks=HORIZON + k) for k in range(N_ORIGINS - 1, -1, -1))
    config = BacktestConfig(
        models=(ModelSpec("moving_average"),), origins=origins, calibration_variants=("mondrian",)
    )
    with mock.patch.object(backtest, "normalising_scale", scale):
        result = run_backtest(demand, config)
    calibrated = result.calibrated["mondrian"]
    covered = {
        tau: float((calibrated["y"] <= calibrated[level_col(tau)]).mean()) for tau in (0.8, 0.95, 0.99)
    }
    hit_90 = (calibrated["y"] <= calibrated[level_col(0.9)]).astype(np.float64)
    per_sku_90 = hit_90.groupby(calibrated["sku"]).mean()

    residuals = calibration_window(result.raw, end + pd.Timedelta(weeks=1), origins, 8)
    calibrator = Calibrator("mondrian", LEVELS).fit(residuals)
    model = build("moving_average").fit(demand, end)
    forecast = model.predict(demand, end, HORIZON, LEVELS)
    classes = {str(k): str(v) for k, v in classify(demand, end).items()}
    scales = {str(k): float(v) for k, v in scale(demand, end).items()}
    out = calibrator.apply(forecast, classes, scales).sort_values(["sku", "h"])
    skus = sorted(out["sku"].unique())
    quantiles = quantile_matrix(out, LEVELS).reshape(len(skus), HORIZON, len(LEVELS))
    history = demand.pivot(index="sku", columns="week", values="y").loc[skus].to_numpy()
    paths = sample_paths(quantiles, LEVELS, lag1_autocorrelation(history[:, -52:]), 2_000, rng)
    target = order_up_to(paths, LEAD_TIME, REVIEW_PERIOD, SERVICE_LEVEL, rng)
    ratio = np.array([target.level[i] / max(true_s(params[s], sigma, rng), 1.0) for i, s in enumerate(skus)])
    is_spiked = np.array([s in spiked for s in skus])
    return {
        "scale": name,
        "sigma": sigma,
        "spike": spike,
        "coverage_80": round(covered[0.8], 3),
        "coverage_95": round(covered[0.95], 3),
        "coverage_99": round(covered[0.99], 3),
        "sku_coverage_90_p10": round(float(per_sku_90.quantile(0.1)), 3),
        "sku_coverage_90_p90": round(float(per_sku_90.quantile(0.9)), 3),
        "s_ratio_p10": round(float(np.quantile(ratio, 0.1)), 2),
        "s_ratio_median": round(float(np.median(ratio)), 2),
        "s_ratio_p90": round(float(np.quantile(ratio, 0.9)), 2),
        "s_ratio_max": round(float(ratio.max()), 2),
        "s_ratio_median_spiked": round(float(np.median(ratio[is_spiked])), 2) if is_spiked.any() else None,
    }


def main(argv: list[str]) -> int:
    destination = Path(argv[1]) if len(argv) > 1 else Path("calibration_scale.csv")
    rows = []
    for sigma in (1.0, 1.6):
        for spike in (False, True):
            for name, scale in CANDIDATES.items():
                rows.append(evaluate(name, scale, sigma, spike))
                print(rows[-1], flush=True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(destination, index=False)
    print(f"wrote {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
