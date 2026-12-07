"""Upload a built bundle and push the kernels (needs an authenticated kaggle CLI; nothing is made public).

    python kaggle/push.py --run-id full-20261207 --phase forecasts    # dataset + the forecast kernels
    python kaggle/pull.py --run-id full-20261207 --status             # wait until they are complete
    python kaggle/push.py --run-id full-20261207 --phase analysis     # the analysis kernel
    python kaggle/push.py --run-id full-20261207 --phase all --dry-run

The user name comes from ``KAGGLE_USERNAME`` or ``kaggle config view``. The dataset is created private (the
CLI default; ``--public`` is never passed) and every kernel's metadata has ``is_private: true``. The analysis
kernel reads the forecast kernels' outputs as kernel sources, so it is pushed only once they are complete
(``--phase analysis`` checks their status first unless ``--skip-status-check``).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (
    DATASET_SLUG,
    build_dir,
    kaggle_executable,
    read_json,
    render,
    resolve_username,
    write_json,
)


def rendered_copy(source: Path, target: Path, template_name: str, final_name: str, username: str) -> Path:
    """Copy a built directory to ``target`` and render its metadata template for ``username``."""
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns(template_name))
    write_json(target / final_name, render(read_json(source / template_name), username))
    return target


def plan_commands(run_id: str, username: str, phase: str, staging: Path) -> list[list[str]]:
    """The kaggle CLI invocations for ``phase``, with metadata rendered into ``staging``."""
    root = build_dir(run_id)
    if not (root / "build.json").exists():
        raise SystemExit(f"no build for run {run_id!r}; run kaggle/build.py --run-id {run_id} first")
    summary = read_json(root / "build.json")
    kaggle = "kaggle"
    commands: list[list[str]] = []
    if phase in ("forecasts", "all", "dataset"):
        dataset = rendered_copy(
            root / "dataset",
            staging / "dataset",
            "dataset-metadata.template.json",
            "dataset-metadata.json",
            username,
        )
        commands.append(["@dataset", f"{username}/{DATASET_SLUG}", str(dataset), f"run {run_id}"])
    for kernel in summary["kernels"]:
        is_analysis = bool(kernel["analysis_stages"])
        if (
            (phase == "forecasts" and is_analysis)
            or (phase == "analysis" and not is_analysis)
            or phase == "dataset"
        ):
            continue
        directory = rendered_copy(
            root / "kernels" / kernel["name"],
            staging / "kernels" / kernel["name"],
            "kernel-metadata.template.json",
            "kernel-metadata.json",
            username,
        )
        commands.append([kaggle, "kernels", "push", "-p", str(directory)])
    return commands


def kernel_status(username: str, slug: str) -> str:
    out = subprocess.run(  # noqa: S603 - fixed argv
        [kaggle_executable(), "kernels", "status", f"{username}/{slug}"],
        capture_output=True,
        text=True,
        check=False,
    )
    text = (out.stdout + out.stderr).lower()
    for state in ("complete", "error", "cancel", "running", "queued"):
        if state in text:
            return state
    return "unknown"


def push_dataset(ref: str, directory: str, message: str) -> None:
    kaggle = kaggle_executable()
    exists = subprocess.run(  # noqa: S603 - fixed argv
        [kaggle, "datasets", "status", ref], capture_output=True, text=True, check=False
    )
    if exists.returncode == 0 and "ready" in exists.stdout.lower():
        argv = [kaggle, "datasets", "version", "-p", directory, "-m", message, "-r", "zip"]
    else:
        argv = [kaggle, "datasets", "create", "-p", directory, "-r", "zip"]
    print("$ " + " ".join(argv))
    subprocess.run(argv, check=True)  # noqa: S603 - argv built above
    for _ in range(60):  # wait until Kaggle has processed the upload (kernels need the new version)
        status = subprocess.run(  # noqa: S603 - fixed argv
            [kaggle, "datasets", "status", ref], capture_output=True, text=True, check=False
        )
        if "ready" in status.stdout.lower():
            return
        time.sleep(10)
    raise SystemExit(
        f"dataset {ref} is not ready after 10 minutes; check it on Kaggle and push the kernels again"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Push the Kaggle bundle and kernels.")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--phase", choices=("dataset", "forecasts", "analysis", "all"), default="forecasts")
    parser.add_argument("--dry-run", action="store_true", help="render metadata and print the commands only")
    parser.add_argument("--skip-status-check", action="store_true")
    args = parser.parse_args()
    username = resolve_username()
    staging = build_dir(args.run_id) / "staging"
    commands = plan_commands(args.run_id, username, args.phase, staging)
    if args.phase == "analysis" and not args.dry_run and not args.skip_status_check:
        summary = read_json(build_dir(args.run_id) / "build.json")
        pending = {
            k["slug"]: state
            for k in summary["kernels"]
            if not k["analysis_stages"] and (state := kernel_status(username, k["slug"])) != "complete"
        }
        if pending:
            raise SystemExit(f"forecast kernels are not complete yet: {pending}")
    for command in commands:
        if command[0] == "@dataset":
            if args.dry_run:
                print(f"would create or version dataset {command[1]} from {command[2]} (private)")
            else:
                push_dataset(command[1], command[2], command[3])
            continue
        if args.dry_run:
            print("would run: " + " ".join(command))
        else:
            print("$ " + " ".join(command))
            subprocess.run([kaggle_executable(), *command[1:]], check=True)  # noqa: S603 - argv built above


if __name__ == "__main__":
    main()
