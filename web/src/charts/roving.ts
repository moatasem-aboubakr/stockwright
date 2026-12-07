/**
 * Keyboard access to a chart's points with a roving tabindex: the chart is one tab stop (the point last
 * visited, the first point to begin with), and the arrow keys move between points. Each point is a
 * focusable element with role="img" and a full text label, so screen readers announce the point that
 * receives focus. Keys:
 *   - Left / Right: previous / next point of the same series
 *   - Home / End: first / last point of the series
 *   - Up / Down: the nearest point (along x) of the previous / next series, when there are several
 *
 * Points are found in the DOM (marked `data-chart-point`, grouped by `data-series`, positioned by
 * `data-x`), so the logic is shared by every chart without each one tracking element refs.
 */
import { useState, type KeyboardEvent } from "react";

export const KEYBOARD_HINT =
  "Tab to the chart, then use the left and right arrow keys to move between points; Home and End jump to the first and last point.";
export const KEYBOARD_HINT_SERIES = `${KEYBOARD_HINT} The up and down arrow keys switch between series.`;

/**
 * Which point is the chart's tab stop. `indices` are the data indices that are drawn as points (in
 * drawing order); the stop follows focus and falls back to the first drawn point if its point disappears.
 */
export function useRovingPoints(indices: readonly number[]) {
  const [stop, setStop] = useState<number | null>(null);
  const current = stop !== null && indices.includes(stop) ? stop : (indices[0] ?? null);
  return {
    isTabStop: (index: number) => index === current,
    onPointFocus: setStop as (index: number) => void,
  };
}

function seriesOf(element: Element): string {
  return element.getAttribute("data-series") ?? "";
}

function xOf(element: Element): number {
  return Number(element.getAttribute("data-x") ?? "0");
}

/** The point a navigation key leads to from `current`, or null when the key doesn't move. */
export function chartPointTarget(current: Element, key: string): HTMLElement | SVGElement | null {
  const root = current.closest("svg") ?? current.parentElement;
  if (!root) return null;
  const all = Array.from(root.querySelectorAll<SVGElement>("[data-chart-point]"));
  const series = seriesOf(current);
  const same = all.filter((point) => seriesOf(point) === series);
  const position = same.indexOf(current as SVGElement);
  switch (key) {
    case "ArrowRight":
      return same[position + 1] ?? null;
    case "ArrowLeft":
      return position > 0 ? (same[position - 1] ?? null) : null;
    case "Home":
      return same[0] ?? null;
    case "End":
      return same.at(-1) ?? null;
    case "ArrowUp":
    case "ArrowDown": {
      const order = [...new Set(all.map(seriesOf))];
      const next = order[order.indexOf(series) + (key === "ArrowDown" ? 1 : -1)];
      if (next === undefined) return null;
      const x = xOf(current);
      let best: SVGElement | null = null;
      for (const point of all) {
        if (seriesOf(point) !== next) continue;
        if (!best || Math.abs(xOf(point) - x) < Math.abs(xOf(best) - x)) best = point;
      }
      return best;
    }
    default:
      return null;
  }
}

/** Keydown handler for a chart point: moves focus and keeps the page from scrolling for handled keys. */
export function handleChartPointKey(event: KeyboardEvent<SVGElement>): void {
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  const handled = ["ArrowRight", "ArrowLeft", "ArrowUp", "ArrowDown", "Home", "End"];
  if (!handled.includes(event.key)) return;
  const target = chartPointTarget(event.currentTarget, event.key);
  // Keys that lead nowhere (the end of a series, a single series) still don't scroll the page.
  event.preventDefault();
  target?.focus();
}
