"""Kernel layout, slugs and Kaggle CLI helpers shared by build.py, push.py and pull.py.

The full protocol is split into kernels that each fit comfortably in Kaggle's limits (CPU sessions: 4 cores,
about 12 hours; GPU sessions: T4, about 12 hours, with a weekly GPU quota):

- ``forecasts-local``: prepare + the six local models (naive ... ets), all tenants;
- ``forecasts-lightgbm-t0/t1/t2``: prepare + LightGBM and its second-seed A/A arm, one tenant each;
- ``forecasts-chronos`` (GPU): prepare + Chronos-2 and Chronos-Bolt small, all tenants;
- ``analysis``: merges the five kernels' outputs (Kaggle kernel sources) and runs calibration, scoring,
  decisions, gate, ops and report.

The Kaggle user name is never stored: metadata files are written as templates with ``${KAGGLE_USERNAME}`` and
rendered at push time from ``KAGGLE_USERNAME`` or ``kaggle config view``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

KAGGLE_DIR: Final[Path] = Path(__file__).resolve().parent
REPO_ROOT: Final[Path] = KAGGLE_DIR.parent
BUILD_ROOT: Final[Path] = KAGGLE_DIR / "build"
USERNAME_PLACEHOLDER: Final[str] = "${KAGGLE_USERNAME}"
DATASET_SLUG: Final[str] = "stockwright-experiments-bundle"
KERNEL_PREFIX: Final[str] = "stockwright-exp-"
GPU_ACCELERATOR: Final[str] = "NvidiaTeslaT4"
LOCAL_MODELS: Final[tuple[str, ...]] = (
    "naive",
    "seasonal_naive",
    "moving_average",
    "croston_sba",
    "tsb",
    "ets",
)
ANALYSIS_STAGES: Final[tuple[str, ...]] = ("calibration", "scoring", "decisions", "gate", "ops", "report")
_USERNAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,49}$")

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@dataclass(frozen=True)
class KernelSpec:
    name: str
    models: tuple[str, ...] = ()
    tenants: tuple[str, ...] = ()
    gpu: bool = False
    analysis: bool = False
    sources: tuple[str, ...] = field(default_factory=tuple)

    @property
    def slug(self) -> str:
        return KERNEL_PREFIX + self.name

    @property
    def title(self) -> str:
        """A title whose Kaggle slug is exactly ``slug`` (Kaggle derives kernel slugs from titles)."""
        return " ".join(part.capitalize() for part in self.slug.split("-"))

    @property
    def stages(self) -> tuple[str, ...]:
        return ANALYSIS_STAGES if self.analysis else ("prepare", "forecasts")


def kernel_specs(*, with_chronos: bool = True) -> list[KernelSpec]:
    forecasts = [
        KernelSpec("forecasts-local", models=LOCAL_MODELS),
        *(
            KernelSpec(f"forecasts-lightgbm-{t.lower()}", models=("lightgbm", "lightgbm_seed2"), tenants=(t,))
            for t in ("T0", "T1", "T2")
        ),
    ]
    if with_chronos:
        forecasts.append(KernelSpec("forecasts-chronos", models=("chronos2", "chronos_bolt_small"), gpu=True))
    analysis = KernelSpec("analysis", analysis=True, sources=tuple(k.slug for k in forecasts))
    return [*forecasts, analysis]


def kernel_metadata_template(spec: KernelSpec) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "id": f"{USERNAME_PLACEHOLDER}/{spec.slug}",
        "title": spec.title,
        "code_file": "kernel.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": spec.gpu,
        "enable_tpu": False,
        "enable_internet": True,
        "dataset_sources": [f"{USERNAME_PLACEHOLDER}/{DATASET_SLUG}"],
        "competition_sources": [],
        "kernel_sources": [f"{USERNAME_PLACEHOLDER}/{slug}" for slug in spec.sources],
        "model_sources": [],
    }
    if spec.gpu:
        metadata["machine_shape"] = GPU_ACCELERATOR
    return metadata


def dataset_metadata_template() -> dict[str, Any]:
    return {
        "title": "Stockwright Experiments Bundle",
        "id": f"{USERNAME_PLACEHOLDER}/{DATASET_SLUG}",
        "subtitle": "Library wheel, pinned requirements and experiment code",
        "description": (
            "Code bundle for the Stockwright pre-registered experiments: the stockwright wheel, hash-pinned "
            "requirements exported from uv.lock, and the experiments/ pipeline. Contains no data; the "
            "kernels download UCI Online Retail II (CC BY 4.0) and verify its SHA-256. "
            "Code licence: Apache-2.0."
        ),
        "licenses": [{"name": "other"}],
    }


def render(template: Any, username: str) -> Any:
    """Replace the user-name placeholder everywhere in a JSON-like document."""
    if not _USERNAME_RE.fullmatch(username):
        raise ValueError(f"{username!r} does not look like a Kaggle user name")
    if isinstance(template, str):
        return template.replace(USERNAME_PLACEHOLDER, username)
    if isinstance(template, list):
        return [render(v, username) for v in template]
    if isinstance(template, dict):
        return {k: render(v, username) for k, v in template.items()}
    return template


def kaggle_executable() -> str:
    found = shutil.which("kaggle")
    if found is None:
        raise SystemExit("the kaggle CLI is not on PATH (install it with `uv tool install kaggle`)")
    return found


def resolve_username(environ: dict[str, str] | None = None) -> str:
    """User name of the authenticated CLI: ``KAGGLE_USERNAME``, else ``kaggle config view``."""
    env = os.environ if environ is None else environ
    name = env.get("KAGGLE_USERNAME", "").strip()
    if not name:
        out = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [kaggle_executable(), "config", "view"], capture_output=True, text=True, timeout=60, check=False
        )
        match = re.search(r"^\s*-\s*username:\s*(\S+)\s*$", out.stdout, re.MULTILINE)
        name = match.group(1) if match and match.group(1) != "None" else ""
    if not name:
        raise SystemExit(
            "cannot determine the Kaggle user name: authenticate the CLI (`kaggle auth login`) or set "
            "KAGGLE_USERNAME"
        )
    if not _USERNAME_RE.fullmatch(name):
        raise SystemExit(f"unexpected Kaggle user name {name!r}")
    return name


def build_dir(run_id: str) -> Path:
    return BUILD_ROOT / run_id


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, sort_keys=False) + "\n", encoding="utf-8")
