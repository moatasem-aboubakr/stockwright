/**
 * Locale-aware formatting shared by every screen. Numbers use tabular figures in CSS (.sw-num); these
 * helpers only produce strings. `locale` defaults to the browser's preference.
 */

const DASH = "—";

function finite(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function formatInteger(value: number | null | undefined, locale?: string): string {
  return finite(value)
    ? new Intl.NumberFormat(locale, { maximumFractionDigits: 0 }).format(value)
    : DASH;
}

export function formatNumber(
  value: number | null | undefined,
  options: { digits?: number; locale?: string } = {},
): string {
  if (!finite(value)) return DASH;
  const digits = options.digits ?? 1;
  return new Intl.NumberFormat(options.locale, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

/** `ratio` in [0, 1] (0.953 -> "95.3%"). */
/**
 * Relative skill against a benchmark (1 - model error / benchmark error) in words, by sign: "12.0% lower
 * error" when the model beats the benchmark, "12.0% higher error" when it does worse. A bare percentage
 * under a "better than" label read a loss as a gain.
 */
export function formatSkill(
  skill: number | null | undefined,
  options: { digits?: number; locale?: string } = {},
): string {
  if (!finite(skill)) return DASH;
  if (skill === 0) return "same error";
  const size = formatPercent(Math.abs(skill), options);
  return skill > 0 ? `${size} lower error` : `${size} higher error`;
}

export function formatPercent(
  ratio: number | null | undefined,
  options: { digits?: number; locale?: string } = {},
): string {
  if (!finite(ratio)) return DASH;
  const digits = options.digits ?? 1;
  return new Intl.NumberFormat(options.locale, {
    style: "percent",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(ratio);
}

export function formatCurrency(
  value: number | null | undefined,
  currency: string,
  options: { locale?: string; digits?: number } = {},
): string {
  if (!finite(value)) return DASH;
  return new Intl.NumberFormat(options.locale, {
    style: "currency",
    currency,
    maximumFractionDigits: options.digits ?? 2,
  }).format(value);
}

function toDate(value: string | Date | null | undefined): Date | null {
  if (value === null || value === undefined) return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * A date-only string ("2026-12-01", an API `date` field) is a calendar date: `new Date()` reads it as UTC
 * midnight, so it is formatted in UTC; in the browser's zone it would show the previous day west of UTC.
 */
export function formatDate(value: string | Date | null | undefined, locale?: string): string {
  const date = toDate(value);
  if (!date) return DASH;
  const timeZone = typeof value === "string" && DATE_ONLY.test(value) ? "UTC" : undefined;
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeZone }).format(date);
}

export function formatDateTime(value: string | Date | null | undefined, locale?: string): string {
  const date = toDate(value);
  return date
    ? new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(date)
    : DASH;
}

const RELATIVE_STEPS: readonly [Intl.RelativeTimeFormatUnit, number][] = [
  ["second", 60],
  ["minute", 60],
  ["hour", 24],
  ["day", 7],
  ["week", 4.345],
  ["month", 12],
  ["year", Number.POSITIVE_INFINITY],
];

/** "3 minutes ago", "in 2 days". */
export function formatRelative(
  value: string | Date | null | undefined,
  options: { now?: Date; locale?: string } = {},
): string {
  const date = toDate(value);
  if (!date) return DASH;
  let amount = (date.getTime() - (options.now ?? new Date()).getTime()) / 1000;
  const format = new Intl.RelativeTimeFormat(options.locale, { numeric: "auto" });
  for (const [unit, size] of RELATIVE_STEPS) {
    if (Math.abs(amount) < size) return format.format(Math.round(amount), unit);
    amount /= size;
  }
  return format.format(Math.round(amount), "year");
}

/** A short human duration for waits such as rate-limit retries: "45 seconds", "2 minutes". */
export function formatDuration(seconds: number, locale?: string): string {
  const s = Math.max(1, Math.ceil(seconds));
  if (s < 90) {
    return new Intl.NumberFormat(locale, {
      style: "unit",
      unit: "second",
      unitDisplay: "long",
    }).format(s);
  }
  const minutes = Math.ceil(s / 60);
  if (minutes < 90) {
    return new Intl.NumberFormat(locale, {
      style: "unit",
      unit: "minute",
      unitDisplay: "long",
    }).format(minutes);
  }
  return new Intl.NumberFormat(locale, { style: "unit", unit: "hour", unitDisplay: "long" }).format(
    Math.ceil(minutes / 60),
  );
}
