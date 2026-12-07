"""Stage ``forecasts``: rolling-origin backtest of every configured model, one call per tenant and model.

Each (tenant, model) is one resumable unit written to ``forecasts/raw/<tenant>/<label>.parquet`` (the raw
Scored frame of :func:`stockwright.ml.backtest.run_backtest`) with a JSON sidecar holding the config hash,
timings and availability. The harness refits LightGBM every ``refit_every`` origins and the local models at
every origin, truncating the panel before every fit and predict (PREREGISTRATION §3). Calibration is a
separate stage, so this stage asks the harness only for the uncalibrated variant.

Units can be split across processes or Kaggle kernels with ``--models`` and ``--tenants``; each invocation
writes its own stage record (``part``). Foundation models run only with ``--with-chronos``; their weights are
read from ``--weights-dir`` (a Hugging Face cache directory filled by ``experiments/fetch_weights.py``) at the
revision pinned in the config.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd

from experiments.pipeline.config import ModelConfig
from experiments.pipeline.deviations import Deviation
from experiments.pipeline.prepare import load_prepared
from experiments.pipeline.runctx import RunContext, RunError, read_json, write_json, write_parquet
from stockwright.ml.backtest import BacktestConfig, ModelSpec, run_backtest


def resolve_device(requested: str) -> str:
    """``auto`` -> ``cuda`` when torch sees a GPU, else ``cpu``; other values pass through."""
    if requested != "auto":
        return requested
    try:
        import torch  # noqa: PLC0415 - optional tsfm extra
    except ImportError:
        return "cpu"
    return "cuda" if bool(torch.cuda.is_available()) else "cpu"


def snapshot_directory(weights_dir: Path, repo: str, revision: str) -> Path:
    """Where ``huggingface_hub.snapshot_download(repo, revision=..., cache_dir=weights_dir)`` puts files."""
    return weights_dir / f"models--{repo.replace('/', '--')}" / "snapshots" / revision


def model_params(model: ModelConfig, *, device: str, weights_dir: Path | None) -> dict[str, Any]:
    params = dict(model.params)
    if model.tsfm:
        params.setdefault("device", device)
        if model.weights is not None:
            params["weights_revision"] = model.weights.revision
            if weights_dir is not None:
                params["model_path"] = str(
                    snapshot_directory(weights_dir, model.weights.repo, model.weights.revision)
                )
            else:
                params["model_path"] = model.weights.repo
    return params


def unit_paths(ctx: RunContext, tenant: str, label: str) -> tuple[Path, Path]:
    base = ctx.root / "forecasts" / "raw" / tenant
    return base / f"{label}.parquet", base / f"{label}.json"


def unit_status(ctx: RunContext, tenant: str, label: str) -> dict[str, Any] | None:
    """The unit's sidecar if it was produced under the current config, else None."""
    frame_path, meta_path = unit_paths(ctx, tenant, label)
    if not meta_path.exists():
        return None
    meta: dict[str, Any] = read_json(meta_path)
    if meta.get("config_hash") != ctx.loaded.digest:
        return None
    if meta.get("status") == "complete" and not frame_path.exists():
        return None
    return meta


def select(items: Sequence[str], wanted: Sequence[str] | None, what: str) -> list[str]:
    if not wanted:
        return list(items)
    unknown = [w for w in wanted if w not in items]
    if unknown:
        raise RunError(f"unknown {what} {unknown}; configured: {list(items)}")
    return [i for i in items if i in wanted]


def run_forecasts(
    ctx: RunContext,
    *,
    models: Sequence[str] | None = None,
    tenants: Sequence[str] | None = None,
    with_chronos: bool = False,
    device: str = "auto",
    weights_dir: Path | None = None,
    force: bool = False,
) -> None:
    config = ctx.config
    demand, skus = load_prepared(ctx)
    labels = select([m.label for m in config.models], models, "models")
    chosen_tenants = select(list(config.tenancy.tenants), tenants, "tenants")
    resolved_device = resolve_device(device) if with_chronos else "cpu"
    part = None if models is None and tenants is None else "-".join([*labels, *chosen_tenants])
    if part is not None and len(part) > 60:
        part = f"{len(labels)}models-{'-'.join(chosen_tenants)}"
    params = {
        "models": labels,
        "tenants": chosen_tenants,
        "with_chronos": with_chronos,
        "device": resolved_device,
        "weights_dir": None if weights_dir is None else weights_dir.name,
    }
    cal = config.calendar
    bt = config.backtest
    with ctx.stage("forecasts", part=part, params=params) as record:
        done: list[str] = []
        for tenant in chosen_tenants:
            tenant_skus = skus.loc[skus["tenant"] == tenant, "sku"]
            demand_t = demand.loc[demand["sku"].isin(tenant_skus)].reset_index(drop=True)
            for label in labels:
                model = config.model(label)
                unit = f"{tenant}/{label}"
                if model.tsfm and not with_chronos:
                    print(f"forecasts: {unit} skipped (foundation model; pass --with-chronos)")
                    continue
                if not force and unit_status(ctx, tenant, label) is not None:
                    print(f"forecasts: {unit} already done")
                    done.append(unit)
                    continue
                if demand_t.empty:
                    raise RunError(f"tenant {tenant} has no SKUs in this run")
                spec = ModelSpec(
                    model.name,
                    params=model_params(model, device=resolved_device, weights_dir=weights_dir),
                    label=label,
                )
                backtest_config = BacktestConfig(
                    models=(spec,),
                    origins=cal.origins,
                    horizon=cal.horizon,
                    refit_every=bt.refit_every,
                    calibration_variants=("none",),
                    calibration_window=bt.calibration_window,
                    min_bin_size=bt.min_bin_size,
                    tracking_step=bt.tracking_step,
                    seed=config.seed,
                )
                start = time.perf_counter()
                result = run_backtest(demand_t, backtest_config)
                wall = time.perf_counter() - start
                frame_path, meta_path = unit_paths(ctx, tenant, label)
                meta: dict[str, Any] = {
                    "tenant": tenant,
                    "model": label,
                    "registry_name": model.name,
                    "params": spec.params,
                    "config_hash": ctx.loaded.digest,
                    "n_skus": int(demand_t["sku"].nunique()),
                    "n_origins": len(cal.origins),
                    "wall_seconds": round(wall, 3),
                }
                if label in result.unavailable:
                    meta.update(status="unavailable", reason=result.unavailable[label])
                    record.deviate(
                        Deviation(
                            id=f"model_unavailable_{label}",
                            kind="model_unavailable",
                            section="4",
                            description=f"{label} could not run: {result.unavailable[label]}",
                            observed=tenant,
                        )
                    )
                    write_json(meta_path, meta)
                    print(f"forecasts: {unit} unavailable: {result.unavailable[label]}")
                    continue
                timing = result.timing[label]
                meta.update(
                    status="complete",
                    rows=len(result.raw),
                    fit_seconds=round(timing.fit_seconds, 3),
                    predict_seconds=round(timing.predict_seconds, 3),
                    n_fits=timing.n_fits,
                    n_predicts=timing.n_predicts,
                )
                write_parquet(frame_path, result.raw)
                write_json(meta_path, meta)
                ctx.add_output(record, frame_path)
                done.append(unit)
                print(f"forecasts: {unit} {len(result.raw)} rows in {wall:.1f}s")
        record.summary = {"units_done": done, "device": resolved_device}


def expected_units(ctx: RunContext) -> list[tuple[str, str]]:
    return [(t, m.label) for t in ctx.config.tenancy.tenants for m in ctx.config.models]


def collect_units(ctx: RunContext) -> tuple[dict[tuple[str, str], pd.DataFrame], dict[tuple[str, str], str]]:
    """Every completed raw unit under the current config, and the missing/unavailable ones with a reason."""
    frames: dict[tuple[str, str], pd.DataFrame] = {}
    missing: dict[tuple[str, str], str] = {}
    for tenant, label in expected_units(ctx):
        meta = unit_status(ctx, tenant, label)
        if meta is None:
            missing[(tenant, label)] = "not run"
        elif meta.get("status") != "complete":
            missing[(tenant, label)] = str(meta.get("reason", meta.get("status")))
        else:
            frames[(tenant, label)] = pd.read_parquet(unit_paths(ctx, tenant, label)[0])
    return frames, missing


def forecast_timings(ctx: RunContext) -> pd.DataFrame:
    """One row per completed unit with its timing sidecar (used by the report and the runtime estimate)."""
    rows = []
    for tenant, label in expected_units(ctx):
        meta = unit_status(ctx, tenant, label)
        if meta is not None and meta.get("status") == "complete":
            rows.append(
                {
                    k: meta.get(k)
                    for k in (
                        "tenant",
                        "model",
                        "n_skus",
                        "n_origins",
                        "rows",
                        "fit_seconds",
                        "predict_seconds",
                        "n_fits",
                        "n_predicts",
                        "wall_seconds",
                    )
                }
            )
    return pd.DataFrame(rows)
