"""Config, run manifest, deviations, guards and the building blocks of the stages (fast, synthetic only)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from experiments.pipeline.config import (
    FULL_CONFIG,
    SMOKE_CONFIG,
    ConfigError,
    load_config,
    load_document,
    parse_config,
    split_origins,
)
from experiments.pipeline.deviations import (
    Deviation,
    config_deviations,
    library_deviations,
    merge,
    not_a_result,
)
from experiments.pipeline.ops import FAULTS, as_upload, inject
from experiments.pipeline.prepare import run_prepare, subset_skus, tenant_of
from experiments.pipeline.publish import CURATED, publish
from experiments.pipeline.report import _section_h4, run_report
from experiments.pipeline.runctx import (
    STAGES,
    LoadedConfig,
    RunContext,
    RunError,
    json_safe,
    validate_run_id,
    write_json,
    write_parquet,
)
from experiments.pipeline.synthetic import make_raw_order_lines
from experiments.run import main

from stockwright.ml.constants import SEED
from stockwright.ml.data.cleaning import clean_online_retail
from stockwright.ml.data.contracts import validate_order_lines

# ------------------------------------------------------------------------------------------------- config


def test_full_config_matches_the_preregistration() -> None:
    config = load_config(FULL_CONFIG).config
    cal = config.calendar
    assert (cal.n_origins, cal.warmup, cal.development, cal.confirmation, cal.horizon) == (24, 8, 12, 4, 8)
    assert str(cal.origins[0].date()) == "2011-04-25"
    assert str(cal.origins[-1].date()) == "2011-10-03"
    assert [str(o.date()) for o in cal.origins_in("confirmation")] == [
        "2011-09-12",
        "2011-09-19",
        "2011-09-26",
        "2011-10-03",
    ]
    assert config.seed == SEED
    assert [m.label for m in config.ladder] == [
        "naive",
        "seasonal_naive",
        "moving_average",
        "croston_sba",
        "tsb",
        "ets",
        "lightgbm",
        "chronos2",
        "chronos_bolt_small",
    ]
    assert config.decisions.service_levels == (0.5, 0.7, 0.8, 0.9, 0.95, 0.98)
    assert config.decisions.merchant_cover_weeks == (2, 3, 4, 6, 8)
    assert (config.gate.block, config.gate.n_boot, config.gate.n_replays) == (3, 5000, 500)
    assert config.scoring.n_bootstrap == 10_000
    assert config.decisions.n_paths == 1000
    lead = {p.tenant: (p.lead_time_mean_weeks, p.lead_time_cv) for p in config.tenancy.profiles}
    assert lead == {"T0": (1.5, 0.3), "T1": (2.5, 0.4), "T2": (4.0, 0.5)}


def test_smoke_config_extends_full_and_hashes_differently() -> None:
    full, smoke = load_config(FULL_CONFIG), load_config(SMOKE_CONFIG)
    assert smoke.config.mode == "smoke"
    assert smoke.config.sku_filter.max_skus == 20
    assert smoke.config.tenancy == full.config.tenancy  # inherited unchanged
    assert smoke.digest != full.digest
    assert load_config(SMOKE_CONFIG).digest == smoke.digest  # stable


def test_overrides_address_models_by_label_and_change_the_hash() -> None:
    base = load_config(SMOKE_CONFIG)
    changed = load_config(SMOKE_CONFIG, overrides=["models.lightgbm.params.n_estimators=50"])
    assert changed.config.model("lightgbm").params["n_estimators"] == 50
    assert changed.digest != base.digest
    with pytest.raises(ConfigError, match="unknown key"):
        load_config(SMOKE_CONFIG, overrides=["scoring.no_such_key.x=1"])
    with pytest.raises(ConfigError, match="no unique list element"):
        load_config(SMOKE_CONFIG, overrides=["models.prophet.params.x=1"])
    with pytest.raises(ConfigError, match=r"key\.path=value"):
        load_config(SMOKE_CONFIG, overrides=["no-equals-sign"])


@pytest.mark.parametrize(("n", "expected"), [(3, (1, 1, 1)), (6, (2, 3, 1)), (24, (8, 12, 4))])
def test_split_origins_keeps_the_preregistered_ratio(n: int, expected: tuple[int, int, int]) -> None:
    split = split_origins(n)
    assert (split["warmup"], split["development"], split["confirmation"]) == expected
    assert sum(split.values()) == n


def test_invalid_configs_are_rejected(tmp_path: Path) -> None:
    document = load_document(SMOKE_CONFIG)
    with pytest.raises(ConfigError, match="seed"):
        parse_config({**document, "seed": 1})
    with pytest.raises(ConfigError, match="at least three"):
        split_origins(2)
    broken = json.loads(json.dumps(document))
    broken["gate"]["arm_b"] = "missing_model"
    with pytest.raises(ConfigError, match="arm_b"):
        parse_config(broken)
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps({"extends": "b.json"}))
    b.write_text(json.dumps({"extends": "a.json"}))
    with pytest.raises(ConfigError, match="cycle"):
        load_document(a)


# ------------------------------------------------------------------------------------------- run context


def test_stage_records_success_and_failure(tmp_path: Path) -> None:
    ctx = RunContext(tmp_path, "unit-run", load_config(SMOKE_CONFIG))
    with ctx.stage("prepare") as record:
        record.summary = {"value": np.float64(1.5), "missing": float("nan")}
    with pytest.raises(ValueError, match="boom"), ctx.stage("forecasts", part="lightgbm-T0"):
        raise ValueError("boom")
    ok = json.loads((tmp_path / "unit-run" / "stages" / "prepare.json").read_text())
    failed = json.loads((tmp_path / "unit-run" / "stages" / "forecasts--lightgbm-T0.json").read_text())
    assert ok["status"] == "complete"
    assert ok["summary"] == {"value": 1.5, "missing": None}
    assert failed["status"] == "failed"
    assert failed["error"] == "ValueError: boom"
    assert ctx.is_complete("prepare")
    assert not ctx.is_complete("forecasts")
    with pytest.raises(RunError, match="forecasts"):
        ctx.require("prepare", "forecasts")
    manifest = json.loads((tmp_path / "unit-run" / "manifest.json").read_text())
    assert manifest["config_hash"] == ctx.loaded.digest
    assert {r["status"] for r in manifest["stages"]["forecasts"]} == {"failed"}
    assert {d.id for d in library_deviations()} <= {d["id"] for d in manifest["deviations"]}


def test_reopening_a_run_with_another_config_is_refused(tmp_path: Path) -> None:
    RunContext(tmp_path, "r1", load_config(SMOKE_CONFIG))
    with pytest.raises(RunError, match="new run id"):
        RunContext(tmp_path, "r1", load_config(SMOKE_CONFIG, overrides=["gate.n_replays=21"]))
    reopened = RunContext.open(tmp_path / "r1")
    assert reopened.loaded.digest == load_config(SMOKE_CONFIG).digest


@pytest.mark.parametrize("run_id", ["", "Upper", "a/b", "../x", "-x", "x" * 81])
def test_run_ids_are_validated(run_id: str) -> None:
    with pytest.raises(RunError):
        validate_run_id(run_id)


def test_random_streams_are_keyed_and_reproducible(tmp_path: Path) -> None:
    ctx = RunContext(tmp_path, "rng", load_config(SMOKE_CONFIG))
    assert ctx.rng("paths", "T0").random() == ctx.rng("paths", "T0").random()
    assert ctx.rng("paths", "T0").random() != ctx.rng("paths", "T1").random()


def test_json_safe_handles_numpy_and_non_finite_values() -> None:
    value = {"a": np.int64(3), "b": [np.float32(0.5), float("inf")], "c": np.bool_(True), "d": np.arange(2)}
    assert json_safe(value) == {"a": 3, "b": [0.5, None], "c": True, "d": [0, 1]}


def test_deviations_validate_and_deduplicate() -> None:
    with pytest.raises(ValueError, match="kind"):
        Deviation(id="x", kind="typo", section="1", description="d")  # type: ignore[arg-type]
    first = Deviation(id="x", kind="data", section="2.2", description="old")
    last = Deviation(id="x", kind="data", section="2.2", description="new")
    assert [d.description for d in merge([first, last])] == ["new"]
    assert Deviation.from_dict(last.to_dict()) == last


def test_full_runs_are_refused_off_kaggle(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["prepare", "--run-id", "x", "--runs-dir", str(tmp_path), "--synthetic"]) == 2
    assert "meant for Kaggle" in capsys.readouterr().err
    assert not (tmp_path / "x").exists()


# -------------------------------------------------------------------------------------- prepare + inputs


def test_prepare_on_a_real_style_input_records_data_deviations(tmp_path: Path) -> None:
    """A non-synthetic input is compared with the frozen counts; mismatches become ``data`` deviations."""
    source = tmp_path / "order_lines.parquet"
    write_parquet(source, make_raw_order_lines())
    ctx = RunContext(tmp_path / "runs", "prep", load_config(SMOKE_CONFIG))
    run_prepare(ctx, input_path=source, synthetic=False)
    manifest = json.loads((ctx.root / "manifest.json").read_text())
    deviations = {d["id"]: d for d in manifest["deviations"]}
    assert deviations["sku_filter_count"]["expected"] == 2775
    assert deviations["sku_filter_count"]["observed"] == 22
    assert deviations["sku_filter_count"]["kind"] == "data"
    assert "sku_class_counts" in deviations
    assert "panel_calendar" not in deviations
    assert manifest["data_sha256"] == {source.name: hashlib.sha256(source.read_bytes()).hexdigest()}
    skus = pd.read_parquet(ctx.root / "prepare" / "skus.parquet")
    assert len(skus) == 20
    assert np.allclose(skus["unit_cost"], 0.6 * skus["unit_price"])
    assert (skus["tenant"] == skus["sku"].map(tenant_of)).all()


def test_prepare_needs_exactly_one_input(tmp_path: Path) -> None:
    ctx = RunContext(tmp_path, "p", load_config(SMOKE_CONFIG))
    with pytest.raises(RunError, match="exactly one"):
        run_prepare(ctx, input_path=None, synthetic=False)
    with pytest.raises(RunError, match="does not exist"):
        run_prepare(ctx, input_path=tmp_path / "missing.parquet", synthetic=False)


def test_tenancy_and_subset_rules() -> None:
    sku = "85123A"
    assert tenant_of(sku) == f"T{int(hashlib.sha256(sku.encode()).hexdigest()[:8], 16) % 3}"
    skus = [f"{20000 + i}" for i in range(50)]
    assert subset_skus(skus, 10) == subset_skus(list(reversed(skus)), 10)
    assert len(subset_skus(skus, 10)) == 10
    assert subset_skus(skus, None) == sorted(skus)


def test_synthetic_fixture_is_deterministic_and_exercises_cleaning() -> None:
    raw = make_raw_order_lines()
    pd.testing.assert_frame_equal(raw, make_raw_order_lines())
    _, report = clean_online_retail(raw)
    removed = dict(report.rows)
    assert all(removed[rule] > 0 for rule in removed)
    assert report.matched_cancellations > 0
    assert report.unmatched_cancellations > 0
    assert [str(w.date()) for w in report.closed_weeks] == ["2009-12-28", "2010-12-27"]


# ----------------------------------------------------------------------------------------------- faults


@pytest.mark.parametrize("fault", FAULTS)
def test_each_injected_fault_is_caught(fault: str) -> None:
    lines, _ = clean_online_retail(make_raw_order_lines())
    history, window = lines.iloc[:2500], lines.iloc[2500:].reset_index(drop=True)
    from stockwright.ml.data.contracts import IngestReference  # noqa: PLC0415

    reference = IngestReference.from_order_lines(history)
    upload = as_upload(window)
    as_of = pd.Timestamp("2011-12-10")
    assert validate_order_lines(upload, reference=reference, as_of=as_of).quarantined.empty
    config = load_config(SMOKE_CONFIG).config
    faulty, injected, _ = inject(fault, upload, np.random.default_rng(0), config.ops, trial=0)
    result = validate_order_lines(faulty, reference=reference, as_of=as_of)
    if fault == "schema_drift":
        assert result.rejected
        assert injected.size == 0
    else:
        assert injected.size > 0
        assert {int(i) for i in injected} <= set(result.quarantined["row_number"] - 1)


# ---------------------------------------------------------------------------------------------- publish


def _fake_complete_full_run(
    tmp_path: Path, loaded: LoadedConfig | None = None, prepare_deviation: Deviation | None = None
) -> RunContext:
    """A full-mode run whose stage records are complete and curated files exist (publish plumbing only)."""
    ctx = RunContext(tmp_path / "runs", "full-unit", loaded or load_config(FULL_CONFIG))
    for relative in CURATED:
        path = ctx.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text("{}\n" if relative.endswith(".json") else "# report\n")
    for stage in STAGES:
        with ctx.stage(stage) as record:
            if stage == "prepare" and prepare_deviation is not None:
                record.deviate(prepare_deviation)
    return ctx


def test_publish_copies_a_curated_report_of_a_complete_full_run(tmp_path: Path) -> None:
    ctx = _fake_complete_full_run(tmp_path)
    target = publish(ctx, tmp_path / "results")
    published = json.loads((target / "PUBLISHED.json").read_text())
    assert published["config_hash"] == ctx.loaded.digest
    assert (target / "README.md").exists()
    assert (target / "gate__h4.json").exists()
    with pytest.raises(RunError, match="exists"):
        publish(ctx, tmp_path / "results")
    assert publish(ctx, tmp_path / "results", overwrite=True) == target


def test_publish_refuses_incomplete_runs(tmp_path: Path) -> None:
    ctx = RunContext(tmp_path / "runs", "partial", load_config(FULL_CONFIG))
    with ctx.stage("prepare"):
        pass
    with pytest.raises(RunError, match="have not completed"):
        publish(ctx, tmp_path / "results")


@pytest.mark.parametrize(
    ("loaded", "deviation", "expected_id"),
    [
        (lambda: load_config(FULL_CONFIG, n_origins=12), None, "protocol_override"),
        (lambda: load_config(FULL_CONFIG, max_skus=30), None, "protocol_override"),
        (
            lambda: load_config(FULL_CONFIG, overrides=["models.lightgbm.params.n_estimators=50"]),
            None,
            "protocol_override",
        ),
        (
            lambda: load_config(FULL_CONFIG),
            Deviation(id="synthetic_input", kind="synthetic_input", section="2", description="fixture"),
            "synthetic_input",
        ),
        (
            lambda: load_config(FULL_CONFIG),
            Deviation(id="smoke_sku_subset", kind="smoke_mode", section="2.2", description="subset"),
            "smoke_sku_subset",
        ),
    ],
    ids=["origins", "max-skus", "set", "synthetic", "sku-subset"],
)
def test_publish_refuses_full_mode_runs_that_are_not_the_preregistered_protocol(
    tmp_path: Path, loaded: object, deviation: Deviation | None, expected_id: str
) -> None:
    """A run labelled ``full`` but shortened, overridden or fed synthetic data must never become a result."""
    assert callable(loaded)
    ctx = _fake_complete_full_run(tmp_path, loaded(), deviation)
    with pytest.raises(RunError, match=expected_id):
        publish(ctx, tmp_path / "results")
    assert not (tmp_path / "results").exists()


def test_config_deviations_mark_overrides_smoke_runs_and_lightgbm_threads() -> None:
    full = config_deviations(load_config(FULL_CONFIG).document)
    by_id = {d.id: d for d in full}
    assert "protocol_override" not in by_id
    assert by_id["lightgbm_num_threads"].kind == "parameter_note"
    assert by_id["lightgbm_num_threads"].observed == {"lightgbm": 4, "lightgbm_seed2": 4}

    changed = config_deviations(
        load_config(
            FULL_CONFIG, n_origins=12, overrides=["models.lightgbm.params.n_estimators=50", "name=renamed"]
        ).document
    )
    override = next(d for d in changed if d.id == "protocol_override")
    assert override.kind == "protocol_override"
    assert override.expected["calendar.n_origins"] == 24
    assert override.observed["calendar.n_origins"] == 12
    assert override.observed["models.lightgbm.params.n_estimators"] == 50
    assert override.expected["models.lightgbm.params.n_estimators"] is None
    assert "name" not in override.observed  # renaming the config is not a protocol change

    smoke = {d.id: d for d in config_deviations(load_config(SMOKE_CONFIG).document)}
    assert smoke["smoke_run"].kind == "smoke_mode"
    assert "protocol_override" not in smoke  # smoke runs are already marked and refused as smoke
    assert "lightgbm_num_threads" not in smoke  # the smoke config trains single-threaded


def test_copula_autocorrelation_shrinkage_is_a_listed_deviation(tmp_path: Path) -> None:
    # Frozen §7 uses the SKU's plain lag-1 autocorrelation; the shrinkage in the frozen full config departs
    # from it (PREREGISTRATION D7, closed by D13), so the manifest and the report must list it.
    manifest = RunContext(tmp_path, "plain", load_config(FULL_CONFIG)).rebuild_manifest()
    listed = {d["id"]: d for d in manifest["deviations"]}
    assert listed["copula_autocorrelation_shrinkage"]["kind"] == "method"
    assert "k / (k + 10)" in listed["copula_autocorrelation_shrinkage"]["description"]
    assert not_a_result(manifest["deviations"]) == []

    plain = config_deviations(
        load_config(FULL_CONFIG, overrides=["decisions.autocorrelation_shrinkage=0"]).document
    )
    assert "copula_autocorrelation_shrinkage" not in {d.id for d in plain}


def test_manifest_of_an_overridden_full_run_lists_the_override(tmp_path: Path) -> None:
    ctx = RunContext(tmp_path, "short", load_config(FULL_CONFIG, n_origins=12))
    manifest = ctx.rebuild_manifest()
    assert not_a_result(manifest["deviations"]) == ["protocol_override"]
    plain = RunContext(tmp_path, "plain", load_config(FULL_CONFIG)).rebuild_manifest()
    assert not_a_result(plain["deviations"]) == []


def test_report_of_an_overridden_full_run_carries_a_banner(tmp_path: Path) -> None:
    ctx = RunContext(tmp_path, "short", load_config(FULL_CONFIG, n_origins=12))
    report = run_report(ctx).read_text()
    assert "Not the pre-registered experiment" in report
    assert "`protocol_override`" in report
    plain = run_report(RunContext(tmp_path, "plain", load_config(FULL_CONFIG))).read_text()
    assert "Not the pre-registered experiment" not in plain


def test_h4_report_shows_the_two_sided_clopper_pearson_upper_end(tmp_path: Path) -> None:
    """PREREGISTRATION D8: the reported bound is the upper end of the two-sided 95 % interval."""
    ctx = RunContext(tmp_path, "h4", load_config(SMOKE_CONFIG))
    group = {
        "status": "ok",
        "n_origins": 16,
        "n_skus": 900,
        "aa": {"promotions": 12, "n_replays": 500, "ci95": [0.0124, 0.0417], "upper_one_sided_95": 0.0381},
        "power": [{"improvement": 0.05, "power": 0.5}, {"improvement": 0.1, "power": 0.9}],
        "lineage": {"status": "ok", "results": [{"rate": 0.03}]},
    }
    write_json(ctx.root / "gate" / "h4.json", {"groups": {"all": group}, "pass": True, "criterion": "c"})
    text = _section_h4(ctx)
    header = next(line for line in text.splitlines() if line.startswith("| group"))
    row = next(line for line in text.splitlines() if line.startswith("| all"))
    columns = [c.strip() for c in header.strip("|").split("|")]
    values = [c.strip() for c in row.strip("|").split("|")]
    assert values[columns.index("CP upper (two-sided 95%, D8)")] == "0.0417"
    assert values[columns.index("CP upper (one-sided 95%)")] == "0.0381"
