/**
 * Central prediction intervals from a forecast's quantiles. The API serves quantiles keyed by their
 * probability ("0.025", "0.1", "0.5", ...). A central `level` interval is the pair of quantiles at
 * (1 - level) / 2 and (1 + level) / 2. When a needed probability is not served, it is interpolated
 * linearly between the two nearest served probabilities (the same rule the server's quantile function
 * uses between levels); it is never extrapolated beyond the outermost served levels.
 */

export type QuantileMap = Readonly<Record<string, number | null | undefined>>;

interface Knot {
  p: number;
  q: number;
}

function knots(quantiles: QuantileMap): Knot[] {
  const result: Knot[] = [];
  for (const [key, value] of Object.entries(quantiles)) {
    const p = Number(key);
    if (Number.isFinite(p) && p > 0 && p < 1 && typeof value === "number" && Number.isFinite(value))
      result.push({ p, q: value });
  }
  return result.sort((a, b) => a.p - b.p);
}

const EPSILON = 1e-9;

/** The quantile at probability `p`, interpolated if needed; null outside the served range. */
export function quantileAt(quantiles: QuantileMap, p: number): number | null {
  const points = knots(quantiles);
  const first = points[0];
  const last = points.at(-1);
  if (!first || !last || p < first.p - EPSILON || p > last.p + EPSILON) return null;
  for (let i = 0; i < points.length; i += 1) {
    const upper = points[i];
    if (!upper) break;
    if (Math.abs(upper.p - p) <= EPSILON) return upper.q;
    if (upper.p > p) {
      const lower = points[i - 1];
      if (!lower) return null;
      const t = (p - lower.p) / (upper.p - lower.p);
      return lower.q + t * (upper.q - lower.q);
    }
  }
  return null;
}

/** Whether probability `p` is served exactly (no interpolation needed). */
export function hasLevel(quantiles: QuantileMap, p: number): boolean {
  return knots(quantiles).some((k) => Math.abs(k.p - p) <= EPSILON);
}

export interface Band {
  /** Central coverage, e.g. 0.8 for the 10%–90% interval. */
  level: number;
  lower: number;
  upper: number;
  /** True when at least one end was interpolated between served levels. */
  interpolated: boolean;
}

/** The central `level` interval, or null when it lies outside the served levels. */
export function centralBand(quantiles: QuantileMap, level: number): Band | null {
  const lowP = (1 - level) / 2;
  const highP = (1 + level) / 2;
  const lower = quantileAt(quantiles, lowP);
  const upper = quantileAt(quantiles, highP);
  if (lower === null || upper === null) return null;
  return {
    level,
    lower: Math.min(lower, upper),
    upper: Math.max(lower, upper),
    interpolated: !hasLevel(quantiles, lowP) || !hasLevel(quantiles, highP),
  };
}

/** The bands among `levels` that the quantiles support, widest first (the drawing order). */
export function availableBands(quantiles: QuantileMap, levels: readonly number[]): Band[] {
  return levels
    .map((level) => centralBand(quantiles, level))
    .filter((band): band is Band => band !== null)
    .sort((a, b) => b.level - a.level);
}
