"""Draw the readiness report's figures as SVG from the committed result files (no number is typed in by hand).

- ``h3_forest.svg``: per-model mean per-SKU SQL difference against seasonal naive on the confirmation origins,
  with 95 % bootstrap intervals (docs/experiments/results/full-c9dffc8/scoring__h3.json).
- ``speedups.svg``: before/after wall-time ratio of the data-path steps at 300,000 order lines and 1,000 SKUs,
  with the steps whose code did not change as controls (benchmarks/results/2026-12-07/scale-*.json).
- ``architecture.svg``: the deployed components and the offline pipeline.

Run from the repository root: ``.venv/bin/python scripts/report_figures.py``.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "report" / "figures"
H3 = ROOT / "docs" / "experiments" / "results" / "full-c9dffc8" / "scoring__h3.json"
SCALE = ROOT / "benchmarks" / "results" / "2026-12-07"

FONT = "-apple-system, 'Helvetica Neue', Arial, sans-serif"
INK, INK_2, GRID, SURFACE = "#191919", "#666666", "#e5e5e5", "#ffffff"
BLUE, ORANGE = "#257de0", "#f47230"  # categorical slots 1 and 2, validated together on the light surface
LABELS = {
    "chronos2": "Chronos-2 (zero-shot)",
    "chronos_bolt_small": "Chronos-Bolt small",
    "lightgbm": "LightGBM quantile",
    "tsb": "TSB",
    "moving_average": "Moving average (8)",
    "ets": "ETS",
    "naive": "Naive",
    "croston_sba": "Croston SBA",
}


def text(
    x: float,
    y: float,
    value: str,
    *,
    size: float = 12,
    fill: str = INK,
    anchor: str = "start",
    weight: str = "normal",
) -> str:
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-family="{FONT}" font-size="{size}" fill="{fill}" '
        f'text-anchor="{anchor}" font-weight="{weight}">{escape(value)}</text>'
    )


def svg(width: int, height: int, title: str, body: list[str]) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">'
        f"<title>{escape(title)}</title>"
        f'<rect width="{width}" height="{height}" fill="{SURFACE}"/>' + "".join(body) + "</svg>\n"
    )


def h3_forest() -> str:
    rows = json.loads(H3.read_text())["confirmation"]["all_models_minus_baseline"]
    data = sorted(
        ((LABELS[m], r["estimate"], r["ci_low"], r["ci_high"]) for m, r in rows.items() if m in LABELS),
        key=lambda item: item[1],
    )
    width, left, right, top, row = 720, 190, 70, 56, 30
    height = top + row * len(data) + 46
    lo, hi = -0.75, 0.0
    scale = (width - left - right) / (hi - lo)

    def x(value: float) -> float:
        return left + (value - lo) * scale

    body = [
        text(16, 22, "Forecast error against seasonal naive (confirmation origins)", size=14, weight="600"),
        text(
            16,
            40,
            "Mean per-SKU scaled quantile loss difference, 95 % bootstrap interval; lower is better",
            size=11,
            fill=INK_2,
        ),
    ]
    plot_bottom = top + row * len(data)
    for tick in (-0.7, -0.6, -0.5, -0.4, -0.3, -0.2, -0.1, 0.0):
        body.append(
            f'<line x1="{x(tick):.1f}" y1="{top - 6}" x2="{x(tick):.1f}" y2="{plot_bottom}" '
            f'stroke="{INK_2 if tick == 0 else GRID}" stroke-width="1"/>'
        )
        body.append(text(x(tick), plot_bottom + 18, f"{tick:.1f}", size=11, fill=INK_2, anchor="middle"))
    body.append(
        text(x(0.0), plot_bottom + 34, "0 = no better than seasonal naive", size=11, fill=INK_2, anchor="end")
    )
    for i, (label, estimate, low, high) in enumerate(data):
        cy = top + row * i + row / 2
        body.append(text(left - 12, cy + 4, label, anchor="end"))
        body.append(
            f'<line x1="{x(low):.1f}" y1="{cy:.1f}" x2="{x(high):.1f}" y2="{cy:.1f}" '
            f'stroke="{BLUE}" stroke-width="2" stroke-linecap="round"/>'
        )
        body.append(
            f'<circle cx="{x(estimate):.1f}" cy="{cy:.1f}" r="5" fill="{BLUE}" '
            f'stroke="{SURFACE}" stroke-width="2"/>'
        )
        body.append(text(x(high) + 8, cy + 4, f"{estimate:.3f}", size=11, fill=INK_2))
    return svg(width, height, "Forecast error against seasonal naive by model", body)


def speedups() -> str:
    def load(name: str) -> dict[tuple[str, int, int], float]:
        measurements = json.loads((SCALE / name).read_text())["measurements"]
        return {
            (m["step"], m["params"]["lines"], m["params"]["skus"]): float(m["wall_s"]) for m in measurements
        }

    before, after = load("scale-before.json"), load("scale-after.json")
    size = (300_000, 1_000)
    steps = [
        ("rebuild_demand", "Weekly demand rebuild", True),
        ("ingest_incremental", "Weekly upload onto stored lines", True),
        ("ingest_bulk", "Bulk order ingest", True),
        ("ingest_reference", "Ingest reference build", True),
        ("setup_backtest", "Backtest setup", False),
        ("build_proposal", "Order proposal build", False),
        ("setup_forecast", "Forecast setup", False),
    ]
    data = [(label, before[(s, *size)] / after[(s, *size)], changed) for s, label, changed in steps]
    width, left, right, top, row = 720, 230, 60, 74, 30
    height = top + row * len(data) + 40
    lo, hi = math.log10(0.5), math.log10(20)
    scale = (width - left - right) / (hi - lo)

    def x(ratio: float) -> float:
        return left + (math.log10(ratio) - lo) * scale

    body = [
        text(
            16, 22, "Before and after the scale fixes: 300,000 order lines, 1,000 SKUs", size=14, weight="600"
        ),
        text(
            16,
            40,
            "Wall-time ratio before / after on the same synthetic data (log scale; 1x = no change)",
            size=11,
            fill=INK_2,
        ),
    ]
    legend_y = 58
    for offset, (color, name) in enumerate(((BLUE, "code changed"), (ORANGE, "code unchanged (control)"))):
        lx = 16 + offset * 150
        body.append(f'<rect x="{lx}" y="{legend_y - 9}" width="10" height="10" rx="2" fill="{color}"/>')
        body.append(text(lx + 16, legend_y, name, size=11, fill=INK_2))
    plot_bottom = top + row * len(data) + 8
    for tick in (0.5, 1, 2, 5, 10, 20):
        body.append(
            f'<line x1="{x(tick):.1f}" y1="{top - 6}" x2="{x(tick):.1f}" y2="{plot_bottom}" '
            f'stroke="{INK_2 if tick == 1 else GRID}" stroke-width="1"/>'
        )
        body.append(text(x(tick), plot_bottom + 18, f"{tick:g}x", size=11, fill=INK_2, anchor="middle"))
    base = x(1.0)
    for i, (label, ratio, changed) in enumerate(data):
        y = top + row * i + (row - 18) / 2 + (8 if not changed else 0)
        color = BLUE if changed else ORANGE
        end = x(ratio)
        body.append(text(left - 12, y + 13, label, anchor="end"))
        r = 4  # rounded data end, square at the 1x baseline
        if end >= base:
            path = (
                f"M{base:.1f},{y:.1f} H{end - r:.1f} Q{end:.1f},{y:.1f} {end:.1f},{y + r:.1f} "
                f"V{y + 18 - r:.1f} Q{end:.1f},{y + 18:.1f} {end - r:.1f},{y + 18:.1f} H{base:.1f} Z"
            )
            label_x, anchor = end + 6, "start"
        else:
            path = (
                f"M{base:.1f},{y:.1f} H{end + r:.1f} Q{end:.1f},{y:.1f} {end:.1f},{y + r:.1f} "
                f"V{y + 18 - r:.1f} Q{end:.1f},{y + 18:.1f} {end + r:.1f},{y + 18:.1f} H{base:.1f} Z"
            )
            label_x, anchor = base + 6, "start"
        body.append(f'<path d="{path}" fill="{color}"/>')
        body.append(text(label_x, y + 13, f"{ratio:.2f}x", size=11, fill=INK, anchor=anchor))
    return svg(width, height, "Wall-time speed-up of the data-path steps", body)


def architecture() -> str:
    width, height = 800, 384
    body = [
        text(16, 22, "Deployed components (Docker Compose) and the offline pipeline", size=14, weight="600"),
        '<defs><marker id="head" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">'
        f'<path d="M0,0 L8,4 L0,8 z" fill="{INK_2}"/></marker></defs>',
    ]

    def box(
        rect: tuple[float, float, float, float], title: str, lines: list[str], *, dashed: bool = False
    ) -> None:
        x, y, w, h = rect
        dash = ' stroke-dasharray="4 3"' if dashed else ""
        body.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#f6f8fa" '
            f'stroke="#8c959f" stroke-width="1"{dash}/>'
        )
        body.append(text(x + 10, y + 20, title, size=12, weight="600"))
        for k, line in enumerate(lines):
            body.append(text(x + 10, y + 38 + 15 * k, line, size=10.5, fill=INK_2))

    def arrow(start: tuple[float, float], end: tuple[float, float], label: str = "") -> None:
        (x1, y1), (x2, y2) = start, end
        body.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{INK_2}" stroke-width="1.5" '
            'marker-end="url(#head)"/>'
        )
        if label:  # on a white backing so the line never runs through the text
            cx, cy, half = (x1 + x2) / 2, (y1 + y2) / 2, 3.2 * len(label) + 4
            backing = f'x="{cx - half:.1f}" y="{cy - 8:.1f}" width="{2 * half:.1f}" height="15"'
            body.append(f'<rect {backing} fill="{SURFACE}"/>')
            body.append(text(cx, cy + 4, label, size=10, fill=INK_2, anchor="middle"))

    box((16, 50, 140, 86), "Browser", ["React SPA", "session cookie", "+ CSRF token"])
    box((216, 50, 150, 86), "web (nginx)", ["static SPA,", "security headers,", "reverse proxy /api"])
    box(
        (426, 50, 170, 86),
        "api (FastAPI)",
        ["auth, orgs, RBAC, billing,", "uploads, backtests, gate,", "forecasts, proposals"],
    )
    box(
        (656, 50, 128, 246),
        "PostgreSQL 17",
        ["row-level security", "(FORCE) on every", "tenant table;", "job queue;", "audit log"],
    )
    box((16, 210, 140, 86), "Offline pipeline", ["pre-registered", "protocol, run", "manifests"], dashed=True)
    box((216, 210, 150, 86), "ML library", ["contracts, models,", "calibration,", "decisions, gate"])
    box(
        (426, 210, 170, 86),
        "worker",
        ["claims queued jobs;", "child process per job:", "ingest, backtest, cycle"],
    )
    box((426, 326, 170, 46), "Artifact volume", ["content-addressed files"])
    box((16, 326, 350, 46), "External, optional", ["Stripe (test mode), SMTP"], dashed=True)
    arrow((156, 93), (216, 93), "HTTPS")
    arrow((366, 93), (426, 93), "/api")
    arrow((596, 93), (656, 93), "SQL")
    arrow((596, 253), (656, 253), "SQL")
    arrow((511, 136), (511, 210), "jobs")
    arrow((156, 253), (216, 253), "uses")
    arrow((426, 253), (366, 253), "uses")
    arrow((440, 136), (352, 210), "uses")
    arrow((511, 296), (511, 326), "files")
    return svg(width, height, "Stockwright architecture", body)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, draw in (
        ("h3_forest.svg", h3_forest),
        ("speedups.svg", speedups),
        ("architecture.svg", architecture),
    ):
        (OUT / name).write_text(draw(), encoding="utf-8")
        print(f"wrote {(OUT / name).relative_to(ROOT)}")


if __name__ == "__main__":
    main()
