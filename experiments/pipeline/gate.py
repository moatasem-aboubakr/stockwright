"""Stage ``gate``: A/A false-promotion rate and power of the promotion gate on real losses (PREREG H4).

The loss matrices are the per-origin SKU SQL (averaged over horizons, selected calibration variant) of two
equally good arms, ``gate.arm_a`` and ``gate.arm_b`` (LightGBM with two seeds), over the development and
confirmation origins. Per tenant and pooled over tenants:

- the observed gate decision (arm A as champion, arm B as challenger, look 1);
- ``aa_replay``: >= 500 replays with per-SKU random arm swaps at look 1 (alpha_1 = 0.025); the promotion rate,
  its two-sided 95 % and one-sided 95 % upper Clopper-Pearson bounds, against the pre-registered 5 % ceiling;
- ``power_curve`` for injected 5 % and 10 % SQL improvements (same swaps and bootstrap streams);
- a lineage replay: looks k = 1, 2, ... on growing windows of origins, each at alpha_k = alpha * 2^-k; the
  share of replays promoted at any look (family-wise rate) and the any-look power.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from experiments.pipeline.config import GateConfig
from experiments.pipeline.deviations import Deviation
from experiments.pipeline.runctx import RunContext, json_safe, write_json, write_parquet
from experiments.pipeline.scoring import load_scoring
from stockwright.ml.gate import aa_replay, gate_test, power_curve
from stockwright.ml.stats import clopper_pearson


def loss_matrices(
    losses: pd.DataFrame, arm_a: str, arm_b: str, variant: str
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """(T, n) loss matrices of the two arms on their common SKUs, origins sorted; NaN marks unscored cells."""
    sel = losses.loc[(losses["variant"] == variant) & losses["model"].isin([arm_a, arm_b])]
    wide = sel.pivot_table(index="origin", columns=["model", "tenant", "sku"], values="sql", aggfunc="first")
    wide = wide.sort_index()
    a = wide[arm_a] if arm_a in wide.columns.get_level_values(0) else pd.DataFrame()
    b = wide[arm_b] if arm_b in wide.columns.get_level_values(0) else pd.DataFrame()
    common = a.columns.intersection(b.columns)
    return (
        a[common].to_numpy(dtype=np.float64),
        b[common].to_numpy(dtype=np.float64),
        ["/".join(str(part) for part in key) for key in common],
    )


def lineage_replay(
    loss_a: np.ndarray,
    loss_b: np.ndarray,
    improvements: tuple[float, ...],
    gate: GateConfig,
    rng: np.random.Generator,
) -> dict[str, Any]:
    """Share of replays promoted at any look of a lineage (looks on growing origin windows)."""
    n_origins = loss_a.shape[0]
    windows = list(range(gate.lineage_first_window, n_origins + 1, gate.lineage_step))
    if not windows:
        return {"status": "not_evaluable", "reason": "fewer origins than the first lineage window"}
    effects = (0.0, *improvements)
    any_promoted = np.zeros(len(effects), dtype=np.int64)
    first_look = np.zeros((len(effects), len(windows)), dtype=np.int64)
    for child in rng.spawn(gate.n_replays):
        swap = child.random(loss_a.shape[1]) < 0.5
        champion = np.where(swap, loss_b, loss_a)
        challenger = np.where(swap, loss_a, loss_b)
        seeds = [int(s) for s in child.integers(0, 2**63 - 1, size=len(windows))]
        for e, effect in enumerate(effects):
            for k, window in enumerate(windows):
                result = gate_test(
                    champion[:window],
                    challenger[:window] * (1.0 - effect),
                    look=k + 1,
                    alpha=gate.alpha,
                    block=gate.block,
                    n_boot=gate.n_boot,
                    seed=seeds[k],
                )
                if result.decision == "promote":
                    any_promoted[e] += 1
                    first_look[e, k] += 1
                    break
    rows = []
    for e, effect in enumerate(effects):
        k = int(any_promoted[e])
        rows.append(
            {
                "improvement": effect,
                "promotions": k,
                "rate": k / gate.n_replays,
                "ci95": clopper_pearson(k, gate.n_replays, 0.95),
                "upper_one_sided_95": clopper_pearson(k, gate.n_replays, 0.90)[1],
                "first_promoting_look": first_look[e].tolist(),
            }
        )
    return {
        "status": "ok",
        "windows": windows,
        "alphas": [gate.alpha * 2.0 ** -(k + 1) for k in range(len(windows))],
        "results": rows,
    }


def evaluate(
    loss_a: np.ndarray, loss_b: np.ndarray, gate: GateConfig, ctx: RunContext, key: str
) -> dict[str, Any]:
    n_origins, n_skus = loss_a.shape
    entry: dict[str, Any] = {"n_origins": n_origins, "n_skus": n_skus}
    if n_skus == 0 or n_origins < 2 * gate.block:
        entry.update(status="not_evaluable", reason=f"need >= {2 * gate.block} origins and >= 1 SKU")
        return entry
    observed = gate_test(
        loss_a,
        loss_b,
        look=1,
        alpha=gate.alpha,
        block=gate.block,
        n_boot=gate.n_boot,
        seed=ctx.rng("gate", key),
    )
    aa = aa_replay(
        loss_a,
        loss_b,
        gate.n_replays,
        ctx.rng("aa", key),
        look=1,
        alpha=gate.alpha,
        block=gate.block,
        n_boot=gate.n_boot,
    )
    power = power_curve(
        loss_a,
        loss_b,
        list(gate.improvements),
        gate.n_replays,
        ctx.rng("aa", key),
        look=1,
        alpha=gate.alpha,
        block=gate.block,
        n_boot=gate.n_boot,
    )
    upper = clopper_pearson(aa.promotions, aa.n_replays, 0.90)[1]
    entry.update(
        status="ok",
        observed={
            "statistic": observed.statistic,
            "p_value": observed.p_value,
            "alpha_k": observed.alpha_k,
            "decision": observed.decision,
            "ci": list(observed.ci),
        },
        aa={
            "n_replays": aa.n_replays,
            "promotions": aa.promotions,
            "rate": aa.rate,
            "ci95": list(aa.ci),
            "upper_one_sided_95": upper,
            "alpha_1": gate.alpha / 2.0,
            "pass": aa.rate <= gate.max_false_promotion_rate,
        },
        power=[
            {
                "improvement": float(imp),
                "promotions": int(k),
                "power": float(p),
                "ci95": [float(c[0]), float(c[1])],
            }
            for imp, k, p, c in zip(power.improvements, power.promotions, power.power, power.ci, strict=True)
        ],
        lineage=lineage_replay(loss_a, loss_b, gate.improvements, gate, ctx.rng("lineage", key)),
        mean_loss_a=float(np.nanmean(loss_a)),
        mean_loss_b=float(np.nanmean(loss_b)),
    )
    entry["p_values_aa"] = aa.p_values
    return entry


def run_gate(ctx: RunContext, *, force: bool = False) -> None:
    config = ctx.config
    gate = config.gate
    ctx.require("scoring")
    if ctx.is_complete("gate") and not force:
        print("gate: already complete (use --force to recompute)")
        return
    champions = load_scoring(ctx)["champions"]
    variant = champions["selected_variant"]
    losses = pd.read_parquet(ctx.root / "scoring" / "loss_by_origin.parquet")
    with ctx.stage("gate") as record:
        out = ctx.stage_dir("gate")
        result: dict[str, Any] = {"arm_a": gate.arm_a, "arm_b": gate.arm_b, "variant": variant, "groups": {}}
        p_rows = []
        groups = [*config.tenancy.tenants, "all"]
        for group in groups:
            subset = losses if group == "all" else losses.loc[losses["tenant"] == group]
            loss_a, loss_b, _ = loss_matrices(subset, gate.arm_a, gate.arm_b, variant)
            entry = evaluate(loss_a, loss_b, gate, ctx, group)
            for p in entry.pop("p_values_aa", []):
                p_rows.append({"group": group, "p_value": float(p)})
            result["groups"][group] = entry
            status = entry["status"]
            print(
                f"gate: {group}: {status}"
                + (f", A/A rate {entry['aa']['rate']:.3f}" if status == "ok" else "")
            )
            if status != "ok":
                record.deviate(
                    Deviation(
                        id=f"gate_not_evaluable_{group}",
                        kind="missing_output",
                        section="8 (H4)",
                        description=f"Gate replays for {group} could not run: {entry.get('reason')}.",
                    )
                )
        evaluated = [g for g in result["groups"].values() if g["status"] == "ok"]
        result["pass"] = bool(evaluated) and all(g["aa"]["pass"] for g in evaluated)
        result["criterion"] = (
            f"A/A promotion rate <= {gate.max_false_promotion_rate:g} over >= {gate.n_replays} "
            "replays per group"
        )
        write_json(out / "h4.json", json_safe(result))
        write_parquet(out / "aa_p_values.parquet", pd.DataFrame(p_rows, columns=["group", "p_value"]))
        for name in ("h4.json", "aa_p_values.parquet"):
            ctx.add_output(record, out / name)
        record.summary = {"h4_pass": result["pass"]}
