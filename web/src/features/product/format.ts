/**
 * Formatting for statistical results: point estimates with confidence intervals, signed differences,
 * and the plain-language reading of an interval that the evidence screens show next to every number.
 */
import { formatInteger, formatNumber, formatPercent } from "../../lib/format";
import type { Interval } from "./types";

const DASH = "—";

function finite(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export type Formatter = (value: number) => string;

export const fmt = {
  percent:
    (digits = 1): Formatter =>
    (v) =>
      formatPercent(v, { digits }),
  number:
    (digits = 2): Formatter =>
    (v) =>
      formatNumber(v, { digits }),
  integer: (): Formatter => (v) => formatInteger(v),
};

/** "+3.8 pp" style signed value; the sign is always shown (a minus sign for negatives). */
export function signed(value: number | null | undefined, format: Formatter): string {
  if (!finite(value)) return DASH;
  if (value === 0) return format(0);
  const text = format(Math.abs(value));
  return value > 0 ? `+${text}` : `−${text}`;
}

/** A difference of two ratios, in percentage points: 0.038 -> "+3.8 points". */
export function formatPoints(diff: number | null | undefined, digits = 1): string {
  if (!finite(diff)) return DASH;
  const points = formatNumber(Math.abs(diff) * 100, { digits });
  const unit = Math.abs(diff * 100) === 1 ? "point" : "points";
  if (diff === 0) return `0 ${unit}`;
  return `${diff > 0 ? "+" : "−"}${points} ${unit}`;
}

/** "0.88 to 0.95" (or a dash when either end is missing). */
export function ciRange(interval: Interval | null | undefined, format: Formatter): string {
  if (!interval || !finite(interval.ci_low) || !finite(interval.ci_high)) return DASH;
  return `${format(interval.ci_low)} to ${format(interval.ci_high)}`;
}

/** "92.0% (95% CI 88.1% to 95.2%)"; the CI part is left out when the interval is undefined. */
export function withCi(interval: Interval | null | undefined, format: Formatter): string {
  if (!interval || !finite(interval.estimate)) return DASH;
  const range = ciRange(interval, format);
  if (range === DASH) return format(interval.estimate);
  return `${format(interval.estimate)} (${confidenceLabel(interval)} CI ${range})`;
}

/** "95%" for confidence 0.95. */
export function confidenceLabel(interval: Pick<Interval, "confidence">): string {
  return formatPercent(interval.confidence, { digits: 0 });
}

export type Verdict = "better" | "worse" | "unclear" | "unknown";

/**
 * Reading of a difference interval where positive means "in our favour" (set `positiveIsBetter` to
 * false for losses, inventory or cost differences, where lower is better).
 */
export function verdict(interval: Interval | null | undefined, positiveIsBetter = true): Verdict {
  if (!interval || !finite(interval.ci_low) || !finite(interval.ci_high)) return "unknown";
  const lo = interval.ci_low;
  const hi = interval.ci_high;
  if (lo > 0) return positiveIsBetter ? "better" : "worse";
  if (hi < 0) return positiveIsBetter ? "worse" : "better";
  return "unclear";
}

/**
 * One sentence that says what the interval means for a difference, e.g.
 * "With 95% confidence the difference is between +1.2 points and +6.0 points, so the improvement is
 * unlikely to be chance."
 */
export function explainDifference(
  interval: Interval | null | undefined,
  format: (value: number) => string,
  options: { positiveIsBetter?: boolean; subject?: string } = {},
): string {
  const { positiveIsBetter = true, subject = "the difference" } = options;
  if (!interval || !finite(interval.ci_low) || !finite(interval.ci_high)) {
    return "There isn't enough data to put a confidence interval on this difference.";
  }
  const range = `between ${format(interval.ci_low)} and ${format(interval.ci_high)}`;
  const lead = `With ${confidenceLabel(interval)} confidence ${subject} is ${range}`;
  switch (verdict(interval, positiveIsBetter)) {
    case "better":
      return `${lead}, so the improvement is unlikely to be chance.`;
    case "worse":
      return `${lead}, so it is genuinely worse on this history.`;
    default:
      return `${lead}. That range includes no difference at all, so this history can't tell them apart.`;
  }
}

export type CoverageReading = "calibrated" | "too_narrow" | "too_wide" | "unknown";

/** Whether an interval's observed coverage is consistent with its nominal level. */
export function coverageReading(
  interval: Interval | null | undefined,
  nominal: number,
): CoverageReading {
  if (!interval || !finite(interval.ci_low) || !finite(interval.ci_high)) return "unknown";
  if (interval.ci_high < nominal) return "too_narrow";
  if (interval.ci_low > nominal) return "too_wide";
  return "calibrated";
}

export const COVERAGE_TEXT: Record<CoverageReading, string> = {
  calibrated: "consistent with the nominal level",
  too_narrow: "below nominal: intervals are too narrow",
  too_wide: "above nominal: intervals are wider than needed",
  unknown: "not enough data to judge",
};

/** "1.2 MB" for byte counts. */
export function formatBytes(bytes: number | null | undefined, locale?: string): string {
  if (!finite(bytes)) return DASH;
  const units = ["byte", "kilobyte", "megabyte", "gigabyte"] as const;
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000;
    unit += 1;
  }
  return new Intl.NumberFormat(locale, {
    style: "unit",
    unit: units[unit],
    unitDisplay: unit === 0 ? "long" : "short",
    maximumFractionDigits: unit === 0 ? 0 : 1,
  }).format(value);
}

/** A number of units, with up to one decimal for fractional averages. */
export function formatUnits(value: number | null | undefined): string {
  if (!finite(value)) return DASH;
  return Number.isInteger(value) ? formatInteger(value) : formatNumber(value, { digits: 1 });
}

/** Reads a number from an untyped JSON object (report, totals, details); null when absent. */
export function numberAt(source: unknown, ...path: string[]): number | null {
  let current: unknown = source;
  for (const key of path) {
    if (typeof current !== "object" || current === null) return null;
    current = (current as Record<string, unknown>)[key];
  }
  return finite(current as number | null | undefined) ? (current as number) : null;
}

/** Reads a string from an untyped JSON object; null when absent. */
export function stringAt(source: unknown, ...path: string[]): string | null {
  let current: unknown = source;
  for (const key of path) {
    if (typeof current !== "object" || current === null) return null;
    current = (current as Record<string, unknown>)[key];
  }
  return typeof current === "string" ? current : null;
}

/** Reads a boolean from an untyped JSON object; null when absent. */
export function booleanAt(source: unknown, ...path: string[]): boolean | null {
  let current: unknown = source;
  for (const key of path) {
    if (typeof current !== "object" || current === null) return null;
    current = (current as Record<string, unknown>)[key];
  }
  return typeof current === "boolean" ? current : null;
}

/** Reads a { code: count } object; non-numeric entries are dropped. */
export function countsAt(source: unknown, ...path: string[]): Record<string, number> {
  let current: unknown = source;
  for (const key of path) {
    if (typeof current !== "object" || current === null) return {};
    current = (current as Record<string, unknown>)[key];
  }
  if (typeof current !== "object" || current === null || Array.isArray(current)) return {};
  const result: Record<string, number> = {};
  for (const [key, value] of Object.entries(current as Record<string, unknown>)) {
    if (typeof value === "number" && Number.isFinite(value)) result[key] = value;
  }
  return result;
}

/** "1 origin", "12 held-out origins" (forecast origins of a backtest). */
export function originCount(count: number, qualifier = ""): string {
  return `${formatInteger(count)} ${qualifier}origin${count === 1 ? "" : "s"}`;
}
