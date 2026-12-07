/**
 * SVG axes for d3 scales (linear, time, band). Tick labels use tabular figures and the axis colour token;
 * optional grid lines span the drawing area. Axes are decorative for assistive technology: the frame's
 * text alternative and data table carry the information.
 */

export interface AxisScale<D> {
  (value: D): number | undefined;
  domain(): D[];
  range(): number[];
  ticks?: (count?: number) => D[];
  bandwidth?: () => number;
}

function tickValuesOf<D>(
  scale: AxisScale<D>,
  count: number,
  explicit?: readonly D[],
): readonly D[] {
  if (explicit) return explicit;
  if (scale.ticks) return scale.ticks(count);
  return scale.domain();
}

function position<D>(scale: AxisScale<D>, value: D): number | undefined {
  const at = scale(value);
  if (at === undefined || !Number.isFinite(at)) return undefined;
  return scale.bandwidth ? at + scale.bandwidth() / 2 : at;
}

interface AxisProps<D> {
  scale: AxisScale<D>;
  /** Approximate number of ticks for continuous scales. */
  ticks?: number;
  tickValues?: readonly D[];
  format?: (value: D) => string;
  /** Length of grid lines across the plot (inner height for a bottom axis, inner width for a left one). */
  gridLength?: number;
  label?: string;
}

function defaultFormat(value: unknown): string {
  if (value instanceof Date)
    return value.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  if (typeof value === "number") return new Intl.NumberFormat().format(value);
  return String(value);
}

export function AxisBottom<D>({
  scale,
  ticks = 6,
  tickValues,
  format = defaultFormat,
  gridLength,
  label,
  offset,
}: AxisProps<D> & { /** y position of the axis (usually the inner height). */ offset: number }) {
  const [start = 0, end = 0] = scale.range();
  return (
    <g className="sw-axis sw-axis--bottom" transform={`translate(0,${offset})`} aria-hidden="true">
      <line className="sw-axis__domain" x1={start} x2={end} />
      {tickValuesOf(scale, ticks, tickValues).map((value, index) => {
        const x = position(scale, value);
        if (x === undefined) return null;
        return (
          <g key={index} transform={`translate(${x},0)`}>
            {gridLength !== undefined && <line className="sw-axis__grid" y1={-gridLength} y2={0} />}
            <line className="sw-axis__tick" y2={5} />
            <text className="sw-axis__label" y={18} textAnchor="middle">
              {format(value)}
            </text>
          </g>
        );
      })}
      {label && (
        <text className="sw-axis__title" x={end} y={30} textAnchor="end">
          {label}
        </text>
      )}
    </g>
  );
}

export function AxisLeft<D>({
  scale,
  ticks = 5,
  tickValues,
  format = defaultFormat,
  gridLength,
  label,
}: AxisProps<D>) {
  const [start = 0, end = 0] = scale.range();
  return (
    <g className="sw-axis sw-axis--left" aria-hidden="true">
      <line className="sw-axis__domain" y1={start} y2={end} />
      {tickValuesOf(scale, ticks, tickValues).map((value, index) => {
        const y = position(scale, value);
        if (y === undefined) return null;
        return (
          <g key={index} transform={`translate(0,${y})`}>
            {gridLength !== undefined && <line className="sw-axis__grid" x1={0} x2={gridLength} />}
            <line className="sw-axis__tick" x2={-5} />
            <text className="sw-axis__label" x={-8} dy="0.32em" textAnchor="end">
              {format(value)}
            </text>
          </g>
        );
      })}
      {label && (
        <text className="sw-axis__title" x={0} y={Math.min(start, end) - 4} textAnchor="start">
          {label}
        </text>
      )}
    </g>
  );
}
