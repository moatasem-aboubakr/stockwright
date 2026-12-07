import { describe, expect, it } from "vitest";

import { productPath } from "../../app/routes";
import { filenameFromDisposition, skuFromPathname } from "./common";
import {
  ciRange,
  countsAt,
  coverageReading,
  explainDifference,
  fmt,
  formatBytes,
  formatPoints,
  formatUnits,
  numberAt,
  signed,
  verdict,
  withCi,
} from "./format";
import { classInfo, flagLabel, humanise, reasonLabel, sentence } from "./labels";
import { fieldText, parseNumberField, percentText } from "./numbers";

const interval = (estimate: number | null, lo: number | null, hi: number | null) => ({
  estimate,
  ci_low: lo,
  ci_high: hi,
  confidence: 0.95,
});

describe("statistical formatting", () => {
  it("states an estimate with its interval", () => {
    expect(withCi(interval(0.92, 0.881, 0.952), fmt.percent(1))).toBe(
      "92.0% (95% CI 88.1% to 95.2%)",
    );
    expect(withCi(interval(0.92, null, null), fmt.percent(1))).toBe("92.0%");
    expect(withCi(interval(null, 0.1, 0.2), fmt.percent(1))).toBe("—");
    expect(ciRange(null, fmt.number(2))).toBe("—");
  });

  it("signs differences and percentage points", () => {
    expect(signed(0.5, fmt.number(1))).toBe("+0.5");
    expect(signed(-2, fmt.number(0))).toBe("−2");
    expect(signed(0, fmt.number(0))).toBe("0");
    expect(formatPoints(0.038)).toBe("+3.8 points");
    expect(formatPoints(-0.01)).toBe("−1.0 point");
    expect(formatPoints(null)).toBe("—");
  });

  it("reads difference intervals against zero", () => {
    expect(verdict(interval(0.03, 0.01, 0.05))).toBe("better");
    expect(verdict(interval(-0.03, -0.05, -0.01))).toBe("worse");
    expect(verdict(interval(0.01, -0.01, 0.03))).toBe("unclear");
    expect(verdict(interval(-2, -3, -1), false)).toBe("better");
    expect(verdict(null)).toBe("unknown");
  });

  it("explains an interval in plain language", () => {
    expect(explainDifference(interval(0.04, 0.012, 0.06), (v) => formatPoints(v))).toBe(
      "With 95% confidence the difference is between +1.2 points and +6.0 points, so the improvement is unlikely to be chance.",
    );
    expect(explainDifference(interval(0, -0.01, 0.02), (v) => formatPoints(v))).toMatch(
      /includes no difference at all, so this history can't tell them apart/,
    );
    expect(explainDifference(interval(1, 0.5, 2), String, { positiveIsBetter: false })).toMatch(
      /genuinely worse/,
    );
    expect(explainDifference(null, String)).toMatch(/isn't enough data/);
  });

  it("judges coverage against the nominal level", () => {
    expect(coverageReading(interval(0.79, 0.76, 0.82), 0.8)).toBe("calibrated");
    expect(coverageReading(interval(0.7, 0.66, 0.74), 0.8)).toBe("too_narrow");
    expect(coverageReading(interval(0.9, 0.86, 0.93), 0.8)).toBe("too_wide");
    expect(coverageReading(interval(0.9, null, null), 0.8)).toBe("unknown");
  });

  it("formats sizes and units", () => {
    expect(formatBytes(512, "en")).toBe("512 bytes");
    expect(formatBytes(52_000, "en")).toBe("52 kB");
    expect(formatBytes(1_250_000, "en")).toBe("1.3 MB");
    expect(formatUnits(12)).toBe("12");
    expect(formatUnits(12.25)).toMatch(/12[.,]3/);
    expect(formatUnits(null)).toBe("—");
  });

  it("reads untyped JSON defensively", () => {
    const source = { a: { b: 2, c: "x" }, counts: { ok: 3, bad: "n" } };
    expect(numberAt(source, "a", "b")).toBe(2);
    expect(numberAt(source, "a", "c")).toBeNull();
    expect(numberAt(null, "a")).toBeNull();
    expect(countsAt(source, "counts")).toEqual({ ok: 3 });
    expect(countsAt(source, "missing")).toEqual({});
  });
});

describe("number fields", () => {
  it("accepts numbers in range, including a decimal comma", () => {
    expect(parseNumberField("2,5", { min: 0, max: 3 })).toEqual({ ok: true, value: 2.5 });
    expect(parseNumberField(" 12 ", { min: 1, integer: true })).toEqual({ ok: true, value: 12 });
    expect(parseNumberField("", { optional: true })).toEqual({ ok: true, value: null });
  });

  it("explains what is allowed", () => {
    expect(parseNumberField("", { min: 1, max: 52, integer: true })).toEqual({
      ok: false,
      message: "Enter a whole number from 1 to 52.",
    });
    expect(parseNumberField("0", { min: 0, minExclusive: true, max: 52 })).toMatchObject({
      message: "Enter a number above 0 and at most 52.",
    });
    expect(parseNumberField("1.5", { min: 1, integer: true }).ok).toBe(false);
    expect(parseNumberField("12abc", {}).ok).toBe(false);
    expect(parseNumberField("99", { max: 52 }).ok).toBe(false);
  });

  it("prints stored values back into fields", () => {
    expect(fieldText(null)).toBe("");
    expect(fieldText(2)).toBe("2");
    expect(percentText(0.95)).toBe("95");
    expect(percentText(0.975)).toBe("97.5");
    expect(percentText(0.7)).toBe("70");
  });
});

describe("labels", () => {
  it("names known codes and falls back to readable text", () => {
    expect(reasonLabel("duplicate_line")).toBe("Duplicate line");
    expect(reasonLabel("brand_new_reason")).toBe("Brand new reason");
    expect(flagLabel("no_inventory_snapshot")).toBe("No stock level");
    expect(classInfo("lumpy")?.label).toBe("Lumpy");
    expect(classInfo(null)).toBeNull();
    expect(humanise("model.rolled_back")).toBe("Model.rolled back");
    expect(sentence("the replay reviews weekly")).toBe("The replay reviews weekly.");
  });
});

describe("paths and downloads", () => {
  it("builds encoded product paths", () => {
    expect(productPath("org", "data")).toBe("/orgs/org/data");
    expect(productPath("org", "data", "catalog", "A/B 1")).toBe("/orgs/org/data/catalog/A%2FB%201");
    expect(skuFromPathname(productPath("org", "data", "catalog", "A/B 1"))).toBe("A/B 1");
    expect(skuFromPathname(productPath("org", "data", "catalog", "A%2FB 1"))).toBe("A%2FB 1");
  });

  it("takes a safe file name from Content-Disposition", () => {
    expect(filenameFromDisposition('attachment; filename="po-2026-12-07.csv"', "x.csv")).toBe(
      "po-2026-12-07.csv",
    );
    expect(filenameFromDisposition('attachment; filename="../../etc/passwd"', "x.csv")).toBe(
      ".._.._etc_passwd",
    );
    expect(filenameFromDisposition(null, "x.csv")).toBe("x.csv");
  });
});
