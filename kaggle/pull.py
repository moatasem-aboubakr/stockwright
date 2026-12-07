"""Check kernel status and download kernel outputs into ``experiments/runs/<run_id>/``.

    python kaggle/pull.py --run-id full-20261207 --status          # status of every kernel of the build
    python kaggle/pull.py --run-id full-20261207                   # download complete kernels and merge
    python kaggle/pull.py --run-id full-20261207 --kernels analysis

Each kernel's output (``runs/<run_id>/...`` plus its log) is downloaded to a temporary directory and merged
with ``merge_run_tree`` (the function the analysis kernel uses): identical files are skipped, colliding stage
records are kept side by side, and any other differing file keeps the first copy and is reported in
``kaggle/merge_conflicts.json``. Kernel logs go to ``<run>/kaggle/<kernel>/``. The manifest is rebuilt last.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import build_dir, kaggle_executable, read_json, resolve_username, write_json
from experiments.pipeline.runctx import DEFAULT_RUNS_DIR, RunContext
from kernel_runner import merge_run_tree


def merge_kernel_output(downloaded: Path, run_dir: Path, run_id: str, kernel: str) -> list[dict[str, str]]:
    """Merge one downloaded kernel output directory into the local run directory."""
    source = downloaded / "runs" / run_id
    if not source.is_dir():
        candidates = sorted(downloaded.rglob(f"runs/{run_id}"))
        if not candidates:
            raise SystemExit(f"{kernel}: the output holds no runs/{run_id}")
        source = candidates[0]
    conflicts = merge_run_tree(source, run_dir, kernel)
    logs = run_dir / "kaggle" / kernel
    for log in sorted(downloaded.glob("*.log")):
        logs.mkdir(parents=True, exist_ok=True)
        shutil.copy2(log, logs / log.name)
    return conflicts


def main() -> None:
    parser = argparse.ArgumentParser(description="Status and outputs of the Kaggle kernels.")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--kernels", default="", help="comma-separated kernel names (default: all)")
    parser.add_argument("--status", action="store_true", help="only print the status")
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    args = parser.parse_args()
    from push import kernel_status  # noqa: PLC0415 - sibling script

    summary = read_json(build_dir(args.run_id) / "build.json")
    wanted = {k for k in args.kernels.split(",") if k}
    kernels = [k for k in summary["kernels"] if not wanted or k["name"] in wanted]
    username = resolve_username()
    states = {k["name"]: kernel_status(username, k["slug"]) for k in kernels}
    for name, state in states.items():
        print(f"{name}: {state}")
    if args.status:
        return
    run_dir = args.runs_dir / args.run_id
    all_conflicts: list[dict[str, Any]] = []
    for kernel in kernels:
        if states[kernel["name"]] != "complete":
            print(f"{kernel['name']}: not complete, skipped")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(  # noqa: S603 - fixed argv
                [
                    kaggle_executable(),
                    "kernels",
                    "output",
                    f"{username}/{kernel['slug']}",
                    "-p",
                    tmp,
                    "-o",
                    "-q",
                ],
                check=True,
            )
            # The kernel slug is the origin name the analysis kernel uses for the same files.
            conflicts = merge_kernel_output(Path(tmp), run_dir, args.run_id, kernel["slug"])
        all_conflicts += [{**c, "kernel": kernel["name"]} for c in conflicts]
        print(
            f"{kernel['name']}: merged into {run_dir}"
            + (f" ({len(conflicts)} conflicts)" if conflicts else "")
        )
    if all_conflicts:
        write_json(run_dir / "kaggle" / "merge_conflicts.json", all_conflicts)
    if (run_dir / "run.json").exists():
        RunContext.open(run_dir).rebuild_manifest()
        print(f"manifest: {run_dir / 'manifest.json'}")


if __name__ == "__main__":
    main()
