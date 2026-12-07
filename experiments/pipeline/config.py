"""Experiment configuration: JSON files with single inheritance, dotted overrides and a canonical hash.

A config file may name a parent with ``"extends"``; objects are merged key by key and every other value
(arrays included) replaces the parent's. Overrides given on the command line (``--set a.b=value``) are
applied to the merged document before it is parsed; list elements of ``models`` are addressed by their
label (``models.lightgbm.params.n_estimators=300``). The hash is the SHA-256 of the canonical JSON of the
effective document, so two runs with the same hash ran the same protocol.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, cast

import pandas as pd

from stockwright.ml.calibration import VARIANTS, Variant
from stockwright.ml.constants import SEED

CONFIG_DIR: Final[Path] = Path(__file__).resolve().parents[1] / "config"
FULL_CONFIG: Final[Path] = CONFIG_DIR / "full.json"
SMOKE_CONFIG: Final[Path] = CONFIG_DIR / "smoke.json"

Mode = Literal["full", "smoke"]
Period = Literal["warmup", "development", "confirmation"]
PERIODS: Final[tuple[Period, ...]] = ("warmup", "development", "confirmation")
SCORED_PERIODS: Final[tuple[Period, ...]] = ("development", "confirmation")
ChampionScope = Literal["per_tenant", "pooled"]


class ConfigError(ValueError):
    """The configuration document is malformed or inconsistent."""


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Merge ``override`` into a copy of ``base``: objects recursively, everything else replaced."""
    merged = copy.deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_document(path: Path, _chain: tuple[Path, ...] = ()) -> dict[str, Any]:
    """Read a config file and resolve its ``extends`` chain (relative to the file's directory)."""
    resolved = path.resolve()
    if resolved in _chain:
        raise ConfigError(f"config inheritance cycle through {resolved}")
    try:
        document = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"cannot read config {path}: {exc}") from exc
    if not isinstance(document, dict):
        raise ConfigError(f"{path} must hold a JSON object")
    parent = document.pop("extends", None)
    if parent is None:
        return document
    if not isinstance(parent, str):
        raise ConfigError(f"{path}: 'extends' must be a file name")
    return deep_merge(load_document(resolved.parent / parent, (*_chain, resolved)), document)


def _parse_value(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def apply_override(document: dict[str, Any], assignment: str) -> None:
    """Apply one ``dotted.path=value`` assignment in place; the value is parsed as JSON when possible."""
    path, sep, raw = assignment.partition("=")
    if not sep or not path:
        raise ConfigError(f"override {assignment!r} must look like key.path=value")
    keys = path.split(".")
    node: Any = document
    for i, key in enumerate(keys[:-1]):
        if isinstance(node, list):
            matches = [item for item in node if isinstance(item, dict) and item.get("label") == key]
            if len(matches) != 1:
                raise ConfigError(f"override {assignment!r}: no unique list element labelled {key!r}")
            node = matches[0]
        elif isinstance(node, dict):
            if key not in node:
                raise ConfigError(f"override {assignment!r}: unknown key {'.'.join(keys[: i + 1])!r}")
            node = node[key]
        else:
            raise ConfigError(f"override {assignment!r}: {'.'.join(keys[:i])!r} is not an object")
    if not isinstance(node, dict):
        raise ConfigError(f"override {assignment!r}: the parent of {keys[-1]!r} is not an object")
    node[keys[-1]] = _parse_value(raw)


def canonical_json(document: Any) -> str:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def config_hash(document: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(document).encode("ascii")).hexdigest()


def split_origins(n_origins: int) -> dict[str, int]:
    """Warm-up / development / confirmation split for a shortened run, in the pre-registered 8:12:4 ratio.

    Every period keeps at least one origin, so at least three origins are needed.
    """
    if n_origins < 3:
        raise ConfigError("at least three origins are needed (warm-up, development, confirmation)")
    warmup = max(1, round(n_origins * 8 / 24))
    confirmation = max(1, round(n_origins * 4 / 24))
    development = n_origins - warmup - confirmation
    if development < 1:
        warmup -= 1
        development = 1
    return {"warmup": warmup, "development": development, "confirmation": confirmation}


# ---------------------------------------------------------------------------------------------- typed views


def _mapping(value: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ConfigError(f"{where} must be an object")
    return cast(Mapping[str, Any], value)


def _int(value: Any, where: str, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where} must be an integer")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{where} must be >= {minimum}")
    return value


def _float(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ConfigError(f"{where} must be a number")
    return float(value)


def _str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{where} must be a non-empty string")
    return value


def _floats(value: Any, where: str) -> tuple[float, ...]:
    if not isinstance(value, Sequence) or isinstance(value, str) or not value:
        raise ConfigError(f"{where} must be a non-empty array of numbers")
    return tuple(_float(v, where) for v in value)


def _monday(value: Any, where: str) -> pd.Timestamp:
    stamp = pd.Timestamp(_str(value, where))
    if stamp != stamp.normalize() or stamp.day_of_week != 0:
        raise ConfigError(f"{where} must be a Monday date")
    return stamp


@dataclass(frozen=True)
class CalendarConfig:
    first_origin: pd.Timestamp
    n_origins: int
    warmup: int
    development: int
    confirmation: int
    horizon: int
    expected_panel_start: pd.Timestamp
    expected_panel_end: pd.Timestamp
    expected_closures: tuple[pd.Timestamp, ...]

    @property
    def origins(self) -> tuple[pd.Timestamp, ...]:
        return tuple(self.first_origin + pd.Timedelta(weeks=k) for k in range(self.n_origins))

    def period_of(self, index: int) -> Period:
        if index < self.warmup:
            return "warmup"
        if index < self.warmup + self.development:
            return "development"
        return "confirmation"

    def origins_in(self, *periods: Period) -> tuple[pd.Timestamp, ...]:
        return tuple(o for k, o in enumerate(self.origins) if self.period_of(k) in periods)

    @property
    def selection_cutoff(self) -> pd.Timestamp:
        """Last target week any choice (calibration variant, champion) may see: the first confirmation origin,
        so no choice sees an actual that the confirmation window scores. Without a confirmation window it is
        the last target week of the run."""
        confirmation = self.origins_in("confirmation")
        if confirmation:
            return confirmation[0]
        return self.origins[-1] + pd.Timedelta(weeks=self.horizon)

    def period_frame(self) -> pd.DataFrame:
        """``origin`` -> ``period`` lookup table."""
        return pd.DataFrame(
            {
                "origin": pd.DatetimeIndex(self.origins).astype("datetime64[ns]"),
                "period": [self.period_of(k) for k in range(self.n_origins)],
            }
        )


@dataclass(frozen=True)
class SkuFilterConfig:
    min_history_weeks: int
    min_nonzero_weeks: int
    expected_count: int | None
    expected_classes: dict[str, int]
    max_skus: int | None


@dataclass(frozen=True)
class TenantProfile:
    tenant: str
    profile: str
    lead_time_mean_weeks: float
    lead_time_cv: float


@dataclass(frozen=True)
class TenancyConfig:
    n_tenants: int
    profiles: tuple[TenantProfile, ...]
    lead_time_max_weeks: int
    unit_cost_factor: float
    holding_rate: float

    @property
    def tenants(self) -> tuple[str, ...]:
        return tuple(p.tenant for p in self.profiles)

    def profile(self, tenant: str) -> TenantProfile:
        for p in self.profiles:
            if p.tenant == tenant:
                return p
        raise KeyError(tenant)


@dataclass(frozen=True)
class WeightsPin:
    repo: str
    revision: str


@dataclass(frozen=True)
class ModelConfig:
    label: str
    name: str
    params: dict[str, Any]
    role: Literal["ladder", "gate_arm"]
    tsfm: bool
    weights: WeightsPin | None

    @property
    def in_ladder(self) -> bool:
        return self.role == "ladder"


@dataclass(frozen=True)
class BacktestSettings:
    refit_every: int
    calibration_window: int
    min_bin_size: int
    tracking_step: float
    variants: tuple[Variant, ...]


@dataclass(frozen=True)
class ScoringConfig:
    baseline: str
    n_bootstrap: int
    confidence: float
    alpha: float
    coverage_tolerance_pp: float
    h2_intervals: tuple[int, ...]
    uncalibrated_report_models: tuple[str, ...]
    pit_bins: int
    skill_ratio_clip: tuple[float, float]


@dataclass(frozen=True)
class DecisionConfig:
    review_period: int
    n_paths: int
    service_levels: tuple[float, ...]
    merchant_cover_weeks: tuple[float, ...]
    merchant_lookback_weeks: int
    h1_cover_weeks: float
    n_bootstrap: int
    autocorrelation_shrinkage: float
    sensitivity_holding_rates: tuple[float, ...]
    sensitivity_unit_cost_factors: tuple[float, ...]


@dataclass(frozen=True)
class GateConfig:
    arm_a: str
    arm_b: str
    alpha: float
    block: int
    n_boot: int
    n_replays: int
    improvements: tuple[float, ...]
    max_false_promotion_rate: float
    lineage_first_window: int
    lineage_step: int


@dataclass(frozen=True)
class OpsConfig:
    upload_weeks: int
    n_trials: int
    block_rows: int
    duplicate_orders: int
    date_offsets_days: tuple[int, ...]
    burst_share: float
    weekly_cycle_service_level: float


@dataclass(frozen=True)
class ExperimentConfig:
    name: str
    mode: Mode
    seed: int
    calendar: CalendarConfig
    sku_filter: SkuFilterConfig
    tenancy: TenancyConfig
    models: tuple[ModelConfig, ...]
    backtest: BacktestSettings
    champion_scope: ChampionScope
    scoring: ScoringConfig
    decisions: DecisionConfig
    gate: GateConfig
    ops: OpsConfig
    synthetic_skus: int = 26
    """Catalogue size of the synthetic fixture (smoke runs and runtime calibration only)."""

    def model(self, label: str) -> ModelConfig:
        for m in self.models:
            if m.label == label:
                return m
        raise KeyError(f"no model labelled {label!r} in the config")

    @property
    def ladder(self) -> tuple[ModelConfig, ...]:
        return tuple(m for m in self.models if m.in_ladder)


def _calendar(d: Mapping[str, Any]) -> CalendarConfig:
    splits = _mapping(d.get("splits"), "calendar.splits")
    n = _int(d.get("n_origins"), "calendar.n_origins", 3)
    warmup = _int(splits.get("warmup"), "calendar.splits.warmup", 1)
    development = _int(splits.get("development"), "calendar.splits.development", 1)
    confirmation = _int(splits.get("confirmation"), "calendar.splits.confirmation", 1)
    if warmup + development + confirmation != n:
        raise ConfigError("calendar.splits must add up to calendar.n_origins")
    closures = d.get("expected_closures", [])
    if not isinstance(closures, list):
        raise ConfigError("calendar.expected_closures must be an array")
    return CalendarConfig(
        first_origin=_monday(d.get("first_origin"), "calendar.first_origin"),
        n_origins=n,
        warmup=warmup,
        development=development,
        confirmation=confirmation,
        horizon=_int(d.get("horizon"), "calendar.horizon", 1),
        expected_panel_start=_monday(d.get("expected_panel_start"), "calendar.expected_panel_start"),
        expected_panel_end=_monday(d.get("expected_panel_end"), "calendar.expected_panel_end"),
        expected_closures=tuple(_monday(c, "calendar.expected_closures") for c in closures),
    )


def _sku_filter(d: Mapping[str, Any]) -> SkuFilterConfig:
    expected = d.get("expected_count")
    max_skus = d.get("max_skus")
    classes = _mapping(d.get("expected_classes", {}), "sku_filter.expected_classes")
    return SkuFilterConfig(
        min_history_weeks=_int(d.get("min_history_weeks"), "sku_filter.min_history_weeks", 1),
        min_nonzero_weeks=_int(d.get("min_nonzero_weeks"), "sku_filter.min_nonzero_weeks", 1),
        expected_count=None if expected is None else _int(expected, "sku_filter.expected_count", 0),
        expected_classes={str(k): _int(v, "sku_filter.expected_classes", 0) for k, v in classes.items()},
        max_skus=None if max_skus is None else _int(max_skus, "sku_filter.max_skus", 2),
    )


def _tenancy(d: Mapping[str, Any]) -> TenancyConfig:
    raw_profiles = _mapping(d.get("profiles"), "tenancy.profiles")
    n = _int(d.get("n_tenants"), "tenancy.n_tenants", 1)
    expected = [f"T{i}" for i in range(n)]
    if sorted(raw_profiles) != expected:
        raise ConfigError(f"tenancy.profiles must define exactly {expected}")
    profiles = []
    for tenant in expected:
        p = _mapping(raw_profiles[tenant], f"tenancy.profiles.{tenant}")
        profiles.append(
            TenantProfile(
                tenant=tenant,
                profile=_str(p.get("profile"), f"tenancy.profiles.{tenant}.profile"),
                lead_time_mean_weeks=_float(p.get("lead_time_mean_weeks"), f"{tenant}.lead_time_mean_weeks"),
                lead_time_cv=_float(p.get("lead_time_cv"), f"{tenant}.lead_time_cv"),
            )
        )
    factor = _float(d.get("unit_cost_factor"), "tenancy.unit_cost_factor")
    if not 0 < factor <= 1:
        raise ConfigError("tenancy.unit_cost_factor must be in (0, 1]")
    return TenancyConfig(
        n_tenants=n,
        profiles=tuple(profiles),
        lead_time_max_weeks=_int(d.get("lead_time_max_weeks"), "tenancy.lead_time_max_weeks", 1),
        unit_cost_factor=factor,
        holding_rate=_float(d.get("holding_rate"), "tenancy.holding_rate"),
    )


def _models(raw: Any) -> tuple[ModelConfig, ...]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError("models must be a non-empty array")
    models = []
    for i, item in enumerate(raw):
        m = _mapping(item, f"models[{i}]")
        role = m.get("role", "ladder")
        if role not in ("ladder", "gate_arm"):
            raise ConfigError(f"models[{i}].role must be 'ladder' or 'gate_arm'")
        weights = m.get("weights")
        pin = None
        if weights is not None:
            w = _mapping(weights, f"models[{i}].weights")
            pin = WeightsPin(
                repo=_str(w.get("repo"), "weights.repo"), revision=_str(w.get("revision"), "rev")
            )
        params = dict(_mapping(m.get("params", {}), f"models[{i}].params"))
        models.append(
            ModelConfig(
                label=_str(m.get("label"), f"models[{i}].label"),
                name=_str(m.get("name"), f"models[{i}].name"),
                params=params,
                role=cast(Literal["ladder", "gate_arm"], role),
                tsfm=bool(m.get("tsfm", False)),
                weights=pin,
            )
        )
    labels = [m.label for m in models]
    if len(set(labels)) != len(labels):
        raise ConfigError(f"model labels must be unique: {labels}")
    return tuple(models)


def parse_config(document: Mapping[str, Any]) -> ExperimentConfig:
    """Validate and type the effective config document."""
    mode = document.get("mode")
    if mode not in ("full", "smoke"):
        raise ConfigError("mode must be 'full' or 'smoke'")
    seed = _int(document.get("seed"), "seed")
    if seed != SEED:
        raise ConfigError(f"seed must be the pre-registered {SEED} (constants.SEED)")
    bt = _mapping(document.get("backtest"), "backtest")
    variants = tuple(bt.get("variants", VARIANTS))
    if any(v not in VARIANTS for v in variants) or "none" not in variants:
        raise ConfigError(f"backtest.variants must be drawn from {VARIANTS} and include 'none'")
    sc = _mapping(document.get("scoring"), "scoring")
    clip = _floats(sc.get("skill_ratio_clip"), "scoring.skill_ratio_clip")
    if len(clip) != 2 or not 0 < clip[0] < clip[1]:
        raise ConfigError("scoring.skill_ratio_clip must be [low, high] with 0 < low < high")
    dc = _mapping(document.get("decisions"), "decisions")
    sens = _mapping(dc.get("sensitivity"), "decisions.sensitivity")
    gt = _mapping(document.get("gate"), "gate")
    ops = _mapping(document.get("ops"), "ops")
    selection = _mapping(document.get("selection", {}), "selection")
    scope = selection.get("champion_scope", "per_tenant")
    if scope not in ("per_tenant", "pooled"):
        raise ConfigError("selection.champion_scope must be 'per_tenant' or 'pooled'")
    config = ExperimentConfig(
        name=_str(document.get("name"), "name"),
        mode=cast(Mode, mode),
        seed=seed,
        calendar=_calendar(_mapping(document.get("calendar"), "calendar")),
        sku_filter=_sku_filter(_mapping(document.get("sku_filter"), "sku_filter")),
        tenancy=_tenancy(_mapping(document.get("tenancy"), "tenancy")),
        models=_models(document.get("models")),
        backtest=BacktestSettings(
            refit_every=_int(bt.get("refit_every"), "backtest.refit_every", 1),
            calibration_window=_int(bt.get("calibration_window"), "backtest.calibration_window", 1),
            min_bin_size=_int(bt.get("min_bin_size"), "backtest.min_bin_size", 1),
            tracking_step=_float(bt.get("tracking_step"), "backtest.tracking_step"),
            variants=cast(tuple[Variant, ...], variants),
        ),
        champion_scope=cast(ChampionScope, scope),
        scoring=ScoringConfig(
            baseline=_str(sc.get("baseline"), "scoring.baseline"),
            n_bootstrap=_int(sc.get("n_bootstrap"), "scoring.n_bootstrap", 10),
            confidence=_float(sc.get("confidence"), "scoring.confidence"),
            alpha=_float(sc.get("alpha"), "scoring.alpha"),
            coverage_tolerance_pp=_float(sc.get("coverage_tolerance_pp"), "scoring.coverage_tolerance_pp"),
            h2_intervals=tuple(int(v) for v in _floats(sc.get("h2_intervals"), "scoring.h2_intervals")),
            uncalibrated_report_models=tuple(str(v) for v in sc.get("uncalibrated_report_models", [])),
            pit_bins=_int(sc.get("pit_bins"), "scoring.pit_bins", 2),
            skill_ratio_clip=(clip[0], clip[1]),
        ),
        decisions=DecisionConfig(
            review_period=_int(dc.get("review_period"), "decisions.review_period", 1),
            n_paths=_int(dc.get("n_paths"), "decisions.n_paths", 10),
            service_levels=_floats(dc.get("service_levels"), "decisions.service_levels"),
            merchant_cover_weeks=_floats(dc.get("merchant_cover_weeks"), "decisions.merchant_cover_weeks"),
            merchant_lookback_weeks=_int(dc.get("merchant_lookback_weeks"), "decisions.lookback", 1),
            h1_cover_weeks=_float(dc.get("h1_cover_weeks"), "decisions.h1_cover_weeks"),
            n_bootstrap=_int(dc.get("n_bootstrap"), "decisions.n_bootstrap", 10),
            autocorrelation_shrinkage=_float(dc.get("autocorrelation_shrinkage"), "decisions.shrinkage"),
            sensitivity_holding_rates=_floats(sens.get("holding_rates"), "sensitivity.holding_rates"),
            sensitivity_unit_cost_factors=_floats(
                sens.get("unit_cost_factors"), "sensitivity.unit_cost_factors"
            ),
        ),
        gate=GateConfig(
            arm_a=_str(gt.get("arm_a"), "gate.arm_a"),
            arm_b=_str(gt.get("arm_b"), "gate.arm_b"),
            alpha=_float(gt.get("alpha"), "gate.alpha"),
            block=_int(gt.get("block"), "gate.block", 1),
            n_boot=_int(gt.get("n_boot"), "gate.n_boot", 10),
            n_replays=_int(gt.get("n_replays"), "gate.n_replays", 1),
            improvements=_floats(gt.get("improvements"), "gate.improvements"),
            max_false_promotion_rate=_float(gt.get("max_false_promotion_rate"), "gate.max_rate"),
            lineage_first_window=_int(gt.get("lineage_first_window"), "gate.lineage_first_window", 2),
            lineage_step=_int(gt.get("lineage_step"), "gate.lineage_step", 1),
        ),
        synthetic_skus=_int(
            _mapping(document.get("synthetic", {}), "synthetic").get("n_skus", 26), "synthetic.n_skus", 4
        ),
        ops=OpsConfig(
            upload_weeks=_int(ops.get("upload_weeks"), "ops.upload_weeks", 1),
            n_trials=_int(ops.get("n_trials"), "ops.n_trials", 1),
            block_rows=_int(ops.get("block_rows"), "ops.block_rows", 1),
            duplicate_orders=_int(ops.get("duplicate_orders"), "ops.duplicate_orders", 1),
            date_offsets_days=tuple(int(v) for v in _floats(ops.get("date_offsets_days"), "ops.offsets")),
            burst_share=_float(ops.get("burst_share"), "ops.burst_share"),
            weekly_cycle_service_level=_float(ops.get("weekly_cycle_service_level"), "ops.service_level"),
        ),
    )
    _cross_check(config)
    return config


def _cross_check(config: ExperimentConfig) -> None:
    labels = {m.label for m in config.models}
    for needed, where in (
        (config.scoring.baseline, "scoring.baseline"),
        (config.gate.arm_a, "gate.arm_a"),
        (config.gate.arm_b, "gate.arm_b"),
    ):
        if needed not in labels:
            raise ConfigError(f"{where} names {needed!r}, which is not a configured model")
    if config.decisions.h1_cover_weeks not in config.decisions.merchant_cover_weeks:
        raise ConfigError("decisions.h1_cover_weeks must be one of decisions.merchant_cover_weeks")
    if any(not 0 < s < 1 for s in config.decisions.service_levels):
        raise ConfigError("decisions.service_levels must lie in (0, 1)")
    if config.gate.lineage_first_window > config.calendar.development + config.calendar.confirmation:
        raise ConfigError("gate.lineage_first_window exceeds the number of scored origins")


@dataclass(frozen=True)
class LoadedConfig:
    """The effective document (what is hashed and stored) and its typed view."""

    document: dict[str, Any]
    config: ExperimentConfig
    digest: str
    source: str


def load_config(
    path: Path,
    *,
    overrides: Sequence[str] = (),
    n_origins: int | None = None,
    max_skus: int | None = None,
) -> LoadedConfig:
    """Load ``path``, apply overrides (``--set``, ``--origins``, ``--max-skus``), parse and hash."""
    document = load_document(path)
    for assignment in overrides:
        apply_override(document, assignment)
    if n_origins is not None:
        document["calendar"]["n_origins"] = n_origins
        document["calendar"]["splits"] = split_origins(n_origins)
    if max_skus is not None:
        document["sku_filter"]["max_skus"] = max_skus
    config = parse_config(document)
    try:
        source = str(path.resolve().relative_to(CONFIG_DIR.parents[1]))
    except ValueError:
        source = path.name
    return LoadedConfig(document=document, config=config, digest=config_hash(document), source=source)
