"""End-to-end smoke of the experiment pipeline on the synthetic fixture: outputs, determinism, resumption."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from experiments.pipeline.estimate import estimate, per_kernel
from experiments.pipeline.publish import publish
from experiments.pipeline.runctx import STAGES, RunContext, RunError
from experiments.run import main


def _json(path: Path) -> dict:
    return json.loads(path.read_text())


def test_every_stage_completes_and_writes_its_outputs(smoke_run: Path) -> None:
    manifest = _json(smoke_run / "manifest.json")
    assert manifest["mode"] == "smoke"
    for stage in STAGES:
        records = manifest["stages"][stage]
        assert records, stage
        assert all(r["status"] == "complete" for r in records), stage
        assert all(r["config_hash"] == manifest["config_hash"] for r in records)
    for relative in (
        "prepare/demand.parquet",
        "prepare/skus.parquet",
        "calibration/selection.json",
        "scoring/metrics.parquet",
        "scoring/per_sku.parquet",
        "scoring/h2.json",
        "scoring/h3.json",
        "decisions/h1.json",
        "decisions/frontier.parquet",
        "gate/h4.json",
        "ops/h5.json",
        "report/report.md",
        "report/figures/frontiers.png",
    ):
        assert (smoke_run / relative).is_file(), relative


def test_stage_records_carry_provenance(smoke_run: Path) -> None:
    record = _json(smoke_run / "stages" / "forecasts.json")
    assert record["git"]["source"] in ("git", "env", "unavailable")
    assert record["packages"]["numpy"]
    assert record["packages"]["python"]
    host = record["host"]
    assert host["cpu_count"] >= 1
    assert "load_average_start" in host
    assert "load_average_end" in host
    assert host["peak_rss_bytes"] > 0
    assert all(len(digest) == 64 for digest in record["outputs"].values())
    prepare = _json(smoke_run / "stages" / "prepare.json")
    assert list(prepare["inputs"]) == ["inputs/synthetic_order_lines.parquet"]


def test_smoke_deviations_and_banner(smoke_run: Path) -> None:
    ids = {d["id"] for d in _json(smoke_run / "manifest.json")["deviations"]}
    assert {
        "smoke_run",
        "synthetic_input",
        "smoke_sku_subset",
        "gate_studentised_block_bootstrap",
        "replay_timing",
    } <= ids
    # The synthetic input is never compared against the frozen real-data counts.
    assert "sku_filter_count" not in ids
    report = (smoke_run / "report" / "report.md").read_text()
    assert "Smoke run" in report
    assert "not experimental results" in report


def test_development_and_confirmation_are_kept_apart(smoke_run: Path) -> None:
    metrics = pd.read_parquet(smoke_run / "scoring" / "metrics.parquet")
    assert set(metrics["period"]) == {"development", "confirmation"}
    per_sku = pd.read_parquet(smoke_run / "scoring" / "per_sku.parquet")
    assert "warmup" not in set(per_sku["period"])
    champions = _json(smoke_run / "scoring" / "champions.json")
    # The champion is the lowest selection-window SQL among ladder models; the gate arm is never a candidate.
    chosen_from = champions["selection_sql_pooled"]
    assert "lightgbm_seed2" not in chosen_from
    assert champions["pooled_champion"] == min(chosen_from, key=chosen_from.get)


def test_choices_never_see_an_actual_that_the_confirmation_window_scores(smoke_run: Path) -> None:
    """Variant and champion are chosen on development rows whose target week is at or before the first
    confirmation origin; confirmation origins score only later weeks."""
    champions = _json(smoke_run / "scoring" / "champions.json")
    selection = _json(smoke_run / "calibration" / "selection.json")
    cutoff = pd.Timestamp(champions["selection_cutoff"])
    assert pd.Timestamp(selection["selection_cutoff"]) == cutoff
    metrics = pd.read_parquet(smoke_run / "scoring" / "metrics.parquet")
    assert "selection" not in set(metrics["period"])  # reported periods stay development/confirmation
    per_sku = pd.read_parquet(smoke_run / "scoring" / "per_sku.parquet")
    assert not per_sku.empty
    frames = [
        pd.read_parquet(path)
        for path in sorted((smoke_run / "calibration" / "calibrated").glob("*/*.parquet"))
    ]
    scored = pd.concat(frames, ignore_index=True)
    confirmation_origins = sorted(scored["origin"].unique())[-2:]  # smoke: 2 confirmation origins
    assert pd.Timestamp(confirmation_origins[0]) == cutoff
    confirmation_targets = scored.loc[scored["origin"].isin(confirmation_origins), "week"]
    assert (confirmation_targets > cutoff).all()


def test_hypothesis_documents(smoke_run: Path) -> None:
    h1 = _json(smoke_run / "decisions" / "h1.json")
    assert set(h1["tenants"]) == {"T0", "T1", "T2"}
    assert len(h1["replay_weeks"]) == 4  # smoke: 2 development + 2 confirmation weeks
    h4 = _json(smoke_run / "gate" / "h4.json")
    assert set(h4["groups"]) == {"T0", "T1", "T2", "all"}
    for group in h4["groups"].values():
        assert group["aa"]["n_replays"] == 20
        assert [p["improvement"] for p in group["power"]] == [0.05, 0.1]
        assert group["lineage"]["status"] == "ok"
    h5 = _json(smoke_run / "ops" / "h5.json")
    assert h5["ingest_faults"]["pass"] is True
    assert h5["weekly_cycle"]["peak_rss_bytes"] > 0
    assert h5["rollback"]["status"] == "not_evaluated_here"
    frontier = pd.read_parquet(smoke_run / "decisions" / "frontier.parquet")
    assert set(frontier["method"]) == {"policy", "merchant"}
    assert frontier["fill_rate"].between(0, 1).all()


def test_a_stage_recomputed_gives_identical_results(smoke_run: Path) -> None:
    before = (smoke_run / "scoring" / "h3.json").read_text()
    gate_before = (smoke_run / "gate" / "h4.json").read_text()
    runs = str(smoke_run.parent)
    assert main(["scoring", "--run-id", smoke_run.name, "--smoke", "--runs-dir", runs, "--force"]) == 0
    assert main(["gate", "--run-id", smoke_run.name, "--smoke", "--runs-dir", runs, "--force"]) == 0
    assert (smoke_run / "scoring" / "h3.json").read_text() == before
    assert (smoke_run / "gate" / "h4.json").read_text() == gate_before


def test_completed_units_are_resumed_not_recomputed(
    smoke_run: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    unit = smoke_run / "forecasts" / "raw" / "T0" / "naive.parquet"
    mtime = unit.stat().st_mtime_ns
    runs = str(smoke_run.parent)
    assert (
        main(["forecasts", "--run-id", smoke_run.name, "--smoke", "--runs-dir", runs, "--models", "naive"])
        == 0
    )
    assert unit.stat().st_mtime_ns == mtime
    assert "already done" in capsys.readouterr().out


def test_a_run_id_cannot_switch_config(smoke_run: Path, capsys: pytest.CaptureFixture[str]) -> None:
    runs = str(smoke_run.parent)
    argv = [
        "scoring",
        "--run-id",
        smoke_run.name,
        "--smoke",
        "--runs-dir",
        runs,
        "--set",
        "scoring.n_bootstrap=300",
    ]
    assert main(argv) == 2
    assert "use a new run id" in capsys.readouterr().err


def test_smoke_runs_are_never_published(smoke_run: Path, tmp_path: Path) -> None:
    with pytest.raises(RunError, match="smoke"):
        publish(RunContext.open(smoke_run), tmp_path)
    assert not any(tmp_path.iterdir())


def test_runtime_estimate_scales_the_measured_run(smoke_run: Path) -> None:
    result = estimate(RunContext.open(smoke_run))
    assert result["work"]["full_upper_bound"]["skus"] == 2739
    lightgbm = result["models"]["lightgbm"]
    assert lightgbm["measured_seconds"] > 0
    assert lightgbm["estimated_kaggle_seconds"] > lightgbm["measured_seconds"]
    assert result["models"]["chronos2"]["measured_seconds"] is None  # assumed, never measured here
    rows = per_kernel(result, [{"name": "k", "gpu": False, "models": ["naive"], "tenants": ["T0"]}])
    assert rows[0]["kernel"] == "k"
    assert rows[0]["estimated_hours"] > 0
