/** The onboarding checklist, derived from real API state (uploads, supply settings, backtests). */
import type { BacktestView, SupplySettings, UploadKind, UploadView } from "../product/types";

export type StepId = "orders" | "products" | "inventory" | "supply" | "backtest";
export type StepState = "done" | "in_progress" | "failed" | "todo";

export interface StepStatus {
  id: StepId;
  state: StepState;
}

function uploadState(uploads: readonly UploadView[], kind: UploadKind): StepState {
  const ofKind = uploads.filter((u) => u.kind === kind);
  if (ofKind.some((u) => u.status === "accepted")) return "done";
  if (ofKind.some((u) => u.status === "pending" || u.status === "processing")) return "in_progress";
  if (ofKind.some((u) => u.status === "rejected")) return "failed";
  return "todo";
}

/**
 * Settings that were never saved come back with `updated_at: null` (the server's defaults); the step is
 * done once an admin has saved them, which confirms the merchant's N-weeks rule.
 */
function supplyState(supply: SupplySettings | undefined): StepState {
  return supply?.updated_at ? "done" : "todo";
}

function backtestState(backtests: readonly BacktestView[]): StepState {
  if (backtests.some((b) => b.status === "succeeded")) return "done";
  if (backtests.some((b) => b.status === "queued" || b.status === "running")) return "in_progress";
  if (backtests.some((b) => b.status === "failed")) return "failed";
  return "todo";
}

export function checklist(
  uploads: readonly UploadView[],
  supply: SupplySettings | undefined,
  backtests: readonly BacktestView[],
): StepStatus[] {
  return [
    { id: "orders", state: uploadState(uploads, "orders") },
    { id: "products", state: uploadState(uploads, "products") },
    { id: "inventory", state: uploadState(uploads, "inventory") },
    { id: "supply", state: supplyState(supply) },
    { id: "backtest", state: backtestState(backtests) },
  ];
}

export function completed(steps: readonly StepStatus[]): number {
  return steps.filter((step) => step.state === "done").length;
}
