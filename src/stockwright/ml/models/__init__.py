"""Forecaster registry (ARCHITECTURE §3.4): ids match the pre-registered model list (PREREGISTRATION §4).

Importing this package is cheap: statsforecast, lightgbm and torch are imported by the models on first use.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from stockwright.ml.models.base import Forecaster, ModelUnavailable, read_model_document
from stockwright.ml.models.baselines import MovingAverageForecaster, NaiveForecaster, SeasonalNaiveForecaster
from stockwright.ml.models.chronos import Chronos2Forecaster, ChronosBoltSmallForecaster
from stockwright.ml.models.gbm import LightGBMForecaster
from stockwright.ml.models.statistical import CrostonSBAForecaster, ETSForecaster, TSBForecaster

MODEL_REGISTRY: Final[dict[str, type[Forecaster]]] = {
    cls.name: cls
    for cls in (
        NaiveForecaster,
        SeasonalNaiveForecaster,
        MovingAverageForecaster,
        CrostonSBAForecaster,
        TSBForecaster,
        ETSForecaster,
        LightGBMForecaster,
        Chronos2Forecaster,
        ChronosBoltSmallForecaster,
    )
}


def build(name: str, **params: object) -> Forecaster:
    """Instantiate the registered model ``name`` with keyword parameters."""
    try:
        cls = MODEL_REGISTRY[name]
    except KeyError:
        raise ValueError(f"unknown model {name!r}; registered: {sorted(MODEL_REGISTRY)}") from None
    return cls(**params)


def load_model(directory: Path) -> Forecaster:
    """Load a saved model of any registered type from its directory (dispatches on ``model.json``)."""
    name = read_model_document(directory)["model"]
    if name not in MODEL_REGISTRY:
        raise ValueError(f"{directory} holds an unregistered model {name!r}")
    return MODEL_REGISTRY[name].load(directory)


__all__ = [
    "MODEL_REGISTRY",
    "Chronos2Forecaster",
    "ChronosBoltSmallForecaster",
    "CrostonSBAForecaster",
    "ETSForecaster",
    "Forecaster",
    "LightGBMForecaster",
    "ModelUnavailable",
    "MovingAverageForecaster",
    "NaiveForecaster",
    "SeasonalNaiveForecaster",
    "TSBForecaster",
    "build",
    "load_model",
]
