import { describe, expect, it } from "vitest";

import {
  formatCurrency,
  formatDate,
  formatDuration,
  formatInteger,
  formatNumber,
  formatPercent,
  formatRelative,
} from "./format";

describe("format", () => {
  it("formats numbers with a dash for missing values", () => {
    expect(formatInteger(1234567, "en-GB")).toBe("1,234,567");
    expect(formatInteger(null)).toBe("—");
    expect(formatInteger(Number.NaN)).toBe("—");
    expect(formatNumber(3.14159, { digits: 2, locale: "en-GB" })).toBe("3.14");
    expect(formatPercent(0.953, { locale: "en-GB" })).toBe("95.3%");
    expect(formatCurrency(12.5, "GBP", { locale: "en-GB" })).toBe("£12.50");
  });

  it("formats dates and rejects invalid ones", () => {
    expect(formatDate("2026-12-07T10:00:00Z", "en-GB")).toBe("7 Dec 2026");
    expect(formatDate("not a date")).toBe("—");
  });

  it("formats relative times", () => {
    const now = new Date("2026-12-07T12:00:00Z");
    expect(formatRelative("2026-12-07T11:57:00Z", { now, locale: "en" })).toBe("3 minutes ago");
    expect(formatRelative("2026-12-09T12:00:00Z", { now, locale: "en" })).toBe("in 2 days");
  });

  it("formats waits", () => {
    expect(formatDuration(42, "en")).toBe("42 seconds");
    expect(formatDuration(600, "en")).toBe("10 minutes");
    expect(formatDuration(7200, "en")).toBe("2 hours");
  });
});
