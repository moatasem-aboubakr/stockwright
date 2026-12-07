"""Benchmark plumbing (benchmarks/common.py) that runs without a database."""

from __future__ import annotations

import importlib
import json
import subprocess
import uuid
from pathlib import Path
from types import ModuleType, SimpleNamespace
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


def _linux_run(calls: list[list[str]]) -> Any:
    """A stand-in for subprocess.run on a slim Linux image: there is no /usr/bin/time (python:3.12-slim),
    and where one exists (GNU, busybox) it rejects the BSD-only ``-l`` flag. Other commands succeed as a
    jobs child would, printing its JSON summary last."""

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        if command[0] == "/usr/bin/time":
            raise FileNotFoundError(2, "No such file or directory", "/usr/bin/time")
        if Path(command[0]).name == "time" and "-l" in command:
            return subprocess.CompletedProcess(command, 1, "", "time: invalid option -- 'l'\n")
        child = json.dumps({"job_s": 1.5, "max_rss_mb": 321.0, "result": {"skus": 3}})
        return subprocess.CompletedProcess(command, 0, f"log line\n{child}\n", "")

    return run


def test_job_benchmark_does_not_need_bsd_time(monkeypatch: pytest.MonkeyPatch) -> None:
    # `make bench` aborted at benchmarks.jobs on Linux: every job ran under the BSD-only `/usr/bin/time -l`.
    monkeypatch.syspath_prepend(str(REPO))
    jobs = importlib.import_module("benchmarks.jobs")
    calls: list[list[str]] = []
    monkeypatch.setattr(jobs.sys, "platform", "linux")
    monkeypatch.setattr(jobs.subprocess, "run", _linux_run(calls))

    payload = jobs.timed_child({}, "forecast", uuid.uuid4(), None)

    assert payload["job_s"] == 1.5
    assert payload["max_rss_mb"] == 321.0
    assert payload["result"] == {"skus": 3}
    assert payload["process_wall_s"] >= 0
    assert calls[0][0] == "/bin/sh"


@pytest.mark.parametrize(("platform", "ru_maxrss"), [("darwin", 300 * 2**20), ("linux", 300 * 2**10)])
def test_child_peak_rss_units(monkeypatch: pytest.MonkeyPatch, platform: str, ru_maxrss: int) -> None:
    # ru_maxrss is bytes on macOS and KiB on Linux; both are reported in MiB.
    monkeypatch.syspath_prepend(str(REPO))
    jobs = importlib.import_module("benchmarks.jobs")
    monkeypatch.setattr(jobs.sys, "platform", platform)
    monkeypatch.setattr(jobs.resource, "getrusage", lambda who: SimpleNamespace(ru_maxrss=ru_maxrss))

    assert jobs.peak_rss_mb() == 300.0
