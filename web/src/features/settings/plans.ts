import type { Plan } from "../../api/types";

export const PLAN_LABELS: Record<Plan, string> = {
  free: "Free",
  team: "Team",
  business: "Business",
};

/** Entitlement keys from GET /billing, in display order. */
export const ENTITLEMENT_LABELS: Record<string, { label: string; unit: string }> = {
  skus: { label: "SKUs", unit: "SKUs" },
  members: { label: "Members", unit: "members" },
  backtests_per_month: { label: "Backtests this month", unit: "backtests" },
  api_keys: { label: "API keys", unit: "active keys" },
};

/** Metered usage keys for the current period. */
export const METERED_LABELS: Record<string, string> = {
  backtest_runs: "Backtest runs",
  forecast_runs: "Forecast runs",
  rows_ingested: "Rows ingested",
};

export function planLabel(plan: string): string {
  return plan in PLAN_LABELS ? PLAN_LABELS[plan as Plan] : plan;
}
