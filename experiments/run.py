"""Command line of the experiment pipeline (docs/experiments/RUNNING.md).

    python -m experiments.run all --run-id smoke-1 --smoke            # tiny synthetic end-to-end check
    python -m experiments.run prepare --run-id full-1 --input data/interim/online_retail_ii.parquet
    python -m experiments.run forecasts --run-id full-1 --models lightgbm --tenants T0
    python -m experiments.run report --run-id full-1
    python -m experiments.run publish --run-id full-1                 # copies into docs/experiments/results

Full-protocol runs are meant for Kaggle (kaggle/README.md); on another machine they are refused unless
``--allow-local-full`` is given.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from experiments.pipeline.calibration import run_calibration
from experiments.pipeline.config import FULL_CONFIG, SMOKE_CONFIG, ConfigError, load_config
from experiments.pipeline.decisions import run_decisions
from experiments.pipeline.estimate import estimate
from experiments.pipeline.forecasts import run_forecasts
from experiments.pipeline.gate import run_gate
from experiments.pipeline.ops import run_ops
from experiments.pipeline.prepare import run_prepare
from experiments.pipeline.publish import DEFAULT_DESTINATION, publish
from experiments.pipeline.report import run_report
from experiments.pipeline.runctx import (
    DEFAULT_RUNS_DIR,
    RunContext,
    RunError,
    json_safe,
    load_average,
    on_kaggle,
)
from experiments.pipeline.scoring import run_scoring

COMMANDS = (
    "prepare",
    "forecasts",
    "calibration",
    "scoring",
    "decisions",
    "gate",
    "ops",
    "report",
    "all",
    "manifest",
    "publish",
    "estimate",
)


def _csv(text: str | None) -> list[str] | None:
    return [t for t in text.split(",") if t] if text else None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m experiments.run", description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--run-id", required=True)
    parser.add_argument(
        "--config", type=Path, default=None, help="config file (default: full, or smoke with --smoke)"
    )
    parser.add_argument("--smoke", action="store_true", help="use experiments/config/smoke.json")
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    parser.add_argument("--set", dest="overrides", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--origins", type=int, default=None, help="shorten the run to this many origins")
    parser.add_argument("--max-skus", type=int, default=None, help="use at most this many filtered SKUs")
    parser.add_argument("--force", action="store_true", help="recompute a stage that already completed")
    parser.add_argument("--input", type=Path, default=None, help="raw order lines parquet (prepare)")
    parser.add_argument("--synthetic", action="store_true", help="generate the synthetic fixture (prepare)")
    parser.add_argument("--models", default=None, help="comma-separated model labels (forecasts)")
    parser.add_argument("--tenants", default=None, help="comma-separated tenants (forecasts)")
    parser.add_argument("--with-chronos", action="store_true", help="run the foundation models (forecasts)")
    parser.add_argument("--device", default="auto", help="foundation-model device: auto, cpu, cuda")
    parser.add_argument("--weights-dir", type=Path, default=None, help="HF cache with the pinned weights")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DESTINATION, help="publish destination")
    parser.add_argument("--overwrite", action="store_true", help="publish over an existing directory")
    parser.add_argument("--allow-local-full", action="store_true", help="allow a full run outside Kaggle")
    return parser


def make_context(args: argparse.Namespace) -> RunContext:
    path = args.config or (SMOKE_CONFIG if args.smoke else FULL_CONFIG)
    loaded = load_config(path, overrides=args.overrides, n_origins=args.origins, max_skus=args.max_skus)
    heavy = args.command in (
        "prepare",
        "forecasts",
        "calibration",
        "scoring",
        "decisions",
        "gate",
        "ops",
        "all",
    )
    if loaded.config.mode == "full" and heavy and not on_kaggle() and not args.allow_local_full:
        raise RunError(
            "full-protocol stages are meant for Kaggle (kaggle/README.md); use --smoke locally or pass "
            "--allow-local-full deliberately"
        )
    return RunContext(args.runs_dir, args.run_id, loaded)


def run(args: argparse.Namespace) -> None:
    ctx = make_context(args)
    command = args.command
    synthetic = args.synthetic or (args.input is None and ctx.config.mode == "smoke")
    if command in ("prepare", "all"):
        run_prepare(ctx, input_path=args.input, synthetic=synthetic, force=args.force)
    if command in ("forecasts", "all"):
        run_forecasts(
            ctx,
            models=_csv(args.models),
            tenants=_csv(args.tenants),
            with_chronos=args.with_chronos,
            device=args.device,
            weights_dir=args.weights_dir,
            force=args.force,
        )
    stages = {
        "calibration": run_calibration,
        "scoring": run_scoring,
        "decisions": run_decisions,
        "gate": run_gate,
        "ops": run_ops,
    }
    for name, function in stages.items():
        if command in (name, "all"):
            function(ctx, force=args.force)
    if command in ("report", "all"):
        run_report(ctx)
    if command == "manifest":
        ctx.rebuild_manifest()
        print(f"manifest: {ctx.root / 'manifest.json'}")
    if command == "publish":
        print(f"published: {publish(ctx, args.dest, overwrite=args.overwrite)}")
    if command == "estimate":
        print(json.dumps(json_safe(estimate(ctx)), indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    start = time.perf_counter()
    try:
        run(args)
    except (RunError, ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"done: {args.command} in {time.perf_counter() - start:.1f}s (load {load_average()})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
