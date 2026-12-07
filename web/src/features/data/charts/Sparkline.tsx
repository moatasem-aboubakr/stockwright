/**
 * A word-sized chart of recent weekly units for a table cell. It is an image with a text alternative
 * that states the range and the latest value; the SKU page has the full chart and table.
 */
import { scaleLinear } from "d3-scale";
import { area, line } from "d3-shape";

import { formatUnits } from "../../product/format";
import type { HistoryPoint } from "../../product/types";

export const SPARKLINE_WEEKS = 52;

export function sparklineLabel(points: readonly HistoryPoint[]): string {
  if (points.length === 0) return "No weekly sales yet";
  const values = points.map((p) => p.quantity);
  const latest = values.at(-1) ?? 0;
  return `Units per week over the last ${points.length} weeks: lowest ${formatUnits(
    Math.min(...values),
  )}, highest ${formatUnits(Math.max(...values))}, latest ${formatUnits(latest)}`;
}

export function Sparkline({
  history,
  width = 96,
  height = 24,
}: {
  history: readonly HistoryPoint[];
  width?: number;
  height?: number;
}) {
  const points = history.slice(-SPARKLINE_WEEKS);
  const label = sparklineLabel(points);
  if (points.length < 2) {
    return (
      <span className="sw-muted sw-text-sm">{points.length === 0 ? "No sales" : "1 week"}</span>
    );
  }
  const max = Math.max(1, ...points.map((p) => p.quantity));
  const x = scaleLinear([0, points.length - 1], [1, width - 1]);
  const y = scaleLinear([0, max], [height - 1, 1]);
  const linePath =
    line<HistoryPoint>()
      .x((_, i) => x(i))
      .y((p) => y(p.quantity))(points) ?? "";
  const areaPath =
    area<HistoryPoint>()
      .x((_, i) => x(i))
      .y0(height - 1)
      .y1((p) => y(p.quantity))(points) ?? "";
  return (
    <svg
      className="sw-sparkline"
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={label}
    >
      <title>{label}</title>
      <path className="sw-sparkline__area" d={areaPath} />
      <path className="sw-sparkline__line" d={linePath} />
    </svg>
  );
}
