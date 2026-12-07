/**
 * What the promotion gate will do for a candidate, worked out from the registry and earlier gate
 * decisions (the server runs the test; these only explain it beforehand). Rules (stage-1 contract):
 *   - the candidate is compared with the current champion, or with the benchmark when there is none;
 *   - its evidence is stale if it was backtested against a different champion (409 stale_evidence);
 *   - each (champion, challenger) pair is tested once (409 gate_already_decided);
 *   - look k = 1 + earlier promote/keep decisions against the same champion, and the threshold is
 *     alpha_k = alpha / 2^k (alpha spending), so repeated attempts can't wear the gate down.
 */
import { numberAt } from "../product/format";
import type { GateDecision, ModelView } from "../product/types";

export interface GatePreview {
  reference: "champion" | "benchmark";
  champion: ModelView | null;
  stale: boolean;
  alreadyDecided: GateDecision | null;
  look: number;
  /** The overall alpha inferred from earlier decisions (alpha_k * 2^k); null without history. */
  alpha: number | null;
  alphaK: number | null;
  promotable: boolean;
}

function sameChampion(a: string | null, b: string | null): boolean {
  return (a ?? null) === (b ?? null);
}

export function inferAlpha(decisions: readonly GateDecision[]): number | null {
  const sample = decisions.find((d) => Number.isFinite(d.alpha_k) && d.look >= 1);
  return sample ? sample.alpha_k * 2 ** sample.look : null;
}

export function gatePreview(
  candidate: ModelView,
  models: readonly ModelView[],
  decisions: readonly GateDecision[],
): GatePreview {
  const champion = models.find((m) => m.stage === "champion") ?? null;
  const championId = champion?.id ?? null;
  const stale = champion !== null && candidate.parent_id !== champion.id;
  const alreadyDecided =
    decisions.find(
      (d) => d.challenger_id === candidate.id && sameChampion(d.champion_id, championId),
    ) ?? null;
  const look =
    1 +
    decisions.filter(
      (d) =>
        (d.outcome === "promote" || d.outcome === "keep") &&
        sameChampion(d.champion_id, championId),
    ).length;
  const alpha = inferAlpha(decisions);
  return {
    reference: champion ? "champion" : "benchmark",
    champion,
    stale,
    alreadyDecided,
    look,
    alpha,
    alphaK: alpha === null ? null : alpha / 2 ** look,
    promotable:
      (candidate.stage === "candidate" || candidate.stage === "shadow") &&
      !stale &&
      alreadyDecided === null,
  };
}

/** The candidate's backtest metrics (model_versions.metrics, written by the backtest job). */
export function modelMetrics(model: ModelView) {
  const m = model.metrics;
  const ci = m && Array.isArray(m.sql_ci) ? (m.sql_ci as unknown[]) : [];
  return {
    sql: numberAt(m, "sql"),
    sqlLow: typeof ci[0] === "number" ? ci[0] : null,
    sqlHigh: typeof ci[1] === "number" ? ci[1] : null,
    coverage80: numberAt(m, "coverage_80"),
    coverage95: numberAt(m, "coverage_95"),
    skill: numberAt(m, "skill_vs_benchmark"),
    relativeSkill: numberAt(m, "relative_skill"),
    benchmark: m && typeof m.benchmark === "string" ? m.benchmark : null,
    backtestId: m && typeof m.backtest_id === "string" ? m.backtest_id : null,
    skus: numberAt(m, "n_skus"),
  };
}
