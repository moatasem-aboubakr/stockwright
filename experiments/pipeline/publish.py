"""``publish``: copy a curated report of a finished full run into ``docs/experiments/results/<run_id>/``.

Only full-protocol runs whose stages all completed under one config can be published; smoke runs, partial runs
and runs that are not the pre-registered experiment (synthetic input, a SKU subset, or a config that differs
from ``experiments/config/full.json``: deviation kinds in ``NOT_A_RESULT_KINDS``) are refused, so plumbing
checks can never be mistaken for results. What is copied: the
rendered report and figures, the manifest (provenance and deviations) and the hypothesis summaries.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Final

from experiments.pipeline.deviations import not_a_result
from experiments.pipeline.runctx import REPO_ROOT, STAGES, RunContext, RunError, sha256_file, write_json

DEFAULT_DESTINATION: Final[Path] = REPO_ROOT / "docs" / "experiments" / "results"
CURATED: Final[tuple[str, ...]] = (
    "report/report.md",
    "manifest.json",
    "prepare/summary.json",
    "prepare/cleaning_report.json",
    "calibration/selection.json",
    "scoring/champions.json",
    "scoring/h2.json",
    "scoring/h3.json",
    "decisions/h1.json",
    "gate/h4.json",
    "ops/h5.json",
)


def publish(ctx: RunContext, destination: Path = DEFAULT_DESTINATION, *, overwrite: bool = False) -> Path:
    if ctx.config.mode != "full":
        raise RunError("only full-protocol runs can be published; this is a smoke run")
    incomplete = [s for s in STAGES if not ctx.is_complete(s)]
    if incomplete:
        raise RunError(f"stages {incomplete} have not completed; nothing is published")
    blockers = not_a_result(ctx.rebuild_manifest()["deviations"])
    if blockers:
        raise RunError(
            f"this run is not the pre-registered experiment (deviations {blockers}); nothing is published"
        )
    target = destination / ctx.run_id
    if target.exists():
        if not overwrite:
            raise RunError(f"{target} exists; pass --overwrite to replace it")
        shutil.rmtree(target)
    files: dict[str, str] = {}
    for relative in CURATED:
        source = ctx.root / relative
        if not source.exists():
            raise RunError(f"{relative} is missing from the run")
        copy = (
            target / relative.replace("/", "__") if relative != "report/report.md" else target / "README.md"
        )
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, copy)
        files[copy.name] = sha256_file(copy)
    figures = ctx.root / "report" / "figures"
    for png in sorted(figures.glob("*.png")) if figures.is_dir() else []:
        copy = target / "figures" / png.name
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(png, copy)
        files[f"figures/{png.name}"] = sha256_file(copy)
    write_json(
        target / "PUBLISHED.json", {"run_id": ctx.run_id, "config_hash": ctx.loaded.digest, "files": files}
    )
    return target
