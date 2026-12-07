import { describe, expect, it } from "vitest";

import { availableBands, centralBand, hasLevel, quantileAt } from "./bands";
import { markerPath } from "./ChartPoint";
import {
  finiteValues,
  formatCompactTick,
  formatPercentTick,
  formatWeek,
  paddedDomain,
  parseWeek,
  tickCount,
  weekAxisFormatter,
  weekDate,
  weekTicks,
} from "./scales";

describe("paddedDomain", () => {
  it("starts counts at zero and pads only the open side", () => {
    expect(paddedDomain([2, 10])).toEqual([0, 10.5]);
  });

  it("pads both sides when zero is not included, and respects clamps", () => {
    const [lo, hi] = paddedDomain([0.8, 0.9], { includeZero: false, padding: 0.5, max: 1 });
    expect(lo).toBeCloseTo(0.75);
    expect(hi).toBeCloseTo(0.95);
    expect(paddedDomain([0.9, 1], { includeZero: false, padding: 1, max: 1 })[1]).toBe(1);
  });

  it("ignores missing and non-finite values and survives flat or empty series", () => {
    expect(finiteValues([1, null, undefined, Number.NaN, Infinity, 3])).toEqual([1, 3]);
    expect(paddedDomain([])).toEqual([0, 1.05]);
    expect(paddedDomain([], { includeZero: false })).toEqual([0, 1]);
    expect(paddedDomain([5, 5], { includeZero: false, padding: 0 })).toEqual([4, 6]);
    expect(paddedDomain([0, 0])).toEqual([0, 1.05]);
  });
});

describe("weeks", () => {
  it("parses ISO dates at UTC midnight and formats them in UTC", () => {
    const date = weekDate("2026-12-07");
    expect(date.toISOString()).toBe("2026-12-07T00:00:00.000Z");
    expect(parseWeek("2026-12-07T15:00:00Z")?.toISOString()).toBe("2026-12-07T00:00:00.000Z");
    expect(parseWeek("7/12/2026")).toBeNull();
    expect(() => weekDate("soon")).toThrow(RangeError);
    expect(formatWeek("2026-12-07", "en-GB")).toBe("7 Dec 2026");
    expect(formatWeek("not a date")).toBe("—");
  });

  it("switches axis labels to months for long spans", () => {
    const short = weekAxisFormatter([weekDate("2026-10-05"), weekDate("2026-12-07")], "en-GB");
    expect(short(weekDate("2026-12-07"))).toBe("7 Dec");
    const long = weekAxisFormatter([weekDate("2025-01-06"), weekDate("2026-12-07")], "en-GB");
    expect(long(weekDate("2026-12-07"))).toBe("Dec 2026");
  });
});

describe("tick formatting", () => {
  it("formats percentages and compact counts", () => {
    expect(formatPercentTick(0.8, "en")).toBe("80%");
    expect(formatCompactTick(1200, "en")).toBe("1.2K");
    expect(formatCompactTick(12, "en")).toBe("12");
  });

  it("scales tick counts with the plot size", () => {
    expect(tickCount(800)).toBe(10);
    expect(tickCount(50)).toBe(2);
    expect(tickCount(300, 50, 4)).toBe(6);
  });
});

describe("quantile bands", () => {
  const q = {
    "0.025": 1,
    "0.1": 3,
    "0.2": 4,
    "0.3": 5,
    "0.5": 7,
    "0.7": 9,
    "0.8": 10,
    "0.9": 12,
    "0.975": 15,
  };

  it("reads served quantiles exactly and interpolates between neighbours", () => {
    expect(quantileAt(q, 0.5)).toBe(7);
    expect(quantileAt(q, 0.25)).toBeCloseTo(4.5);
    expect(quantileAt(q, 0.75)).toBeCloseTo(9.5);
    expect(hasLevel(q, 0.25)).toBe(false);
    expect(hasLevel(q, 0.9)).toBe(true);
  });

  it("never extrapolates beyond the outermost served levels", () => {
    expect(quantileAt(q, 0.01)).toBeNull();
    expect(quantileAt(q, 0.99)).toBeNull();
    expect(centralBand(q, 0.98)).toBeNull();
  });

  it("builds central bands, flags interpolation and orders them widest first", () => {
    expect(centralBand(q, 0.8)).toEqual({ level: 0.8, lower: 3, upper: 12, interpolated: false });
    expect(centralBand(q, 0.5)).toMatchObject({ lower: 4.5, upper: 9.5, interpolated: true });
    expect(availableBands(q, [0.5, 0.8, 0.95, 0.99]).map((b) => b.level)).toEqual([0.95, 0.8, 0.5]);
  });

  it("ignores keys that are not probabilities and missing values", () => {
    expect(quantileAt({ mean: 3, "0.5": null, "0.4": 2, "0.6": 4 }, 0.5)).toBeCloseTo(3);
    expect(quantileAt({}, 0.5)).toBeNull();
  });
});

describe("markers", () => {
  it("draws distinct closed shapes", () => {
    const shapes = (["circle", "square", "triangle"] as const).map((s) => markerPath(s, 4));
    expect(new Set(shapes).size).toBe(3);
    for (const d of shapes) expect(d.endsWith("Z")).toBe(true);
  });
});

describe("weekTicks", () => {
  it("uses the data's weeks, thinned evenly, starting with the first", () => {
    const weeks = Array.from({ length: 10 }, (_, i) =>
      weekDate(`2026-10-${String(5 + i).padStart(2, "0")}`),
    );
    expect(weekTicks(weeks.slice(0, 3), 6)).toHaveLength(3);
    const thinned = weekTicks([...weeks, weeks[0]!], 4);
    expect(thinned.map((d) => d.getUTCDate())).toEqual([5, 8, 11, 14]);
  });
});
