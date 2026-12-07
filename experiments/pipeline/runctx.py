"""Run directory, manifests, provenance and deterministic random streams.

Layout of ``<runs_dir>/<run_id>/``::

    run.json                 config document, config hash, mode, creation time (written once)
    manifest.json            rebuilt after every stage: run.json + every stage record + merged deviations
    stages/<stage>[--<part>].json
                             one record per stage invocation: status, start/end, git commit, package
                             versions, host (CPU count, load, memory, GPU), peak RSS, inputs and outputs
                             with SHA-256, deviations found by that stage
    <stage>/...              stage outputs

A stage is complete when its record says ``complete`` and the record's config hash equals the run's. Records
of separate invocations (for example forecasts split over several Kaggle kernels) carry a ``part`` so that
merging the kernels' outputs never overwrites a record.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import platform
import resource
import shutil
import subprocess
import sys
import time
import zlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any, Final

import numpy as np
import pandas as pd

from experiments.pipeline.config import LoadedConfig, config_hash, parse_config
from experiments.pipeline.deviations import Deviation, config_deviations, library_deviations, merge

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
DEFAULT_RUNS_DIR: Final[Path] = REPO_ROOT / "experiments" / "runs"
STAGES: Final[tuple[str, ...]] = (
    "prepare",
    "forecasts",
    "calibration",
    "scoring",
    "decisions",
    "gate",
    "ops",
    "report",
)
PACKAGES: Final[tuple[str, ...]] = (
    "stockwright",
    "numpy",
    "pandas",
    "pyarrow",
    "scipy",
    "lightgbm",
    "statsforecast",
    "matplotlib",
    "openpyxl",
    "torch",
    "chronos-forecasting",
    "transformers",
)
_RUN_ID_CHARS: Final[frozenset[str]] = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-_.")


class RunError(RuntimeError):
    """A run cannot proceed: wrong config for the run id, missing upstream stage, refused operation."""


def validate_run_id(run_id: str) -> str:
    if not run_id or len(run_id) > 80 or not set(run_id) <= _RUN_ID_CHARS or run_id[0] in ".-_":
        raise RunError(f"run id {run_id!r} must be 1-80 lowercase letters, digits, '-', '_' or '.'")
    return run_id


def utc_now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, document: Any) -> None:
    """Write JSON atomically (temporary file in the same directory, then rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(json.dumps(document, indent=2, sort_keys=True, allow_nan=False, default=str) + "\n")
    tmp.replace(path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_parquet(path: Path, frame: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    frame.to_parquet(tmp, index=False)
    tmp.replace(path)


def json_safe(value: Any) -> Any:
    """Convert numpy/pandas scalars and non-finite floats into JSON-safe values (NaN/inf -> None)."""
    if isinstance(value, Mapping):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple | np.ndarray):
        return [json_safe(v) for v in (value.tolist() if isinstance(value, np.ndarray) else value)]
    if isinstance(value, np.bool_ | bool | np.integer):
        return value.item() if isinstance(value, np.generic) else value
    if isinstance(value, np.floating | float):
        f = float(value)
        return f if np.isfinite(f) else None
    return value.isoformat() if isinstance(value, pd.Timestamp) else value


# ------------------------------------------------------------------------------------------------ provenance


def git_info() -> dict[str, Any]:
    """Commit and dirtiness: from the environment (set by the Kaggle runner from the bundle) or ``git``."""
    commit = os.environ.get("STOCKWRIGHT_GIT_COMMIT")
    if commit:
        return {"commit": commit, "dirty": os.environ.get("STOCKWRIGHT_GIT_DIRTY") == "1", "source": "env"}
    git = shutil.which("git")
    if git is None or not (REPO_ROOT / ".git").exists():
        return {"commit": None, "dirty": None, "source": "unavailable"}
    try:
        head = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [git, "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        status = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [git, "-C", str(REPO_ROOT), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"commit": None, "dirty": None, "source": "unavailable"}
    if head.returncode != 0:
        return {"commit": None, "dirty": None, "source": "unavailable"}
    return {"commit": head.stdout.strip(), "dirty": bool(status.stdout.strip()), "source": "git"}


def package_versions() -> dict[str, str | None]:
    versions: dict[str, str | None] = {"python": platform.python_version()}
    for name in PACKAGES:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def _total_memory_bytes() -> int | None:
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except (ValueError, OSError, AttributeError):
        return None


def _gpus() -> list[str]:
    smi = shutil.which("nvidia-smi")
    if smi is None:
        return []
    try:
        out = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [smi, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


def load_average() -> list[float] | None:
    try:
        return [round(x, 2) for x in os.getloadavg()]
    except OSError:
        return None


def host_info() -> dict[str, Any]:
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or None,
        "cpu_count": os.cpu_count(),
        "memory_total_bytes": _total_memory_bytes(),
        "gpus": _gpus(),
        "kaggle": bool(os.environ.get("KAGGLE_KERNEL_RUN_TYPE")),
        "kaggle_kernel": os.environ.get("STOCKWRIGHT_KAGGLE_KERNEL"),
    }


def peak_rss_bytes(who: int = resource.RUSAGE_SELF) -> int:
    """Peak resident set size of this process (or its waited-for children); ru_maxrss is KiB on Linux."""
    peak = resource.getrusage(who).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)


def on_kaggle() -> bool:
    return bool(os.environ.get("KAGGLE_KERNEL_RUN_TYPE")) or Path("/kaggle/working").is_dir()


# --------------------------------------------------------------------------------------------------- context


@dataclass
class StageRecord:
    """Mutable record of one stage invocation, written to ``stages/`` when the stage ends."""

    stage: str
    part: str | None
    started_at: str
    params: dict[str, Any] = field(default_factory=dict)
    inputs: dict[str, str] = field(default_factory=dict)
    outputs: dict[str, str] = field(default_factory=dict)
    deviations: list[Deviation] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)

    def deviate(self, deviation: Deviation) -> None:
        self.deviations.append(
            Deviation(
                id=deviation.id,
                kind=deviation.kind,
                section=deviation.section,
                description=deviation.description,
                expected=json_safe(deviation.expected),
                observed=json_safe(deviation.observed),
                stage=self.stage,
            )
        )


class RunContext:
    """One run: its directory, config, manifest and random streams."""

    def __init__(self, runs_dir: Path, run_id: str, loaded: LoadedConfig) -> None:
        self.run_id = validate_run_id(run_id)
        self.root = runs_dir / run_id
        self.loaded = loaded
        self.config = loaded.config
        self._ensure_run_document()

    @classmethod
    def open(cls, run_dir: Path) -> RunContext:
        """Re-open an existing run from its ``run.json`` (the stored config document and its hash)."""
        path = run_dir / "run.json"
        if not path.exists():
            raise RunError(f"{run_dir} is not a run directory (no run.json)")
        document = read_json(path)["config"]
        loaded = LoadedConfig(
            document=document, config=parse_config(document), digest=config_hash(document), source="run.json"
        )
        return cls(run_dir.parent, run_dir.name, loaded)

    # ---------------------------------------------------------------------------------------- run document

    def _ensure_run_document(self) -> None:
        path = self.root / "run.json"
        if path.exists():
            existing = read_json(path)
            if existing.get("config_hash") != self.loaded.digest:
                raise RunError(
                    f"run {self.run_id!r} was created with config hash {existing.get('config_hash')}, the "
                    f"current config hashes to {self.loaded.digest}; use a new run id"
                )
            return
        self.root.mkdir(parents=True, exist_ok=True)
        write_json(
            path,
            {
                "run_id": self.run_id,
                "created_at": utc_now(),
                "mode": self.config.mode,
                "config_name": self.config.name,
                "config_source": self.loaded.source,
                "config_hash": self.loaded.digest,
                "config": self.loaded.document,
            },
        )

    # -------------------------------------------------------------------------------------------- paths/rng

    def stage_dir(self, stage: str) -> Path:
        path = self.root / stage
        path.mkdir(parents=True, exist_ok=True)
        return path

    def rng(self, *keys: str | int) -> np.random.Generator:
        """A generator seeded from constants.SEED and a stable key path (same keys -> same stream)."""
        spawn_key = tuple(zlib.crc32(str(k).encode()) for k in keys)
        return np.random.default_rng(np.random.SeedSequence(self.config.seed, spawn_key=spawn_key))

    def relpath(self, path: Path) -> str:
        return str(path.resolve().relative_to(self.root.resolve()))

    # ------------------------------------------------------------------------------------------ stage state

    def records(self, stage: str | None = None) -> list[dict[str, Any]]:
        directory = self.root / "stages"
        if not directory.is_dir():
            return []
        found = []
        for path in sorted(directory.glob("*.json")):
            record = read_json(path)
            if stage is None or record.get("stage") == stage:
                found.append(record)
        return found

    def is_complete(self, stage: str) -> bool:
        return any(
            r.get("status") == "complete" and r.get("config_hash") == self.loaded.digest
            for r in self.records(stage)
        )

    def require(self, *stages: str) -> None:
        missing = [s for s in stages if not self.is_complete(s)]
        if missing:
            raise RunError(f"run {self.run_id!r} needs the completed stage(s) {missing} first")

    @contextlib.contextmanager
    def stage(
        self, stage: str, *, part: str | None = None, params: Mapping[str, Any] | None = None
    ) -> Iterator[StageRecord]:
        """Run a stage body, then write its record (``complete`` or ``failed``) and rebuild the manifest."""
        record = StageRecord(stage=stage, part=part, started_at=utc_now(), params=dict(params or {}))
        load_start = load_average()
        start = time.perf_counter()
        status, error = "complete", None
        try:
            yield record
        except BaseException as exc:
            status, error = "failed", f"{type(exc).__name__}: {exc}"
            raise
        finally:
            name = stage if part is None else f"{stage}--{part}"
            write_json(
                self.root / "stages" / f"{name}.json",
                json_safe(
                    {
                        "stage": stage,
                        "part": part,
                        "status": status,
                        "error": error,
                        "config_hash": self.loaded.digest,
                        "started_at": record.started_at,
                        "finished_at": utc_now(),
                        "wall_seconds": round(time.perf_counter() - start, 3),
                        "git": git_info(),
                        "packages": package_versions(),
                        "host": {
                            **host_info(),
                            "load_average_start": load_start,
                            "load_average_end": load_average(),
                            "peak_rss_bytes": peak_rss_bytes(),
                        },
                        "params": record.params,
                        "inputs": record.inputs,
                        "outputs": record.outputs,
                        "summary": record.summary,
                        "deviations": [d.to_dict() for d in record.deviations],
                    }
                ),
            )
            self.rebuild_manifest()

    def add_output(self, record: StageRecord, path: Path) -> None:
        record.outputs[self.relpath(path)] = sha256_file(path)

    def add_input(self, record: StageRecord, path: Path, *, external: bool = False) -> None:
        key = str(path.name) if external else self.relpath(path)
        record.inputs[key] = sha256_file(path)

    # ------------------------------------------------------------------------------------------- manifest

    def rebuild_manifest(self) -> dict[str, Any]:
        """Merge run.json and every stage record into manifest.json (idempotent, order-independent)."""
        run = read_json(self.root / "run.json")
        records = self.records()
        deviations = [*library_deviations(), *config_deviations(run["config"])]
        for r in records:
            deviations.extend(Deviation.from_dict(d) for d in r.get("deviations", []))
        stages: dict[str, list[dict[str, Any]]] = {}
        for r in records:
            stages.setdefault(r["stage"], []).append(
                {
                    "part": r.get("part"),
                    "status": r.get("status"),
                    "config_hash": r.get("config_hash"),
                    "started_at": r.get("started_at"),
                    "finished_at": r.get("finished_at"),
                    "wall_seconds": r.get("wall_seconds"),
                    "git_commit": (r.get("git") or {}).get("commit"),
                    "host": r.get("host"),
                }
            )
        data = [r.get("inputs", {}) for r in records if r.get("stage") == "prepare"]
        manifest = {
            "run_id": run["run_id"],
            "created_at": run["created_at"],
            "mode": run["mode"],
            "config_name": run["config_name"],
            "config_source": run["config_source"],
            "config_hash": run["config_hash"],
            "data_sha256": data[-1] if data else {},
            "stages": stages,
            "deviations": [d.to_dict() for d in merge(deviations)],
            "config": run["config"],
        }
        write_json(self.root / "manifest.json", manifest)
        return manifest
