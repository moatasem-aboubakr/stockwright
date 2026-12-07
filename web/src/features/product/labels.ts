/**
 * Plain-language names for the codes the API returns (reason codes, classes, stages, statuses). Unknown
 * codes fall back to a readable version of the code, so a new server value never shows as blank.
 */
import type { BadgeTone } from "../../components/Badge";
import type {
  BacktestStatus,
  GateOutcome,
  ModelStage,
  ProposalStatus,
  QuarantineReason,
  UploadKind,
  UploadStatus,
} from "./types";

/** "no_recent_sales" -> "No recent sales". */
export function humanise(code: string): string {
  const text = code.replace(/[_-]+/g, " ").trim();
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : code;
}

/** Server notes are lower-case clauses; show them as sentences. */
export function sentence(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return trimmed;
  const capital = trimmed.charAt(0).toUpperCase() + trimmed.slice(1);
  return /[.!?]$/.test(capital) ? capital : `${capital}.`;
}

export const UPLOAD_KINDS: readonly { value: UploadKind; label: string; description: string }[] = [
  {
    value: "orders",
    label: "Order lines",
    description: "One row per order line: what sold, when, how many and at what price.",
  },
  {
    value: "products",
    label: "Products",
    description: "Costs, prices, minimum order quantities, case packs and lead times per SKU.",
  },
  {
    value: "inventory",
    label: "Inventory snapshot",
    description: "Units on hand (and on order) per SKU on a given date.",
  },
];

export function uploadKindLabel(kind: UploadKind): string {
  return UPLOAD_KINDS.find((k) => k.value === kind)?.label ?? humanise(kind);
}

export const UPLOAD_STATUS: Record<UploadStatus, { label: string; tone: BadgeTone }> = {
  pending: { label: "Waiting", tone: "neutral" },
  processing: { label: "Validating", tone: "info" },
  accepted: { label: "Accepted", tone: "success" },
  rejected: { label: "Rejected", tone: "danger" },
};

export function isUploadActive(status: UploadStatus | undefined): boolean {
  return status === "pending" || status === "processing";
}

export const REASONS: Record<QuarantineReason, { label: string; description: string }> = {
  missing_value: {
    label: "Missing value",
    description: "A required cell is empty.",
  },
  bad_date: {
    label: "Unreadable date",
    description: "The date is not an ISO 8601 date such as 2026-11-30 or 2026-11-30T14:05:00Z.",
  },
  bad_number: {
    label: "Invalid number",
    description:
      "A number could not be read or is out of range, such as a zero quantity or a unit price below the unit cost.",
  },
  non_positive_price: {
    label: "Price not above zero",
    description: "The unit price is zero or negative.",
  },
  non_product_code: {
    label: "Not a product",
    description:
      "The SKU looks like postage, a fee, a discount or an adjustment rather than stock.",
  },
  duplicate_line: {
    label: "Duplicate line",
    description: "The same line appears earlier in the file, or the order was already uploaded.",
  },
  future_date: {
    label: "Date in the future",
    description: "The date is after the upload time.",
  },
  quantity_outlier: {
    label: "Unusual quantity",
    description: "Kept, but far larger than this SKU's usual line quantity. Check it is real.",
  },
  cancellation: {
    label: "Cancellation or return",
    description:
      "A negative quantity, or a sale cancelled by a later line in the file. Handled, not an error.",
  },
  unit_scale_jump: {
    label: "Unit scale jump",
    description:
      "Quantity or price is about 1,000 times this SKU's usual value, which suggests a unit change.",
  },
  date_shift_suspected: {
    label: "Date looks shifted",
    description: "The dates in this block break the file's order, as if a column moved.",
  },
};

export function reasonLabel(code: string): string {
  return (REASONS as Record<string, { label: string } | undefined>)[code]?.label ?? humanise(code);
}

export function reasonDescription(code: string): string | null {
  return (
    (REASONS as Record<string, { description: string } | undefined>)[code]?.description ?? null
  );
}

/** File-level issue codes of the ingest contract (and the request checks before it). */
export const ISSUE_LABELS: Record<string, string> = {
  empty_file: "The file is empty",
  missing_columns: "Required columns are missing",
  unexpected_columns: "Columns not in the template",
  duplicate_columns: "A column appears twice",
  too_many_rows: "Too many rows",
  too_many_columns: "Too many columns",
  cell_too_long: "A cell is too long",
  negative_quantity_burst: "Many negative quantities",
  plan_limit_exceeded: "Plan limit reached",
  malformed_csv: "The CSV could not be read",
  file_missing: "The stored file is missing",
};

export function issueLabel(code: string): string {
  return ISSUE_LABELS[code] ?? humanise(code);
}

export const DEMAND_CLASSES = ["smooth", "erratic", "intermittent", "lumpy"] as const;
export type DemandClass = (typeof DEMAND_CLASSES)[number];

export const CLASS_INFO: Record<
  DemandClass,
  { label: string; description: string; tone: BadgeTone }
> = {
  smooth: {
    label: "Smooth",
    description: "Sells most weeks in similar amounts. The easiest to forecast.",
    tone: "success",
  },
  erratic: {
    label: "Erratic",
    description: "Sells most weeks, but the amounts swing widely.",
    tone: "warning",
  },
  intermittent: {
    label: "Intermittent",
    description: "Many weeks without a sale; when it sells, amounts are similar.",
    tone: "info",
  },
  lumpy: {
    label: "Lumpy",
    description: "Many weeks without a sale and widely varying amounts. The hardest to forecast.",
    tone: "danger",
  },
};

export function classInfo(
  cls: string | null | undefined,
): { label: string; description: string; tone: BadgeTone } | null {
  if (!cls) return null;
  return (
    (CLASS_INFO as Record<string, (typeof CLASS_INFO)[DemandClass] | undefined>)[cls] ?? {
      label: humanise(cls),
      description: "",
      tone: "neutral",
    }
  );
}

export const QUALITY_FLAGS: Record<string, { label: string; description: string }> = {
  inactive: { label: "Inactive", description: "Marked inactive; it is not forecast or ordered." },
  no_sales_history: { label: "No sales yet", description: "No order lines for this SKU yet." },
  short_history: {
    label: "Short history",
    description: "Too few weeks of history for the backtest to include it.",
  },
  no_recent_sales: { label: "No recent sales", description: "No sale in the most recent weeks." },
  quarantined_rows: {
    label: "Quarantined rows",
    description: "Some uploaded rows for this SKU were held back; see the upload reports.",
  },
  missing_unit_cost: {
    label: "No unit cost",
    description: "Order costs use a simulated cost (60% of the recent price) until you add one.",
  },
  no_inventory_snapshot: {
    label: "No stock level",
    description: "No inventory snapshot, so no order can be proposed for it.",
  },
};

export function flagLabel(code: string): string {
  return QUALITY_FLAGS[code]?.label ?? humanise(code);
}

/** Model family ids (ml.models registry) -> names people recognise. */
export const FAMILY_LABELS: Record<string, string> = {
  naive: "Naive (last week)",
  seasonal_naive: "Seasonal naive (same week last year)",
  moving_average: "Moving average",
  croston_sba: "Croston (SBA)",
  tsb: "TSB",
  ets: "Exponential smoothing (ETS)",
  lightgbm: "LightGBM quantile",
  chronos2: "Chronos-2",
  chronos_bolt: "Chronos-Bolt",
  champion: "Current champion",
};

export const IN_APP_FAMILIES = [
  "naive",
  "seasonal_naive",
  "moving_average",
  "croston_sba",
  "tsb",
  "ets",
  "lightgbm",
] as const;

export function familyLabel(family: string): string {
  return FAMILY_LABELS[family] ?? humanise(family);
}

export const BACKTEST_STATUS: Record<BacktestStatus, { label: string; tone: BadgeTone }> = {
  queued: { label: "Queued", tone: "neutral" },
  running: { label: "Running", tone: "info" },
  succeeded: { label: "Finished", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
};

export const MODEL_STAGE: Record<
  ModelStage,
  { label: string; tone: BadgeTone; description: string }
> = {
  candidate: {
    label: "Candidate",
    tone: "info",
    description: "Chosen by a backtest; waiting for the promotion gate.",
  },
  shadow: {
    label: "Shadow",
    tone: "accent",
    description: "Scored alongside the champion without driving orders.",
  },
  champion: {
    label: "Champion",
    tone: "success",
    description: "Drives forecasts and order proposals.",
  },
  archived: {
    label: "Archived",
    tone: "neutral",
    description: "A former champion, kept so it can be restored.",
  },
  rejected: {
    label: "Rejected",
    tone: "warning",
    description:
      "Kept out by the promotion gate, or a champion that was rolled back; it cannot be promoted.",
  },
};

export const GATE_OUTCOME: Record<GateOutcome, { label: string; tone: BadgeTone }> = {
  promote: { label: "Promoted", tone: "success" },
  keep: { label: "Champion kept", tone: "warning" },
  insufficient_data: { label: "Not enough data", tone: "neutral" },
};

export const PROPOSAL_STATUS: Record<ProposalStatus, { label: string; tone: BadgeTone }> = {
  draft: { label: "Draft", tone: "info" },
  approved: { label: "Approved", tone: "success" },
  rejected: { label: "Rejected", tone: "danger" },
  exported: { label: "Exported", tone: "neutral" },
};

/** Why an order proposal skipped a SKU, or a backtest replay left one out. */
export const SKIP_REASONS: Record<string, string> = {
  no_inventory_snapshot: "No inventory snapshot",
  no_price: "No price to value it",
  short_history: "Too little history",
  too_few_sales: "Too few weeks with sales",
};

export function skipReasonLabel(code: string): string {
  return SKIP_REASONS[code] ?? humanise(code);
}

/** Monitoring and model events (audit actions shown on the monitoring page). */
export const EVENT_LABELS: Record<string, string> = {
  "model.promoted": "Model promoted",
  "model.rolled_back": "Champion rolled back",
  "model.artifact_corrupt": "Model file failed verification",
  "monitoring.breach": "Coverage breach",
};

export function eventLabel(action: string): string {
  return EVENT_LABELS[action] ?? humanise(action.replace(/\./g, " "));
}

/** First eight characters of an id or digest, for compact display next to a full-value title. */
export function shortId(id: string | null | undefined): string {
  return id ? id.slice(0, 8) : "—";
}
