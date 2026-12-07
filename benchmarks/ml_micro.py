"""ML library microbenchmarks (no database): demand sample paths + order-up-to levels for a 1,000-SKU
catalogue, and conformal (mondrian) calibration on 100,000 scored rows.

* ``paths_order_up_to_chunked``: ``sample_paths`` then ``order_up_to`` in chunks of ``ml.sku_chunk`` SKUs, as
  ``services/orders.py`` does (``DECISION_SKU_CHUNK``), with ``ml.sample_paths`` paths, horizon 8, the 15
  library levels, lead time mean 2.5 weeks (CV 0.4), review period 1, service level 0.95;
* ``paths_order_up_to_single``: the same in one call for all SKUs (shows what chunking saves in memory);
* ``calibration_fit`` / ``calibration_apply``: ``Calibrator("mondrian")`` fitted on ``ml.calibration_rows``
  scored rows (8 horizons x 4 demand classes) and applied to as many forecast rows.

Each step runs ``ml.repeats`` times after one unmeasured warm-up; the result keeps every repeat's wall time
and the peak traced allocation (``tracemalloc``) of one extra call.

Usage: ``python -m benchmarks.ml_micro``
"""

from __future__ import annotations

import statistics
import time
import tracemalloc
from typing import Any

import numpy as np
import pandas as pd

from benchmarks.common import Recorder, load_config
from stockwright.app.services.panel import lead_time_profile
from stockwright.ml.calibration import Calibrator
from stockwright.ml.constants import DEMAND_CLASSES, HORIZON, LEVELS, level_cols
from stockwright.ml.decision import order_up_to
from stockwright.ml.paths import sample_paths


def quantile_cube(n_skus: int, rng: np.random.Generator) -> np.ndarray:
    """Monotone quantiles ``(n, H, L)``: negative-binomial-like spread around a per-SKU level."""
    level = rng.lognormal(1.0, 1.0, n_skus)[:, None, None]
    z = np.asarray(
        [-2.33, -1.96, -1.64, -1.28, -0.84, -0.52, -0.25, 0, 0.25, 0.52, 0.84, 1.28, 1.64, 1.96, 2.33]
    )
    spread = np.sqrt(level) * (1 + 0.05 * np.arange(HORIZON))[None, :, None]
    return np.maximum(level + spread * z[None, None, :], 0.0)


def plan(cube: np.ndarray, rho: np.ndarray, *, n_paths: int, chunk: int, seed: int) -> float:
    rng = np.random.default_rng(seed)
    lead = [lead_time_profile(2.5, 0.4)] * cube.shape[0]
    total = 0.0
    for start in range(0, cube.shape[0], chunk):
        stop = start + chunk
        paths = sample_paths(cube[start:stop], LEVELS, rho[start:stop], n_paths, rng)
        total += float(order_up_to(paths, lead[start:stop], 1, 0.95, rng).level.sum())
    return total


def scored_frame(n_rows: int, rng: np.random.Generator) -> pd.DataFrame:
    cube = quantile_cube(n_rows // HORIZON + 1, rng).reshape(-1, len(LEVELS))[:n_rows]
    frame = pd.DataFrame(cube, columns=level_cols(LEVELS))
    frame["y"] = np.maximum(cube[:, 7] + rng.normal(0, 1 + np.sqrt(cube[:, 7])), 0.0).round()
    frame["h"] = np.tile(np.arange(1, HORIZON + 1), n_rows // HORIZON + 1)[:n_rows]
    frame["sku"] = [f"P{k // HORIZON:06d}" for k in range(n_rows)]
    frame["cls"] = [DEMAND_CLASSES[(k // HORIZON) % 4] for k in range(n_rows)]
    frame["week"] = pd.Timestamp("2025-01-06") + pd.to_timedelta((np.arange(n_rows) % 52) * 7, unit="D")
    return frame


def repeat(recorder: Recorder, step: str, repeats: int, fn: Any, **params: Any) -> None:
    fn()  # warm-up (imports, numba/scipy first calls)
    with recorder.measure(step, **params, repeats=repeats) as record:
        times = []
        for _ in range(repeats):
            started = time.perf_counter()
            fn()
            times.append(time.perf_counter() - started)
        record["repeat_s"] = [round(t, 4) for t in times]
        record["median_s"] = round(statistics.median(times), 4)
        record["min_s"] = round(min(times), 4)
    # Peak traced allocation of one more call (numpy reports its buffers to tracemalloc); the RSS figures
    # above stay flat after the warm-up because the allocator keeps freed memory.
    tracemalloc.start()
    fn()
    record["tracemalloc_peak_mb"] = round(tracemalloc.get_traced_memory()[1] / 2**20, 1)
    tracemalloc.stop()


def main() -> int:
    config = load_config()
    ml = config["ml"]
    recorder = Recorder("ml_micro", config)
    rng = np.random.default_rng(7)
    n_skus, n_paths, chunk, repeats = ml["paths_skus"], ml["sample_paths"], ml["sku_chunk"], ml["repeats"]
    cube = quantile_cube(n_skus, rng)
    rho = rng.uniform(0.0, 0.6, n_skus)
    common = {"skus": n_skus, "sample_paths": n_paths, "horizon": HORIZON, "levels": len(LEVELS)}
    repeat(
        recorder,
        "paths_order_up_to_chunked",
        repeats,
        lambda: plan(cube, rho, n_paths=n_paths, chunk=chunk, seed=1),
        **common,
        chunk=chunk,
    )
    repeat(
        recorder,
        "paths_order_up_to_single",
        repeats,
        lambda: plan(cube, rho, n_paths=n_paths, chunk=n_skus, seed=1),
        **common,
        chunk=n_skus,
    )
    n_rows = ml["calibration_rows"]
    scored = scored_frame(n_rows, rng)
    forecast = scored_frame(n_rows, rng)
    classes = dict(zip(forecast["sku"], forecast["cls"], strict=False))
    fitted = Calibrator("mondrian").fit(scored)
    repeat(recorder, "calibration_fit", repeats, lambda: Calibrator("mondrian").fit(scored), rows=n_rows)
    repeat(recorder, "calibration_apply", repeats, lambda: fitted.apply(forecast, classes), rows=n_rows)
    recorder.write({"ml": ml})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
