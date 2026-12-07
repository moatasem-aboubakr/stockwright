"""Global quantile LightGBM, direct multi-horizon (PREREGISTRATION §4, §4.1).

One ``lightgbm.Booster`` per quantile level is trained with the native API on every (sku, origin, h) row whose
target week is at or before the cutoff (``features.training_rows``); the target is demand divided by the SKU's
target scale at the origin, so one model serves SKUs of any volume. Predictions are multiplied back by the
scale; the base class sorts them across levels (monotone rearrangement, Chernozhukov, Fernández-Val &
Galichon, 2010, Econometrica 78(3):1093-1125) and clips them at zero.

The model is trained on one tenant's SKUs only (ADR-0004). Persistence uses LightGBM's text format, one file
per level, plus the JSON metadata in ``model.json``. lightgbm is imported on first use: it needs the OpenMP
runtime, which callers that never train a global model should not have to provide.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from stockwright.ml.constants import HORIZON, LEVELS, SEED, level_col
from stockwright.ml.features import CATEGORICAL_FEATURES, FEATURE_COLUMNS, prediction_rows, training_rows
from stockwright.ml.models.base import Forecaster, JSONValue, check_levels


def _booster_file(level: float) -> str:
    return f"booster_{level_col(level)}.txt"


class LightGBMForecaster(Forecaster):
    """Quantile LightGBM per level with the pre-registered defaults (``n_estimators`` = boosting rounds)."""

    name: ClassVar[str] = "lightgbm"
    native_quantiles: ClassVar[bool] = True
    is_global: ClassVar[bool] = True
    stochastic: ClassVar[bool] = True

    def __init__(
        self,
        *,
        levels: Sequence[float] = LEVELS,
        horizon: int = HORIZON,
        n_estimators: int = 300,
        num_leaves: int = 31,
        learning_rate: float = 0.05,
        min_data_in_leaf: int = 50,
        feature_fraction: float = 0.8,
        bagging_fraction: float = 0.8,
        bagging_freq: int = 1,
        seed: int = SEED,
        num_threads: int = 1,
    ) -> None:
        super().__init__()
        if horizon < 1 or n_estimators < 1 or num_threads < 1:
            raise ValueError("horizon, n_estimators and num_threads must be positive")
        self.levels = check_levels(levels)
        self.horizon = horizon
        self.n_estimators = n_estimators
        self.num_leaves = num_leaves
        self.learning_rate = learning_rate
        self.min_data_in_leaf = min_data_in_leaf
        self.feature_fraction = feature_fraction
        self.bagging_fraction = bagging_fraction
        self.bagging_freq = bagging_freq
        self.seed = seed
        self.num_threads = num_threads
        self._boosters: dict[float, Any] = {}

    def params(self) -> dict[str, JSONValue]:
        return {
            "levels": list(self.levels),
            "horizon": self.horizon,
            "n_estimators": self.n_estimators,
            "num_leaves": self.num_leaves,
            "learning_rate": self.learning_rate,
            "min_data_in_leaf": self.min_data_in_leaf,
            "feature_fraction": self.feature_fraction,
            "bagging_fraction": self.bagging_fraction,
            "bagging_freq": self.bagging_freq,
            "seed": self.seed,
            "num_threads": self.num_threads,
        }

    def _train_params(self, level: float) -> dict[str, Any]:
        return {
            "objective": "quantile",
            "alpha": level,
            "num_leaves": self.num_leaves,
            "learning_rate": self.learning_rate,
            "min_data_in_leaf": self.min_data_in_leaf,
            "feature_fraction": self.feature_fraction,
            "bagging_fraction": self.bagging_fraction,
            "bagging_freq": self.bagging_freq,
            "seed": self.seed,
            "deterministic": True,
            "force_row_wise": True,
            "num_threads": self.num_threads,
            "verbosity": -1,
        }

    def _fit(self, history: pd.DataFrame, cutoff: pd.Timestamp) -> None:
        import lightgbm  # noqa: PLC0415 - needs the OpenMP runtime; imported only when used

        rows = training_rows(history, cutoff, self.horizon)
        if rows.empty:
            raise ValueError(f"no training rows: no target week at or before {cutoff.date()} has history")
        X = rows.loc[:, list(FEATURE_COLUMNS)].to_numpy(dtype=np.float64)
        target = rows["target"].to_numpy(dtype=np.float64)
        boosters: dict[float, Any] = {}
        for level in self.levels:
            dataset = lightgbm.Dataset(
                X,
                label=target,
                feature_name=list(FEATURE_COLUMNS),
                categorical_feature=list(CATEGORICAL_FEATURES),
                free_raw_data=True,
            )
            boosters[level] = lightgbm.train(
                self._train_params(level), dataset, num_boost_round=self.n_estimators
            )
        self._boosters = boosters

    def _predict(
        self, history: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: tuple[float, ...]
    ) -> tuple[list[str], np.ndarray]:
        if horizon > self.horizon:
            raise ValueError(f"trained for horizons up to {self.horizon}, asked for {horizon}")
        unknown = [q for q in levels if q not in self._boosters]
        if unknown:
            raise ValueError(f"no booster for levels {unknown}; trained levels are {list(self.levels)}")
        rows = prediction_rows(history, origin, horizon)
        X = rows.loc[:, list(FEATURE_COLUMNS)].to_numpy(dtype=np.float64)
        scale = rows["target_scale"].to_numpy(dtype=np.float64)
        Q = np.column_stack(
            [self._boosters[q].predict(X, num_threads=self.num_threads) * scale for q in levels]
        )
        skus = rows["sku"].to_numpy().reshape(-1, horizon)[:, 0]
        return [str(s) for s in skus], Q.reshape(len(skus), horizon, len(levels))

    def _state(self) -> dict[str, JSONValue]:
        return {
            "feature_columns": list(FEATURE_COLUMNS),
            "boosters": {level_col(q): _booster_file(q) for q in self._boosters},
        }

    def _save_files(self, directory: Path) -> None:
        for level, booster in self._boosters.items():
            booster.save_model(str(directory / _booster_file(level)))

    def _restore(self, state: Mapping[str, Any], directory: Path) -> None:
        import lightgbm  # noqa: PLC0415 - needs the OpenMP runtime; imported only when used

        if list(state["feature_columns"]) != list(FEATURE_COLUMNS):
            raise ValueError("the saved model was trained on a different feature set")
        files: Mapping[str, str] = state["boosters"]
        if not files:  # saved before fit
            self._boosters = {}
            return
        boosters: dict[float, Any] = {}
        for level in self.levels:
            name = files.get(level_col(level))
            if name is None:
                raise ValueError(f"the saved model has no booster for level {level}")
            if name != _booster_file(level):
                raise ValueError(f"unexpected booster file name {name!r}")
            boosters[level] = lightgbm.Booster(model_file=str(directory / name))
        self._boosters = boosters
