/**
 * Reading an order line's explanation (proposed_order_lines.details, written by services/orders.py) and
 * a proposal's totals. Both are free-form JSON in the API schema; these accessors tolerate missing keys.
 */
import { booleanAt, countsAt, numberAt, stringAt } from "../product/format";
import type { ProposalLine } from "../product/types";

export interface Rounding {
  shortfall: number | null;
  moq: number;
  casePack: number;
  afterRounding: number | null;
  budgetTrimmed: boolean;
}

export function rounding(line: ProposalLine): Rounding {
  const d = line.details;
  return {
    shortfall: numberAt(d, "rounding", "shortfall_units"),
    moq: numberAt(d, "rounding", "moq") ?? 1,
    casePack: numberAt(d, "rounding", "case_pack") ?? 1,
    afterRounding: numberAt(d, "rounding", "after_rounding"),
    budgetTrimmed: booleanAt(d, "rounding", "budget_trimmed") ?? false,
  };
}

export type NoteId =
  "moq" | "case_pack" | "budget" | "simulated_cost" | "default_lead_time" | "extrapolated";

export interface LineNote {
  id: NoteId;
  label: string;
  text: string;
}

/**
 * Why the quantity differs from the raw shortfall (order-up-to minus inventory position): raised to the
 * minimum order, rounded up to whole cases, trimmed to fit the budget; plus input caveats.
 */
export function lineNotes(line: ProposalLine): LineNote[] {
  const notes: LineNote[] = [];
  const r = rounding(line);
  const needed = r.shortfall === null ? null : Math.max(0, Math.ceil(r.shortfall - 1e-9));
  if (needed !== null && needed > 0 && r.afterRounding !== null) {
    if (r.moq > 1 && needed < r.moq && r.afterRounding >= r.moq) {
      notes.push({
        id: "moq",
        label: `MOQ ${r.moq}`,
        text: `Needed ${needed}, raised to the minimum order quantity of ${r.moq}.`,
      });
    }
    const afterMoq = Math.max(needed, r.moq);
    if (r.casePack > 1 && r.afterRounding > afterMoq) {
      notes.push({
        id: "case_pack",
        label: `Cases of ${r.casePack}`,
        text: `Rounded up to whole cases of ${r.casePack} (${r.afterRounding / r.casePack} ${r.afterRounding / r.casePack === 1 ? "case" : "cases"}).`,
      });
    }
  }
  if (r.budgetTrimmed) {
    notes.push({
      id: "budget",
      label: "Trimmed for budget",
      text: `Cut from ${r.afterRounding ?? "?"} to ${line.quantity} units to stay within the budget, where each unit of spend helps fill rate least.`,
    });
  }
  if (stringAt(line.details, "cost_source") === "simulated") {
    notes.push({
      id: "simulated_cost",
      label: "Simulated cost",
      text: "No unit cost on file: the cost is simulated as 60% of the recent selling price.",
    });
  }
  if (stringAt(line.details, "lead_time", "source") === "default") {
    notes.push({
      id: "default_lead_time",
      label: "Default lead time",
      text: "No lead time on file for this SKU: the organisation's default is used.",
    });
  }
  if (booleanAt(line.details, "extrapolated_beyond_horizon")) {
    notes.push({
      id: "extrapolated",
      label: "Beyond forecast horizon",
      text: "Lead time plus review period reaches past the forecast horizon; the last forecast week is repeated for the weeks beyond it.",
    });
  }
  return notes;
}

export interface RuleComparison {
  coverWeeks: number | null;
  lookbackWeeks: number | null;
  orderUpTo: number | null;
  quantity: number | null;
  fillRate: number | null;
  cost: number | null;
}

export function ruleComparison(line: ProposalLine): RuleComparison {
  const d = line.details;
  return {
    coverWeeks: numberAt(d, "rule", "cover_weeks"),
    lookbackWeeks: numberAt(d, "rule", "lookback_weeks"),
    orderUpTo: numberAt(d, "rule", "order_up_to"),
    quantity: numberAt(d, "rule", "quantity"),
    fillRate: numberAt(d, "rule", "expected_fill_rate"),
    cost: numberAt(d, "rule", "order_cost"),
  };
}

/** Protection-demand quantiles ("0.5", "0.8", ...) as sorted [probability, units] pairs. */
export function protectionQuantiles(line: ProposalLine): [number, number][] {
  return Object.entries(countsAt(line.details, "protection_demand"))
    .map(([key, value]): [number, number] => [Number(key), value])
    .filter(([p]) => Number.isFinite(p))
    .sort((a, b) => a[0] - b[0]);
}

export interface Totals {
  currency: string | null;
  orderWeek: string | null;
  forecastOrigin: string | null;
  serviceLevel: number | null;
  reviewPeriodWeeks: number | null;
  budgetCap: number | null;
  budgetBinding: boolean;
  lines: number | null;
  linesOrdered: number | null;
  units: number | null;
  orderCost: number | null;
  unconstrainedCost: number | null;
  expectedFillRate: number | null;
  holdingCost: number | null;
  lostSalesCost: number | null;
  simulatedCosts: boolean;
  rule: {
    coverWeeks: number | null;
    lookbackWeeks: number | null;
    units: number | null;
    cost: number | null;
    fillRate: number | null;
  };
  skippedCount: number;
  skippedByReason: Record<string, number>;
}

export function readTotals(totals: unknown): Totals {
  return {
    currency: stringAt(totals, "currency"),
    orderWeek: stringAt(totals, "order_week"),
    forecastOrigin: stringAt(totals, "forecast_origin"),
    serviceLevel: numberAt(totals, "service_level"),
    reviewPeriodWeeks: numberAt(totals, "review_period_weeks"),
    budgetCap: numberAt(totals, "budget_cap"),
    budgetBinding: booleanAt(totals, "budget_binding") ?? false,
    lines: numberAt(totals, "lines"),
    linesOrdered: numberAt(totals, "lines_ordered"),
    units: numberAt(totals, "units"),
    orderCost: numberAt(totals, "order_cost"),
    unconstrainedCost: numberAt(totals, "unconstrained_order_cost"),
    expectedFillRate: numberAt(totals, "expected_fill_rate"),
    holdingCost: numberAt(totals, "expected_holding_cost"),
    lostSalesCost: numberAt(totals, "expected_lost_sales_cost"),
    simulatedCosts: booleanAt(totals, "simulated_costs") ?? false,
    rule: {
      coverWeeks: numberAt(totals, "rule", "cover_weeks"),
      lookbackWeeks: numberAt(totals, "rule", "lookback_weeks"),
      units: numberAt(totals, "rule_comparison", "units"),
      cost: numberAt(totals, "rule_comparison", "order_cost"),
      fillRate: numberAt(totals, "rule_comparison", "expected_fill_rate"),
    },
    skippedCount: numberAt(totals, "skipped_count") ?? 0,
    skippedByReason: countsAt(totals, "skipped_by_reason"),
  };
}
