"""Stage ``report``: markdown tables and figures of a run, written to ``<run>/report/``.

The report renders whatever the completed stages produced; a stage that did not run is listed as missing,
never filled in. Smoke runs carry a banner saying their numbers are not results. Figures use matplotlib
(the ``experiments`` dependency group) with the Agg backend.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd

from experiments.pipeline.deviations import not_a_result
from experiments.pipeline.forecasts import forecast_timings
from experiments.pipeline.runctx import STAGES, RunContext, read_json

# Reference categorical slots (validated palette, light mode) and text inks.
SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600")
TEXT = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#e6e6e6"


def fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return "n/a"
        return f"{value:.{digits}f}"
    return str(value)


def md_table(headers: Sequence[str], rows: Sequence[Sequence[Any]], digits: int = 3) -> str:
    def cell(v: Any) -> str:
        return fmt(v, digits).replace("|", "\\|")

    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def _ci(entry: dict[str, Any] | None, digits: int = 4) -> str:
    if not entry or entry.get("estimate") is None:
        return "n/a"
    return (
        f"{fmt(entry['estimate'], digits)} [{fmt(entry['ci_low'], digits)}, {fmt(entry['ci_high'], digits)}]"
    )


def _load(path: Path) -> Any:
    return read_json(path) if path.exists() else None


# --------------------------------------------------------------------------------------------- figures


def _axes_style(ax: Any) -> None:
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(TEXT_SECONDARY)
    ax.tick_params(colors=TEXT_SECONDARY, labelsize=8)


def figure_frontiers(frontier: pd.DataFrame, path: Path, banner: str | None) -> None:
    import matplotlib  # noqa: PLC0415 - optional experiments dependency, imported when rendering

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415

    tenants = sorted(frontier["tenant"].unique())
    fig, axes = plt.subplots(1, len(tenants), figsize=(4.2 * len(tenants), 3.6), squeeze=False)
    for ax, tenant in zip(axes[0], tenants, strict=True):
        sub = frontier.loc[frontier["tenant"] == tenant]
        for color, method, label, marker in (
            (SERIES[0], "policy", "calibrated (R,S) policy", "o"),
            (SERIES[1], "merchant", "merchant N-weeks rule", "s"),
        ):
            pts = sub.loc[sub["method"] == method].sort_values("average_on_hand")
            ax.plot(
                pts["average_on_hand"],
                pts["fill_rate"],
                color=color,
                linewidth=2,
                marker=marker,
                markersize=6,
                label=label,
            )
            for _, r in pts.iterrows():
                tag = f"N={r['parameter']:g}" if method == "merchant" else f"{r['parameter']:g}"
                ax.annotate(
                    tag,
                    (r["average_on_hand"], r["fill_rate"]),
                    textcoords="offset points",
                    xytext=(4, -10 if method == "merchant" else 4),
                    fontsize=7,
                    color=TEXT_SECONDARY,
                )
        ax.set_title(f"Tenant {tenant}", fontsize=10, color=TEXT)
        ax.set_xlabel("average on-hand units per SKU-week", fontsize=8, color=TEXT_SECONDARY)
        ax.set_ylabel("fill rate", fontsize=8, color=TEXT_SECONDARY)
        _axes_style(ax)
    axes[0][0].legend(fontsize=8, frameon=False, loc="lower right")
    if banner:
        fig.suptitle(banner, fontsize=9, color="#ec4647")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def figure_coverage(metrics: pd.DataFrame, champion: str, path: Path, banner: str | None) -> None:
    import matplotlib  # noqa: PLC0415

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415

    conf = metrics.loc[
        (metrics["period"] == "confirmation")
        & (metrics["by"] == "overall")
        & (metrics["model"] == champion)
        & metrics["metric"].str.startswith("coverage_")
    ]
    fig, ax = plt.subplots(figsize=(5.2, 3.6))
    widths = [80, 90, 95, 98]
    ax.axhline(0.0, color=TEXT_SECONDARY, linestyle="--", linewidth=1, label="nominal")
    variants = ("none", "global", "mondrian", "tracking")
    for color, marker, variant in zip(SERIES, "osD^", variants, strict=True):
        sub = conf.loc[conf["variant"] == variant].set_index("metric")["value"]
        miss = [100.0 * (sub.get(f"coverage_{w}", float("nan")) - w / 100.0) for w in widths]
        ax.plot(widths, miss, color=color, linewidth=2, marker=marker, markersize=7, label=variant)
    ax.set_xticks(widths)
    ax.set_xlabel("central interval (%)", fontsize=8, color=TEXT_SECONDARY)
    ax.set_ylabel("coverage - nominal (pp)", fontsize=8, color=TEXT_SECONDARY)
    ax.set_title(f"Coverage error on confirmation origins: {champion}", fontsize=10, color=TEXT)
    ax.legend(fontsize=8, frameon=False)
    _axes_style(ax)
    if banner:
        fig.suptitle(banner, fontsize=9, color="#ec4647")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def figure_pit(pit: pd.DataFrame, path: Path, banner: str | None) -> None:
    import matplotlib  # noqa: PLC0415

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415

    fig, ax = plt.subplots(figsize=(5.2, 3.2))
    width = float(pit["bin_high"].iloc[0] - pit["bin_low"].iloc[0])
    ax.bar(pit["bin_low"], pit["share"], width=width * 0.94, align="edge", color=SERIES[0])
    ax.axhline(1.0 / len(pit), color=TEXT_SECONDARY, linestyle="--", linewidth=1)
    ax.set_xlabel("PIT", fontsize=8, color=TEXT_SECONDARY)
    ax.set_ylabel("share of forecasts", fontsize=8, color=TEXT_SECONDARY)
    ax.set_title("PIT histogram, champions, confirmation origins (dashed: uniform)", fontsize=9, color=TEXT)
    _axes_style(ax)
    if banner:
        fig.suptitle(banner, fontsize=9, color="#ec4647")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


# ---------------------------------------------------------------------------------------------- sections


def _section_runtime(ctx: RunContext) -> str:
    rows = []
    order = {s: i for i, s in enumerate(STAGES)}
    for r in sorted(ctx.records(), key=lambda r: (order.get(r["stage"], 99), r.get("part") or "")):
        host = r.get("host") or {}
        rows.append(
            [
                r["stage"] + (f" ({r['part']})" if r.get("part") else ""),
                r.get("status"),
                r.get("wall_seconds"),
                host.get("cpu_count"),
                str(host.get("load_average_start")),
                str(host.get("load_average_end")),
                (host.get("peak_rss_bytes") or 0) / 2**20,
                "kaggle" if host.get("kaggle") else host.get("machine"),
            ]
        )
    text = md_table(
        ["stage", "status", "wall s", "CPUs", "load start", "load end", "peak RSS MiB", "host"], rows, 1
    )
    timings = forecast_timings(ctx)
    if not timings.empty:
        agg = (
            timings.groupby("model")[["fit_seconds", "predict_seconds", "wall_seconds", "n_skus"]]
            .sum()
            .reset_index()
        )
        text += "\n\nForecast timing per model (summed over tenants):\n\n" + md_table(
            ["model", "fit s", "predict s", "wall s", "SKUs"], agg.to_numpy().tolist(), 2
        )
    return text


def _section_deviations(manifest: dict[str, Any]) -> str:
    rows = [
        [d["id"], d["kind"], d["section"], d["description"], d.get("expected"), d.get("observed")]
        for d in manifest.get("deviations", [])
    ]
    return md_table(["id", "kind", "prereg §", "description", "expected", "observed"], rows)


def _section_data(ctx: RunContext) -> str:
    summary = _load(ctx.root / "prepare" / "summary.json")
    cleaning = _load(ctx.root / "prepare" / "cleaning_report.json")
    if summary is None or cleaning is None:
        return "Stage `prepare` has not run."
    rows = [[r["rule"], r["removed"]] for r in cleaning["rows"]]
    text = md_table(["cleaning rule", "rows removed"], rows)
    text += "\n\n" + md_table(
        ["quantity", "observed", "pre-registered"],
        [
            ["input rows", summary["input_rows"], None],
            ["clean order lines", summary["clean_rows"], None],
            ["panel", f"{summary['panel_start']} .. {summary['panel_end']}", "2009-12-07 .. 2011-11-28"],
            ["closure weeks", ", ".join(summary["closed_weeks"]), "2009-12-28, 2010-12-27"],
            ["SKUs passing the filter", summary["filtered_skus"], summary["expected_filtered_skus"]],
            ["SKUs used in this run", summary["selected_skus"], None],
            ["classes", str(summary["filtered_classes"]), str(summary["expected_classes"])],
            ["SKUs per tenant", str(summary["skus_per_tenant"]), None],
        ],
    )
    lt = summary["lead_times"]
    text += "\n\n" + md_table(
        ["tenant", "profile", "nominal mean (weeks)", "CV", "effective mean after truncation"],
        [
            [t, v["profile"], v["nominal_mean_weeks"], v["cv"], v["effective_mean_weeks"]]
            for t, v in lt.items()
        ],
    )
    return text


def _section_models(ctx: RunContext) -> str:
    selection = _load(ctx.root / "calibration" / "selection.json")
    champions = _load(ctx.root / "scoring" / "champions.json")
    h3 = _load(ctx.root / "scoring" / "h3.json")
    metrics_path = ctx.root / "scoring" / "metrics.parquet"
    if selection is None or champions is None or h3 is None or not metrics_path.exists():
        return "Stages `calibration` and `scoring` have not both run."
    text = "Calibration variant chosen on development origins:\n\n" + md_table(
        ["variant", "mean |coverage - nominal|", "mean SQL", "models"],
        [[s["variant"], s["coverage_error"], s["sql"], s["n_models"]] for s in selection["scores"]],
        4,
    )
    text += (
        f"\n\nSelected variant: **{selection['selected_variant']}**. Pooled champion (development SQL): "
        f"**{champions['pooled_champion']}**; per tenant: {champions['tenant_champions']}.\n\n"
    )
    metrics = pd.read_parquet(metrics_path)
    for period in ("development", "confirmation"):
        sel = metrics.loc[
            (metrics["period"] == period)
            & (metrics["by"] == "overall")
            & (metrics["variant"] == selection["selected_variant"])
        ]
        wide = sel.pivot_table(index="model", columns="metric", values="value", aggfunc="first")
        cols = [
            c
            for c in ("sql", "wql", "scaled_crps", "mase", "wape", "coverage_80", "coverage_95")
            if c in wide
        ]
        wide = wide.sort_values("sql")
        text += f"**{period.capitalize()} origins** ({selection['selected_variant']} variant):\n\n"
        arms = {m.label for m in ctx.config.models if not m.in_ladder}
        text += (
            md_table(
                ["model", *cols],
                [
                    [f"{m} (gate arm)" if m in arms else m, *[wide.loc[m, c] for c in cols]]
                    for m in wide.index
                ],
                4,
            )
            + "\n\n"
        )
    conf = h3.get("confirmation", {})
    if conf.get("best_minus_baseline"):
        rows = [[m, _ci(v)] for m, v in conf["all_models_minus_baseline"].items()]
        text += (
            f"H3: per-SKU SQL difference vs `{h3['baseline']}` on confirmation origins "
            f"(mean, 95% bootstrap CI over SKUs):\n\n" + md_table(["model", "SQL - baseline"], rows)
        )
        text += "\n\nSkill score and win rate vs the baseline (confirmation):\n\n" + md_table(
            ["model", "skill score", "win rate", "SKUs"],
            [[r["model"], r["skill_score"], r["win_rate"], r["n_skus"]] for r in conf["skill_and_win_rate"]],
        )
        dm = conf.get("dm_hln", [])
        if dm:
            text += "\n\nSupplementary DM-HLN (best vs baseline, one-sided, confirmation):\n\n" + md_table(
                ["h", "origins", "status", "statistic", "p"],
                [[d["h"], d["n_origins"], d["status"], d.get("statistic"), d.get("p_value")] for d in dm],
            )
    text += (
        f"\n\n**H3 {'met' if h3['pass'] else 'not met'}** ({h3['criterion']}); best = `{h3['best_model']}`."
    )
    wilcoxon_path = ctx.root / "scoring" / "wilcoxon.parquet"
    if wilcoxon_path.exists():
        w = pd.read_parquet(wilcoxon_path)
        if not w.empty:
            w = w.loc[(w["period"] == "confirmation") & (w["cls"] == "all")]
            text += "\n\nWilcoxon signed-rank, Holm-corrected (confirmation, all classes):\n\n" + md_table(
                ["model a", "model b", "n", "median diff", "p", "p Holm", "reject"],
                w[["model_a", "model_b", "n", "median_diff", "p_value", "p_holm", "reject"]]
                .to_numpy()
                .tolist(),
                4,
            )
    return text


def _section_h2(ctx: RunContext) -> str:
    h2 = _load(ctx.root / "scoring" / "h2.json")
    if h2 is None:
        return "Stage `scoring` has not run."
    rows = [[w, v["nominal"], _ci(v["coverage"]), v["pass"]] for w, v in h2["champion"].items()]
    text = md_table(["interval", "nominal", "coverage [95% CI]", "within ±3 pp"], rows)
    unc = []
    for model, entry in h2["uncalibrated"].items():
        if entry.get("status") == "unavailable":
            unc.append([model, "unavailable", None, None])
            continue
        for width, values in entry.items():
            unc.append([model, width, values["coverage"], values["miss_pp"]])
    text += "\n\nUncalibrated (`none`) coverage on confirmation origins:\n\n" + md_table(
        ["model", "interval", "coverage", "miss (pp)"], unc
    )
    return text + f"\n\n**H2 {'met' if h2['pass'] else 'not met'}** ({h2['criterion']})."


def _section_h1(ctx: RunContext) -> str:
    h1 = _load(ctx.root / "decisions" / "h1.json")
    matched_path = ctx.root / "decisions" / "matched.parquet"
    if h1 is None or not matched_path.exists():
        return "Stage `decisions` has not run."
    matched = pd.read_parquet(matched_path)
    text = md_table(
        [
            "tenant",
            "champion",
            "N",
            "rule on-hand",
            "rule fill",
            "policy fill",
            "difference",
            "95% CI",
            "resamples in range",
        ],
        [
            [
                r.tenant,
                r.model,
                r.cover_weeks,
                r.merchant_average_on_hand,
                r.merchant_fill_rate,
                r.policy_fill_rate,
                r.difference,
                f"[{fmt(r.ci_low, 4)}, {fmt(r.ci_high, 4)}]",
                r.n_resamples_in_range,
            ]
            for r in matched.itertuples()
        ],
        4,
    )
    text += f"\n\n**H1 {'met' if h1['pass'] else 'not met'}** ({h1['criterion']}). Per tenant: " + ", ".join(
        f"{t}: {'met' if v['pass'] else 'not met'}" for t, v in h1["tenants"].items()
    )
    return text + "\n\n![frontiers](figures/frontiers.png)"


def _section_h4(ctx: RunContext) -> str:
    h4 = _load(ctx.root / "gate" / "h4.json")
    if h4 is None:
        return "Stage `gate` has not run."
    rows = []
    for group, g in h4["groups"].items():
        if g["status"] != "ok":
            rows.append([group, g["n_origins"], g["n_skus"], g["status"], None, None, None, None, None])
            continue
        power = {p["improvement"]: p["power"] for p in g["power"]}
        lineage = g["lineage"]
        fw = lineage["results"][0]["rate"] if lineage.get("status") == "ok" else None
        rows.append(
            [
                group,
                g["n_origins"],
                g["n_skus"],
                f"{g['aa']['promotions']}/{g['aa']['n_replays']}",
                g["aa"]["ci95"][1],
                g["aa"]["upper_one_sided_95"],
                fw,
                power.get(0.05),
                power.get(0.1),
            ]
        )
    text = md_table(
        [
            "group",
            "origins",
            "SKUs",
            "A/A promotions (look 1)",
            "CP upper (two-sided 95%, D8)",
            "CP upper (one-sided 95%)",
            "lineage any-look rate",
            "power 5%",
            "power 10%",
        ],
        rows,
        4,
    )
    return text + f"\n\n**H4 {'met' if h4['pass'] else 'not met'}** ({h4['criterion']})."


def _section_h5(ctx: RunContext) -> str:
    h5 = _load(ctx.root / "ops" / "h5.json")
    if h5 is None:
        return "Stage `ops` has not run."
    faults = h5["ingest_faults"]
    rows = [
        [
            f,
            v["caught_trials"],
            v["trials"],
            v["rows_injected"],
            v["rows_caught"],
            v["files_rejected"],
            v["collateral_rows"],
        ]
        for f, v in faults["faults"].items()
    ]
    text = md_table(
        [
            "fault",
            "caught trials",
            "trials",
            "rows injected",
            "rows caught",
            "files rejected",
            "collateral rows (beyond the clean upload)",
        ],
        rows,
    )
    clean = faults["clean_upload"]
    text += f"\n\nClean upload: {clean['rows']:,} rows, {clean['quarantined_rows']:,} quarantined."
    cycle = h5["weekly_cycle"]
    steps = cycle.get("steps", list(cycle["timings_seconds"]))
    text += (
        f"\n\nWeekly cycle (tenant {cycle['tenant']}, {cycle['model']}, {cycle['n_skus']} SKUs): "
        + ", ".join(f"{k} {cycle['timings_seconds'][k]:.2f}s" for k in steps)
        + f"; peak RSS {cycle['peak_rss_bytes'] / 2**20:.0f} MiB; CPUs {cycle['host']['cpu_count']}, load "
        f"{cycle['host']['load_average_start']}."
    )
    return (
        text + f"\n\nRollback: {h5['rollback']['status']} ({h5['rollback']['reason']}).\n\n"
        f"**H5 ingest part {'met' if h5['pass_ingest'] else 'not met'}** ({faults['criterion']})."
    )


def run_report(ctx: RunContext) -> Path:
    manifest = ctx.rebuild_manifest()
    with ctx.stage("report") as record:
        out = ctx.stage_dir("report")
        figures = out / "figures"
        figures.mkdir(exist_ok=True)
        smoke = ctx.config.mode == "smoke"
        blockers = not_a_result(manifest["deviations"])
        banner = (
            "SMOKE RUN - plumbing check, not a result"
            if smoke
            else ("NOT THE PRE-REGISTERED EXPERIMENT - see deviations" if blockers else None)
        )
        frontier_path = ctx.root / "decisions" / "frontier.parquet"
        if frontier_path.exists():
            figure_frontiers(pd.read_parquet(frontier_path), figures / "frontiers.png", banner)
        champions = _load(ctx.root / "scoring" / "champions.json")
        metrics_path = ctx.root / "scoring" / "metrics.parquet"
        if champions and metrics_path.exists():
            figure_coverage(
                pd.read_parquet(metrics_path), champions["pooled_champion"], figures / "coverage.png", banner
            )
        pit_path = ctx.root / "scoring" / "pit.parquet"
        if pit_path.exists() and not pd.read_parquet(pit_path).empty:
            figure_pit(pd.read_parquet(pit_path), figures / "pit.png", banner)
        parts = [f"# Experiment report: run `{ctx.run_id}`", ""]
        if smoke:
            parts += [
                "> **Smoke run.** Tiny panel, few origins and resamples"
                + (
                    ", synthetic input"
                    if any(d["kind"] == "synthetic_input" for d in manifest["deviations"])
                    else ""
                )
                + ". These numbers check the plumbing and are not experimental results.",
                "",
            ]
        elif blockers:
            parts += [
                "> **Not the pre-registered experiment.** This run departs from the frozen protocol "
                f"(deviations {', '.join(f'`{b}`' for b in blockers)}). Its numbers are not experimental "
                "results and `publish` refuses it.",
                "",
            ]
        parts += [
            f"Config `{manifest['config_name']}` (hash `{manifest['config_hash'][:12]}`), mode "
            f"`{manifest['mode']}`, "
            f"created {manifest['created_at']}. Protocol: docs/experiments/PREREGISTRATION.md.",
            "",
            "## Deviations from the pre-registration",
            "",
            _section_deviations(manifest),
            "",
            "## Data (§2)",
            "",
            _section_data(ctx),
            "",
            "## Models and calibration (§4-§6, H3)",
            "",
            _section_models(ctx),
            "",
            "![coverage](figures/coverage.png)" if (figures / "coverage.png").exists() else "",
            "",
            "## H2: calibration",
            "",
            _section_h2(ctx),
            "",
            "![pit](figures/pit.png)" if (figures / "pit.png").exists() else "",
            "",
            "## H1: decisions at matched inventory (§7)",
            "",
            _section_h1(ctx),
            "",
            "## H4: promotion gate",
            "",
            _section_h4(ctx),
            "",
            "## H5: operations",
            "",
            _section_h5(ctx),
            "",
            "## Runtime, hardware and load",
            "",
            _section_runtime(ctx),
            "",
        ]
        report_path = out / "report.md"
        report_path.write_text("\n".join(parts).rstrip() + "\n", encoding="utf-8")
        ctx.add_output(record, report_path)
        for png in sorted(figures.glob("*.png")):
            ctx.add_output(record, png)
        print(f"report: {report_path}")
    return report_path
