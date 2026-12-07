"""Kaggle packaging: bundle and kernel build, metadata, privacy, secrets, kernel scripts, merge, push plan.

Nothing here talks to Kaggle: the build is offline (source-zip package, ``uv export --frozen``), the push is
planned with ``KAGGLE_USERNAME`` set, and the kernel runner's helpers run on temporary directories.
"""

from __future__ import annotations

import json
import py_compile
import shutil
import zipfile
from pathlib import Path

import build as kaggle_build
import common
import kernel_runner
import push
import pytest
from experiments.pipeline.config import load_config

REPO_ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(shutil.which("uv") is None, reason="uv is needed to export requirements")


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("kaggle-build")
    original = kaggle_build.BUILD_ROOT
    kaggle_build.BUILD_ROOT = root
    try:
        return kaggle_build.build(
            "build-test", profile="full", package_mode="source-zip", with_chronos=True, estimate_from=None
        )
    finally:
        kaggle_build.BUILD_ROOT = original


def _kernels(built: Path) -> dict[str, Path]:
    return {p.name: p for p in sorted((built / "kernels").iterdir())}


def test_build_layout(built: Path) -> None:
    assert sorted(_kernels(built)) == [
        "analysis",
        "forecasts-chronos",
        "forecasts-lightgbm-t0",
        "forecasts-lightgbm-t1",
        "forecasts-lightgbm-t2",
        "forecasts-local",
    ]
    dataset = built / "dataset"
    bundle = json.loads((dataset / "bundle.json").read_text())
    assert bundle["package"]["kind"] == "source-zip"
    for relative, digest in bundle["files"].items():
        assert kernel_runner.sha256_file(dataset / relative) == digest, relative
    assert (dataset / "code" / "experiments" / "run.py").is_file()
    assert (dataset / "code" / "experiments" / "config" / "full.json").is_file()
    assert not any("runs" in p.relative_to(dataset).parts for p in dataset.rglob("*"))
    assert not list(dataset.rglob("*.parquet"))
    assert not list(dataset.rglob("*.xlsx"))
    with zipfile.ZipFile(dataset / bundle["package"]["path"]) as zf:
        names = zf.namelist()
    assert "pyproject.toml" in names
    assert "src/stockwright/ml/gate.py" in names


def test_metadata_is_private_with_internet_and_gpu_only_for_chronos(built: Path) -> None:
    dataset_meta = json.loads((built / "dataset" / "dataset-metadata.template.json").read_text())
    assert dataset_meta["id"] == f"{common.USERNAME_PLACEHOLDER}/{common.DATASET_SLUG}"
    assert "isPrivate" not in dataset_meta or dataset_meta["isPrivate"] is True
    forecast_slugs = []
    for name, directory in _kernels(built).items():
        meta = json.loads((directory / "kernel-metadata.template.json").read_text())
        assert meta["is_private"] is True
        assert meta["enable_internet"] is True
        assert meta["enable_gpu"] is (name == "forecasts-chronos")
        assert ("machine_shape" in meta) is (name == "forecasts-chronos")
        assert meta["id"] == f"{common.USERNAME_PLACEHOLDER}/{common.KERNEL_PREFIX}{name}"
        assert meta["title"].lower().replace(" ", "-") == meta["id"].split("/")[1]
        assert meta["code_file"] == "kernel.py"
        assert meta["kernel_type"] == "script"
        assert meta["dataset_sources"] == [f"{common.USERNAME_PLACEHOLDER}/{common.DATASET_SLUG}"]
        if name != "analysis":
            forecast_slugs.append(meta["id"])
            assert meta["kernel_sources"] == []
    analysis = json.loads((_kernels(built)["analysis"] / "kernel-metadata.template.json").read_text())
    assert sorted(analysis["kernel_sources"]) == sorted(forecast_slugs)


def test_kernel_scripts_compile_and_carry_a_valid_spec(built: Path) -> None:
    config = load_config(REPO_ROOT / "experiments" / "config" / "full.json").config
    labels = {m.label for m in config.models}
    covered = set()
    for name, directory in _kernels(built).items():
        script = directory / "kernel.py"
        py_compile.compile(str(script), doraise=True)
        namespace: dict[str, object] = {}
        line = next(ln for ln in script.read_text().splitlines() if ln.startswith("SPEC_JSON = "))
        exec(line, namespace)  # noqa: S102 - evaluating the single string literal the build wrote
        spec = json.loads(str(namespace["SPEC_JSON"]))
        assert spec["kernel"] == name
        assert spec["run_id"] == "build-test"
        assert spec["python"] == "3.12"
        assert spec["config"] == "experiments/config/full.json"
        assert set(spec["models"]) <= labels
        assert spec["gpu"] is (name == "forecasts-chronos")
        covered |= {(m, t) for m in spec["models"] for t in (spec["tenants"] or ["T0", "T1", "T2"])}
        if spec["analysis"]:
            assert spec["stages"] == ["calibration", "scoring", "decisions", "gate", "ops", "report"]
    # Every configured model runs for every tenant in exactly the forecast kernels.
    assert covered == {(m, t) for m in labels for t in ("T0", "T1", "T2")}


def test_requirements_are_hash_pinned_and_torch_is_left_to_the_gpu_kernel(built: Path) -> None:
    cpu = (built / "dataset" / "requirements" / "cpu.txt").read_text()
    gpu = (built / "dataset" / "requirements" / "gpu.txt").read_text()
    for text in (cpu, gpu):
        entries = kaggle_build.split_requirements(text)
        assert entries
        unpinned = [e for e in entries if not ("==" in e[0] and any("--hash=sha256:" in ln for ln in e))]
        assert unpinned == [], unpinned[:5]
        names = {kaggle_build.package_name(e) for e in entries}
        assert {"numpy", "lightgbm", "statsforecast", "matplotlib", "openpyxl"} <= names
        assert "torch" not in names
        assert not any(n.startswith("nvidia-") for n in names)
        assert "stockwright" not in names
    assert "chronos-forecasting==" in gpu
    assert "chronos-forecasting" not in cpu
    bundle = json.loads((built / "dataset" / "bundle.json").read_text())
    assert bundle["torch_version"]


@pytest.mark.parametrize("variable", ["UV_LOCKED", "UV_FROZEN"])
def test_export_ignores_a_global_uv_lock_mode(variable: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # CI sets UV_LOCKED=1 for every step; uv rejects it together with the ``--frozen`` the export passes.
    monkeypatch.setenv(variable, "1")
    entries = kaggle_build.split_requirements(kaggle_build.export_requirements(tsfm=False))
    assert "numpy" in {kaggle_build.package_name(e) for e in entries}


def test_the_build_holds_no_secret_or_local_path(built: Path, tmp_path: Path) -> None:
    assert kaggle_build.scan_for_secrets(built) == []
    planted = tmp_path / "leak"
    planted.mkdir()
    planted_key = "0123456789abcdef0123456789abcdef"  # gitleaks:allow - synthetic planted credential
    (planted / "a.json").write_text(json.dumps({"username": "someone", "key": planted_key}))
    (planted / "b.py").write_text("path = '/Users/someone/project'\n")
    (planted / "kaggle.json").write_text("{}")
    findings = kaggle_build.scan_for_secrets(planted)
    assert len(findings) == 3


def test_push_plan_renders_metadata_without_publishing(
    built: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(push, "build_dir", lambda run_id: built)
    staging = tmp_path / "staging"
    forecasts = push.plan_commands("build-test", "example-user", "forecasts", staging)
    analysis = push.plan_commands("build-test", "example-user", "analysis", staging)
    assert forecasts[0][:2] == ["@dataset", f"example-user/{common.DATASET_SLUG}"]
    pushed = list(forecasts[1:])
    assert len(pushed) == 5
    assert len(analysis) == 1
    for command in [*pushed, *analysis]:
        assert command[:3] == ["kaggle", "kernels", "push"]
        assert "--public" not in command
        assert "-u" not in command
        meta = json.loads((Path(command[-1]) / "kernel-metadata.json").read_text())
        assert meta["id"].startswith("example-user/")
        assert meta["is_private"] is True
        assert common.USERNAME_PLACEHOLDER not in json.dumps(meta)
    dataset_meta = json.loads((staging / "dataset" / "dataset-metadata.json").read_text())
    assert dataset_meta["id"] == f"example-user/{common.DATASET_SLUG}"
    assert not (staging / "dataset" / "dataset-metadata.template.json").exists()
    source = (REPO_ROOT / "kaggle" / "push.py").read_text()
    assert "--public" not in source.replace("``--public`` is never passed", "")


def test_username_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    assert common.resolve_username({"KAGGLE_USERNAME": "example-user"}) == "example-user"
    monkeypatch.setattr(common.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit):
        common.resolve_username({})
    with pytest.raises(ValueError, match="user name"):
        common.render({"id": "${KAGGLE_USERNAME}/x"}, "bad name/../")


# ----------------------------------------------------------------------------------------- kernel runner


def test_template_refuses_to_run() -> None:
    with pytest.raises(SystemExit, match="template"):
        kernel_runner.main()


def test_merge_run_tree(tmp_path: Path) -> None:
    a, b, target = tmp_path / "a", tmp_path / "b", tmp_path / "target"
    for root, kernel in ((a, "ka"), (b, "kb")):
        (root / "stages").mkdir(parents=True)
        (root / "prepare").mkdir()
        (root / "stages" / "prepare.json").write_text(json.dumps({"kernel": kernel}))
        (root / "prepare" / "demand.parquet").write_bytes(b"PAR1same")
        (root / "manifest.json").write_text(kernel)
    (a / "run.json").write_text(json.dumps({"config_hash": "abc", "created_at": "t1"}))
    (b / "run.json").write_text(json.dumps({"config_hash": "abc", "created_at": "t2"}))
    (b / "prepare" / "summary.json").write_text("{}")
    (b / "forecasts").mkdir()
    (b / "forecasts" / "unit.json").write_text("b")
    (a / "forecasts").mkdir()
    (a / "forecasts" / "unit.json").write_text("a")
    assert kernel_runner.merge_run_tree(a, target, "ka") == []
    conflicts = kernel_runner.merge_run_tree(b, target, "kb")
    assert conflicts == [{"file": "forecasts/unit.json", "kept": "first", "ignored_from": "kb"}]
    assert (target / "stages" / "prepare--from-kb.json").exists()
    assert (target / "prepare" / "summary.json").exists()
    assert not (target / "manifest.json").exists()
    assert (target / "forecasts" / "unit.json").read_text() == "a"
    assert json.loads((target / "run.json").read_text())["created_at"] == "t1"
    other = tmp_path / "other"
    (other).mkdir()
    (other / "run.json").write_text(json.dumps({"config_hash": "zzz"}))
    assert kernel_runner.merge_run_tree(other, target, "kc") == [
        {"file": "run.json", "kept": "first", "ignored_from": "kc"}
    ]


def test_find_and_verify_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kernel_runner, "SCRATCH", tmp_path / "scratch")
    nested = tmp_path / "input" / "stockwright-experiments-bundle"
    (nested / "code").mkdir(parents=True)
    (nested / "code" / "x.py").write_text("print(1)\n")
    manifest = {"files": {"code/x.py": kernel_runner.sha256_file(nested / "code" / "x.py")}}
    (nested / "bundle.json").write_text(json.dumps(manifest))
    assert kernel_runner.find_bundle(tmp_path / "input") == nested
    kernel_runner.verify_bundle(nested, manifest)
    (nested / "code" / "x.py").write_text("print(2)\n")
    with pytest.raises(SystemExit, match="SHA-256"):
        kernel_runner.verify_bundle(nested, manifest)
    zipped = tmp_path / "zipped"
    zipped.mkdir()
    with zipfile.ZipFile(zipped / "bundle.zip", "w") as zf:
        zf.writestr("inner/bundle.json", "{}")
    assert kernel_runner.find_bundle(zipped).name == "inner"
    monkeypatch.setattr(kernel_runner, "SCRATCH", tmp_path / "fresh-scratch")
    with pytest.raises(SystemExit, match=r"bundle\.json not found"):
        kernel_runner.find_bundle(tmp_path / "empty")


def test_torch_index_follows_the_driver() -> None:
    indexes = [["cu130", 580], ["cu128", 570], ["cu126", 560]]
    assert kernel_runner.torch_indexes(None, indexes) == []
    assert kernel_runner.torch_indexes(575, indexes) == ["cu128", "cu126"]
    assert kernel_runner.torch_indexes(590, indexes) == ["cu130", "cu128", "cu126"]


def test_requirements_stay_plain_text_when_the_environment_forces_colour(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GitHub Actions forces colour; uv then wrapped every "# via" annotation in ANSI escapes."""
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    text = kaggle_build.export_requirements(tsfm=False)
    assert "\x1b" not in text
    entries = kaggle_build.split_requirements(text)
    assert entries
    assert [e for e in entries if not ("==" in e[0] and any("--hash=sha256:" in ln for ln in e))] == []
