import "./charts.css";

/**
 * Chart primitives (ADR-0011): build product charts (fan charts, coverage over time, frontier) from
 * these with d3-scale / d3-shape. Colours come from the --sw-chart-* tokens through the classes in
 * charts.css (sw-mark-fill--*, sw-mark-stroke--*), so charts follow the theme.
 */
export { AxisBottom, AxisLeft, type AxisScale } from "./Axis";
export { ChartDataTable, type ChartTableColumn } from "./ChartDataTable";
export {
  ChartFrame,
  chartDimensions,
  DEFAULT_MARGIN,
  type ChartDimensions,
  type Margin,
} from "./ChartFrame";
export { ChartPoint, markerPath, type PointShape } from "./ChartPoint";
export { ChartTooltip, TooltipRows } from "./ChartTooltip";
export {
  availableBands,
  centralBand,
  hasLevel,
  quantileAt,
  type Band,
  type QuantileMap,
} from "./bands";
export { clamp, nearestIndex } from "./geometry";
export { Crosshair, HoverLayer } from "./HoverLayer";
export { Legend, type LegendMark } from "./Legend";
export {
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
export {
  KEYBOARD_HINT,
  KEYBOARD_HINT_SERIES,
  chartPointTarget,
  handleChartPointKey,
  useRovingPoints,
} from "./roving";
export { useElementWidth } from "./useElementWidth";
