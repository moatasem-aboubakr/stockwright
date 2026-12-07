/**
 * Domain, date and tick helpers shared by the product charts. Weeks arrive from the API as ISO dates
 * ("2026-12-07", the Monday of the week); they are parsed as UTC midnight and always formatted in UTC so
 * a viewer west of Greenwich never sees the previous Sunday.
 */

/** Finite values only. */
export function finiteValues(values: Iterable<number | null | undefined>): number[] {
  const result: number[] = [];
  for (const value of values) {
    if (typeof value === "number" && Number.isFinite(value)) result.push(value);
  }
  return result;
}

/**
 * A y (or x) domain for continuous data: the extent of the finite values, optionally including zero,
 * widened by `padding` (a fraction of the span) on the open sides, and clamped to [min, max]. A flat or
 * empty series gets a span of one unit so scales never divide by zero.
 */
export function paddedDomain(
  values: Iterable<number | null | undefined>,
  options: { includeZero?: boolean; padding?: number; min?: number; max?: number } = {},
): [number, number] {
  const { includeZero = true, padding = 0.05 } = options;
  const finite = finiteValues(values);
  if (includeZero) finite.push(0);
  if (finite.length === 0) return [options.min ?? 0, options.max ?? 1];
  let lo = Math.min(...finite);
  let hi = Math.max(...finite);
  if (hi === lo) {
    hi = lo + 1;
    if (!includeZero || lo !== 0) lo -= 1;
  }
  const span = hi - lo;
  // Zero stays a hard edge: bars and counts start at the baseline.
  if (!(includeZero && lo === 0)) lo -= span * padding;
  if (!(includeZero && hi === 0)) hi += span * padding;
  if (options.min !== undefined) lo = Math.max(options.min, lo);
  if (options.max !== undefined) hi = Math.min(options.max, hi);
  return [lo, hi];
}

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})/;

/** "2026-12-07" (or a full ISO timestamp) -> Date at UTC midnight of that day; invalid input -> null. */
export function parseWeek(value: string): Date | null {
  const match = ISO_DATE.exec(value);
  if (!match) return null;
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  return Number.isNaN(date.getTime()) ? null : date;
}

/** Like parseWeek, for data the API guarantees to be ISO dates; throws on anything else. */
export function weekDate(value: string): Date {
  const date = parseWeek(value);
  if (!date) throw new RangeError(`Not an ISO date: ${value}`);
  return date;
}

/** "7 Dec 2026" (locale order), in UTC. */
export function formatWeek(value: Date | string, locale?: string): string {
  const date = typeof value === "string" ? parseWeek(value) : value;
  if (!date) return "—";
  return new Intl.DateTimeFormat(locale, {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(date);
}

/** Short axis label: "7 Dec" within a year, "Dec 2026" when the axis spans more than ~9 months. */
export function weekAxisFormatter(
  domain: readonly [Date, Date],
  locale?: string,
): (value: Date) => string {
  const spanDays = Math.abs(domain[1].getTime() - domain[0].getTime()) / 86_400_000;
  const format = new Intl.DateTimeFormat(
    locale,
    spanDays > 270
      ? { month: "short", year: "numeric", timeZone: "UTC" }
      : { day: "numeric", month: "short", timeZone: "UTC" },
  );
  return (value) => format.format(value);
}

/** Axis label for a ratio in [0, 1]: 0.8 -> "80%". */
export function formatPercentTick(value: number, locale?: string): string {
  return new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 0 }).format(
    value,
  );
}

/** Axis label for counts: 1200 -> "1.2K". */
export function formatCompactTick(value: number, locale?: string): string {
  return new Intl.NumberFormat(locale, { notation: "compact", maximumFractionDigits: 1 }).format(
    value,
  );
}

/** About `target` tick count for a plot `length` pixels long, at least `min`. */
export function tickCount(length: number, pixelsPerTick = 80, min = 2): number {
  return Math.max(min, Math.floor(length / pixelsPerTick));
}

/**
 * Tick values for a weekly axis: the data's own weeks (Mondays), thinned evenly to at most `maxTicks`
 * and always including the first. d3's time ticks would land on Sundays or mid-week days instead.
 */
export function weekTicks(dates: readonly Date[], maxTicks: number): Date[] {
  const unique = [...new Map(dates.map((d) => [d.getTime(), d])).values()].sort(
    (a, b) => a.getTime() - b.getTime(),
  );
  const limit = Math.max(1, Math.floor(maxTicks));
  if (unique.length <= limit) return unique;
  const step = Math.ceil(unique.length / limit);
  return unique.filter((_, index) => index % step === 0);
}
