/**
 * The evidence report's sentences and caveats, generated from the backtest summary. Every number in them
 * comes from the server; nothing is rounded into a claim the data doesn't support (PRD non-goals: no
 * claims about realised savings, simulated figures are labelled).
 */
import { formatInteger, formatPercent } from "../../lib/format";
import {
  coverageReading,
  explainDifference,
  formatPoints,
  formatUnits,
  signed,
  verdict,
  originCount,
} from "../product/format";
import { familyLabel, sentence, skipReasonLabel } from "../product/labels";
import type { BacktestSummary, DecisionSummary } from "../product/types";

function weeksText(n: number): string {
  return `${n}-week`;
}

export function ruleName(
  decision: Pick<DecisionSummary, "merchant_cover_weeks" | "merchant_lookback_weeks">,
): string {
  return `your ${weeksText(decision.merchant_cover_weeks)} rule`;
}

export interface Statement {
  /** The main sentence. */
  text: string;
  /** What the confidence interval means, in plain language. */
  confidence: string;
}

/** "At the same stock as your rule, the policy fills X% vs Y%." */
export function fillStatement(decision: DecisionSummary): Statement | null {
  const matched = decision.fill_rate_at_matched_inventory;
  const ruleInventory = decision.inventory_at_matched_fill.rule;
  if (matched.policy === null || matched.rule === null) return null;
  const stock =
    ruleInventory === null
      ? ""
      : ` (${formatUnits(ruleInventory)} units on hand per SKU on average)`;
  return {
    text: `At the same average stock as ${ruleName(decision)}${stock}, Stockwright's policy would have filled ${formatPercent(
      matched.policy,
    )} of demand, against ${formatPercent(matched.rule)} for the rule: ${formatPoints(
      matched.difference.estimate ?? matched.policy - matched.rule,
    )}.`,
    confidence: explainDifference(matched.difference, (v) => formatPoints(v), {
      subject: "the difference in fill rate",
    }),
  };
}

/** "To fill as much as your rule, the policy needs N units instead of M." */
export function inventoryStatement(decision: DecisionSummary): Statement | null {
  const matched = decision.inventory_at_matched_fill;
  const fill = decision.fill_rate_at_matched_inventory.rule;
  if (matched.policy === null || matched.rule === null) return null;
  const change =
    matched.relative_change === null
      ? ""
      : ` (${signed(matched.relative_change, (v) => formatPercent(v, { digits: 0 }))})`;
  return {
    text: `To fill as much demand as ${ruleName(decision)}${fill === null ? "" : ` (${formatPercent(fill)})`}, the policy needed ${formatUnits(
      matched.policy,
    )} units on hand per SKU on average instead of ${formatUnits(matched.rule)}${change}.`,
    confidence: explainDifference(matched.difference, (v) => `${signed(v, formatUnits)} units`, {
      positiveIsBetter: false,
      subject: "the change in average stock per SKU",
    }),
  };
}

function capitalise(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export type CaveatTone = "warning" | "info";

export interface Caveat {
  id: string;
  tone: CaveatTone;
  text: string;
}

/** Thresholds for the generated caveats. */
export const CAVEAT_LIMITS = {
  /** Fewer SKUs than this: small sample. */
  minSkus: 30,
  /** A fill-rate difference interval wider than this (in ratio units, 0.1 = 10 points) is "wide". */
  wideFillInterval: 0.1,
  /** A loss interval wider than this fraction of its estimate is "wide". */
  wideLossInterval: 0.5,
};

/** The caveats a reader should see before acting on the report, most important first. */
export function buildCaveats(summary: BacktestSummary): Caveat[] {
  const caveats: Caveat[] = [];
  const { data, decision, headline } = summary;

  const windows = originWindows(data);
  caveats.push(
    windows.split
      ? {
          id: "selection",
          tone: "info",
          text: `${familyLabel(headline.best_model)} was selected on ${originCount(windows.selection)} and evaluated on ${originCount(windows.evaluation, "held-out ")}: every accuracy and stock figure in this report comes from the held-out origins, which the choice of model never saw. The promotion gate tests the model on the same held-out origins before it can drive orders.`,
        }
      : {
          // Summaries written before the selection/evaluation split: the choice and the scores share weeks.
          id: "selection",
          tone: "info",
          text: `The best model (${familyLabel(headline.best_model)}) was chosen on the same ${data.scored_origins.length} weeks it is scored on, so its accuracy figures are somewhat optimistic. The promotion gate tests it again before it can drive orders.`,
        },
  );

  if (decision) {
    caveats.push({
      id: "simulated",
      tone: "info",
      text: `The stock comparison is a simulation on your history (${formatInteger(decision.skus)} SKUs over ${formatInteger(
        decision.weeks,
      )} weeks, unmet demand lost, weekly review), not a record of real results.`,
    });
  }

  if (data.skus < CAVEAT_LIMITS.minSkus) {
    caveats.push({
      id: "small_sample",
      tone: "warning",
      text: `Only ${formatInteger(data.skus)} SKUs had enough history to be scored. Results from a small sample can change a lot as more data arrives.`,
    });
  }

  if (data.skus_excluded > 0) {
    const reasons = Object.entries(data.excluded_reasons)
      .filter(([, n]) => n > 0)
      .map(([code, n]) => `${formatInteger(n)} ${skipReasonLabel(code).toLowerCase()}`)
      .join(", ");
    caveats.push({
      id: "excluded",
      tone: "info",
      text: `${formatInteger(data.skus_excluded)} SKUs were left out of the backtest${reasons ? ` (${reasons})` : ""}.`,
    });
  }

  if (!decision) {
    caveats.push({
      id: "no_decision",
      tone: "warning",
      text: "The stock comparison with your rule was skipped, so this report shows forecast accuracy only.",
    });
  } else {
    const fill = decision.fill_rate_at_matched_inventory;
    if (fill.difference.estimate === null) {
      caveats.push({
        id: "no_match",
        tone: "warning",
        text: `${capitalise(ruleName(decision))} keeps stock outside the range the policy reached, so fill rates can't be compared at the same stock level.`,
      });
    } else {
      const { ci_low: lo, ci_high: hi } = fill.difference;
      if (lo !== null && hi !== null && hi - lo > CAVEAT_LIMITS.wideFillInterval) {
        caveats.push({
          id: "wide_fill",
          tone: "warning",
          text: `The fill-rate difference is uncertain: its confidence interval spans ${formatPoints(hi - lo).replace(/^\+/, "")}. More SKUs or more weeks of history would narrow it.`,
        });
      }
      if (verdict(fill.difference) === "unclear") {
        caveats.push({
          id: "no_clear_gain",
          tone: "warning",
          text: "On this history the fill-rate difference could be zero: the data don't show a clear gain over your rule at the same stock.",
        });
      }
      if (verdict(fill.difference) === "worse") {
        caveats.push({
          id: "worse",
          tone: "warning",
          text: "On this history the policy filled less demand than your rule at the same stock. Don't switch on this evidence.",
        });
      }
    }
    const simulatedCosts = decision.cost_source.simulated ?? 0;
    if (simulatedCosts > 0) {
      caveats.push({
        id: "simulated_costs",
        tone: "info",
        text: `${formatInteger(simulatedCosts)} SKUs have no unit cost, so their costs are simulated at 60% of the recent price. Add costs on the products upload for real figures.`,
      });
    }
    const defaultLeadTimes = decision.lead_time_source.default ?? 0;
    if (defaultLeadTimes > 0) {
      caveats.push({
        id: "default_lead_times",
        tone: "info",
        text: `${formatInteger(defaultLeadTimes)} SKUs use the organisation's default lead time.`,
      });
    }
  }

  const sql = headline.sql;
  if (
    sql.estimate !== null &&
    sql.ci_low !== null &&
    sql.ci_high !== null &&
    sql.estimate > 0 &&
    (sql.ci_high - sql.ci_low) / sql.estimate > CAVEAT_LIMITS.wideLossInterval
  ) {
    caveats.push({
      id: "wide_loss",
      tone: "warning",
      text: "The forecast-error estimate has a wide confidence interval; accuracy differences between models may not hold up.",
    });
  }

  if (headline.relative_skill !== null && headline.relative_skill <= 0) {
    caveats.push({
      id: "no_skill",
      tone: "warning",
      text: `The best model did not beat the ${familyLabel(headline.benchmark).toLowerCase()} benchmark on average.`,
    });
  } else if (verdict(headline.skill_vs_benchmark) === "unclear") {
    caveats.push({
      id: "skill_unclear",
      tone: "warning",
      text: `The accuracy gain over the ${familyLabel(headline.benchmark).toLowerCase()} benchmark is within the noise on this history.`,
    });
  }

  for (const [level, interval] of [
    [0.8, headline.coverage_80],
    [0.95, headline.coverage_95],
  ] as const) {
    const reading = coverageReading(interval, level);
    if (reading === "too_narrow" || reading === "too_wide") {
      caveats.push({
        id: `coverage_${level * 100}`,
        tone: "warning",
        text: `The ${formatPercent(level, { digits: 0 })} intervals covered ${formatPercent(interval.estimate)} of actual weeks, ${
          reading === "too_narrow" ? "less" : "more"
        } than they should; treat the ${reading === "too_narrow" ? "low and high ends with caution" : "intervals as cautious"}.`,
      });
    }
  }

  for (const [family, reason] of Object.entries(summary.unavailable)) {
    caveats.push({
      id: `unavailable_${family}`,
      tone: "info",
      text: `${familyLabel(family)} didn't run: ${reason}.`.replace(/\.\.$/, "."),
    });
  }

  // The server also notes simulated costs and default lead times; the counted caveats above cover those.
  const covered = /^(unit costs missing|skus without a lead time)/i;
  const notes = [...(summary.notes ?? []), ...(decision?.notes ?? [])].filter(
    (n) => !covered.test(n.trim()),
  );
  for (const [index, note] of notes.entries()) {
    caveats.push({ id: `note_${index}`, tone: "info", text: sentence(note) });
  }

  return caveats;
}

export interface OriginWindows {
  /** Whether the model was chosen on separate origins from the ones it is scored on. */
  split: boolean;
  selection: number;
  evaluation: number;
  warmup: number;
}

/**
 * How the backtest's forecast origins were used: warm-up (calibration only), selection (choosing the
 * model) and evaluation (held out; every reported figure). Older summaries have no selection window.
 */
export function originWindows(data: BacktestSummary["data"]): OriginWindows {
  const selection = data.selection_origins?.length ?? 0;
  const evaluation = (data.evaluation_origins ?? []).length || data.scored_origins.length;
  return {
    split: selection > 0,
    selection,
    evaluation,
    warmup: Math.max(0, data.origins.length - selection - evaluation),
  };
}

/** "Selected on 6 origins, evaluated on 12 held-out origins", or null for a summary without the split. */
export function selectionStatement(data: BacktestSummary["data"]): string | null {
  const windows = originWindows(data);
  if (!windows.split) return null;
  return `Selected on ${originCount(windows.selection)}, evaluated on ${originCount(windows.evaluation, "held-out ")}`;
}
