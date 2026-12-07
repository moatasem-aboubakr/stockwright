import { describe, expect, it } from "vitest";

import { contrastRatio } from "../lib/contrast";
import css from "./tokens.css?raw";

/** The custom properties declared directly inside the first block that follows `selector`. */
function block(selector: string): Map<string, string> {
  const start = css.indexOf(selector);
  if (start < 0) throw new Error(`selector not found: ${selector}`);
  const open = css.indexOf("{", start + selector.length - 1);
  const close = css.indexOf("}", open);
  const body = css.slice(open + 1, close);
  const values = new Map<string, string>();
  for (const match of body.matchAll(/(--sw-[a-z0-9-]+)\s*:\s*([^;]+);/g)) {
    values.set(match[1]!, match[2]!.trim());
  }
  return values;
}

const themes = {
  light: block(":root {"),
  dark: block(':root[data-theme="dark"] {'),
};
const darkMedia = block(':root:not([data-theme="light"]) {');

type Pair = readonly [foreground: string, background: string];

/** Text roles: WCAG 1.4.3 (4.5:1). */
const TEXT_PAIRS: readonly Pair[] = [
  ...["canvas", "surface", "surface-sunken", "surface-hover", "accent-soft"].map(
    (bg) => ["color-text", `color-${bg}`] as const,
  ),
  ...["canvas", "surface", "surface-sunken", "surface-hover"].map(
    (bg) => ["color-text-muted", `color-${bg}`] as const,
  ),
  ...["canvas", "surface", "surface-hover", "accent-soft", "surface-sunken"].map(
    (bg) => ["color-accent", `color-${bg}`] as const,
  ),
  ["color-accent-hover", "color-surface"],
  ["color-on-accent", "color-accent-fill"],
  ["color-on-accent", "color-accent-hover"],
  ["color-text-inverse", "color-text"],
  ["color-success", "color-success-soft"],
  ["color-success", "color-surface"],
  ["color-warning", "color-warning-soft"],
  ["color-warning", "color-surface"],
  ["color-danger", "color-danger-soft"],
  ["color-danger", "color-surface"],
  ["color-danger", "color-canvas"],
  ["color-info", "color-info-soft"],
  ["color-on-danger", "color-danger-fill"],
  ["color-on-danger", "color-danger-hover"],
  ["chart-axis", "color-surface"],
];

/** Control boundaries, focus indicator and chart marks: WCAG 1.4.11 (3:1). */
const NON_TEXT_PAIRS: readonly Pair[] = [
  ["color-border-strong", "color-surface"],
  ["color-border-strong", "color-canvas"],
  ["color-focus", "color-surface"],
  ["color-focus", "color-canvas"],
  ["color-focus", "color-surface-sunken"],
  ["color-accent-fill", "color-surface"],
  ["color-danger-fill", "color-surface"],
  ...[
    "chart-actual",
    "chart-median",
    "chart-reference",
    "chart-breach",
    "chart-series-1",
    "chart-series-2",
    "chart-series-3",
    "chart-series-4",
  ].map((mark) => [mark, "color-surface"] as const),
  ["chart-median", "chart-band-inner"],
  ["chart-actual", "chart-band-inner"],
  ["chart-actual", "chart-band-outer"],
];

function color(theme: Map<string, string>, role: string): string {
  const value = theme.get(`--sw-${role}`);
  if (value === undefined) throw new Error(`token --sw-${role} is not defined`);
  if (!/^#[0-9a-f]{6}$/i.test(value)) throw new Error(`--sw-${role} must be 6-digit hex: ${value}`);
  return value;
}

describe.each(Object.entries(themes))("%s theme colour roles", (_name, theme) => {
  it.each(TEXT_PAIRS)("%s on %s meets 4.5:1", (fg, bg) => {
    expect(contrastRatio(color(theme, fg), color(theme, bg))).toBeGreaterThanOrEqual(4.5);
  });

  it.each(NON_TEXT_PAIRS)("%s on %s meets 3:1", (fg, bg) => {
    expect(contrastRatio(color(theme, fg), color(theme, bg))).toBeGreaterThanOrEqual(3);
  });

  it("interval bands are ordered: the inner (narrower) band is the more prominent", () => {
    const surface = color(theme, "color-surface");
    expect(contrastRatio(color(theme, "chart-band-inner"), surface)).toBeGreaterThan(
      contrastRatio(color(theme, "chart-band-outer"), surface),
    );
  });
});

describe("theme definitions", () => {
  it("the system-dark block and the explicit dark theme are identical", () => {
    expect(Object.fromEntries(darkMedia)).toEqual(Object.fromEntries(themes.dark));
  });

  it("every colour role in light is overridden in dark", () => {
    const colourRoles = [...themes.light.keys()].filter(
      (key) => key.startsWith("--sw-color-") || key.startsWith("--sw-chart-"),
    );
    for (const role of colourRoles) expect(themes.dark.has(role), role).toBe(true);
  });
});

describe("contrastRatio", () => {
  it("matches the WCAG reference values", () => {
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 5);
    expect(contrastRatio("#ffffff", "#ffffff")).toBeCloseTo(1, 5);
    expect(contrastRatio("#777777", "#ffffff")).toBeCloseTo(4.48, 2);
  });

  it("rejects malformed colours", () => {
    expect(() => contrastRatio("red", "#ffffff")).toThrow(/hex/);
  });
});
