"""Render the result files of one day as Markdown tables (the tables in docs/benchmarks/BENCHMARKS.md).

Usage: ``python -m benchmarks.report benchmarks/results/<date>``
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _load(directory: Path, name: str) -> dict[str, Any] | None:
    path = directory / f"{name}.json"
    return json.loads(path.read_text()) if path.is_file() else None


def _load_cell(m: dict[str, Any]) -> str:
    return f"{m['load_before'][0]} / {m['load_after'][0]}{' (noisy)' if m.get('noisy') else ''}"


def _table(header: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def scale(directory: Path) -> str:
    before, after = _load(directory, "scale-before"), _load(directory, "scale-after")
    if before is None or after is None:
        return ""
    index = {(m["step"], m["params"]["lines"]): m for m in after["measurements"]}
    rows = []
    for m in before["measurements"]:
        other = index.get((m["step"], m["params"]["lines"]))
        if other is None:
            continue
        rows.append(
            [
                m["step"],
                f"{m['params']['lines']:,}",
                m["params"]["skus"],
                m["wall_s"],
                other["wall_s"],
                f"{m['wall_s'] / other['wall_s']:.1f}x" if other["wall_s"] else "",
                m["rss_growth_mb"],
                other["rss_growth_mb"],
                _load_cell(m),
                _load_cell(other),
            ]
        )
    header = [
        "step",
        "order lines",
        "SKUs",
        "before s",
        "after s",
        "speed-up",
        "before RSS +MB",
        "after RSS +MB",
        "load before (start/end)",
        "load after (start/end)",
    ]
    return _table(header, rows)


def api(directory: Path, name: str = "api_latency-after") -> str:
    data = _load(directory, name) or _load(directory, "api_latency")
    if data is None:
        return ""
    rows = [
        [
            m["step"],
            m["params"]["concurrency"],
            m["n"],
            m["p50_ms"],
            m["p95_ms"],
            m["p99_ms"],
            m["max_ms"],
            m["errors"],
            m["req_per_s"],
            f"{m['mean_response_bytes']:,}",
            m["api_peak_rss_mb"],
            _load_cell(m),
        ]
        for m in data["measurements"]
        if "p50_ms" in m
    ]
    header = [
        "endpoint",
        "c",
        "n",
        "p50 ms",
        "p95 ms",
        "p99 ms",
        "max ms",
        "errors",
        "req/s",
        "bytes",
        "API RSS MB",
        "load",
    ]
    setup = [[m["step"], m["wall_s"], _load_cell(m)] for m in data["measurements"] if "p50_ms" not in m]
    return _table(header, rows) + "\n\nSetup steps:\n\n" + _table(["step", "s", "load"], setup)


def api_comparison(directory: Path) -> str:
    before, after = _load(directory, "api_latency-before"), _load(directory, "api_latency-after")
    if before is None or after is None:
        return ""
    index = {(m["step"], m["params"]["concurrency"]): m for m in after["measurements"] if "p50_ms" in m}
    rows = []
    for m in before["measurements"]:
        other = index.get((m["step"], m["params"].get("concurrency")))
        if "p50_ms" not in m or other is None:
            continue
        rows.append(
            [
                m["step"],
                m["params"]["concurrency"],
                m["p50_ms"],
                other["p50_ms"],
                m["p95_ms"],
                other["p95_ms"],
                m["req_per_s"],
                other["req_per_s"],
                f"{m['errors']} / {other['errors']}",
            ]
        )
    header = [
        "endpoint",
        "c",
        "p50 before",
        "p50 after",
        "p95 before",
        "p95 after",
        "req/s before",
        "req/s after",
    ]
    return _table([*header, "errors"], rows)


def explain(directory: Path) -> str:
    rows = []
    for label in ("before", "after"):
        data = _load(directory, f"explain_catalog-{label}")
        for m in (data or {}).get("measurements", []):
            rows.append(
                [
                    label,
                    m["step"],
                    m["params"]["variant"],
                    m["median_ms"],
                    m["min_ms"],
                    m["explain_execution_ms"],
                    m["bounds_cte_ms"] if m["bounds_cte_ms"] is not None else "",
                    _load_cell(m),
                ]
            )
    header = ["code", "query", "schema", "median ms", "min ms", "EXPLAIN exec ms", "bounds CTE ms", "load"]
    return _table(header, rows) if rows else ""


def jobs(directory: Path) -> str:
    data = _load(directory, "jobs")
    if data is None:
        return ""
    rows = [
        [
            m["step"],
            m["params"]["tenant"],
            m["job_s"],
            m.get("process_wall_s"),
            m.get("max_rss_mb"),
            (m.get("gate") or {}).get("outcome", ""),
            _load_cell(m),
        ]
        for m in data["measurements"]
    ]
    return _table(["job", "tenant", "job s", "process s", "max RSS MB", "gate", "load"], rows)


def ml(directory: Path) -> str:
    data = _load(directory, "ml_micro")
    if data is None:
        return ""
    rows = [
        [
            m["step"],
            m["params"].get("chunk", ""),
            m["median_s"],
            m["min_s"],
            m["tracemalloc_peak_mb"],
            _load_cell(m),
        ]
        for m in data["measurements"]
    ]
    return _table(["step", "chunk", "median s", "min s", "traced peak MB", "load"], rows)


def profile(directory: Path) -> str:
    data = _load(directory, "profile_backtest")
    if data is None:
        return ""
    rows = [[r["function"], r["calls"], r["cumulative_s"]] for r in data["top_functions"][:10]]
    return _table(["function", "calls", "cumulative s"], rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    renderers = (
        ("Scale", scale),
        ("API (after)", api),
        ("API before/after", api_comparison),
        ("Catalogue queries", explain),
        ("Jobs", jobs),
        ("ML", ml),
        ("Profile", profile),
    )
    for title, render in renderers:
        text = render(args.directory)
        if text:
            print(f"### {title}\n\n{text}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
