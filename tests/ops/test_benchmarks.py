"""Benchmark plumbing (benchmarks/common.py) that runs without a database."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def common(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(REPO))
    module = importlib.import_module("benchmarks.common")
    # The environment capture connects to PostgreSQL and docker; it is not what these tests are about.
    monkeypatch.setattr(module, "environment", lambda config: {"captured": "stub"})
    return module


def test_results_can_be_written_outside_the_repository(
    common: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The documented override of the results directory may be an absolute path; writing there used to
    # raise after the file was written, which stopped `make bench` before the remaining benchmarks.
    target = tmp_path / "bench-results"
    monkeypatch.setenv("STOCKWRIGHT_BENCH_DATE", str(target))
    recorder = common.Recorder("probe", {"load_gate": {"max_load_1m": 1e9, "retries": 0, "wait_seconds": 0}})
    with recorder.measure("step", sample_rss=False, size=1) as record:
        record["result"] = {"ok": True}

    path = recorder.write(label="after")

    assert path == target / "probe-after.json"
    payload: dict[str, Any] = json.loads(path.read_text())
    assert payload["benchmark"] == "probe"
    assert payload["label"] == "after"
    assert payload["environment"] == {"captured": "stub"}
    assert [m["step"] for m in payload["measurements"]] == ["step"]
    assert payload["measurements"][0]["result"] == {"ok": True}
