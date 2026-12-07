/**
 * The container every chart is drawn in:
 *   - a <figure> with a visible title (figcaption) and optional summary,
 *   - a responsive SVG sized to its container (ResizeObserver), with role="img" and a text alternative
 *     (`title` + `description`) for screen readers,
 *   - an optional data table behind a disclosure, which is the full accessible equivalent of the chart.
 *
 * Children receive the inner drawing area (after margins) and draw inside a translated <g>.
 *
 * Interactive charts (focusable marks, see ChartPoint) set `interactive`: the SVG becomes a labelled
 * group instead of an image, because an image's children are presentational and must not take focus.
 * The group is described by a visually hidden keyboard hint (one tab stop, arrow keys between points).
 * `overlay` renders HTML (a ChartTooltip) above the SVG, positioned in canvas pixels.
 */
import { useId, type ReactNode } from "react";

import { cx } from "../lib/cx";
import { KEYBOARD_HINT } from "./roving";
import { useElementWidth } from "./useElementWidth";

export interface Margin {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

export interface ChartDimensions {
  width: number;
  height: number;
  innerWidth: number;
  innerHeight: number;
  margin: Margin;
}

export const DEFAULT_MARGIN: Margin = { top: 12, right: 16, bottom: 32, left: 48 };

export function chartDimensions(width: number, height: number, margin: Margin): ChartDimensions {
  return {
    width,
    height,
    margin,
    innerWidth: Math.max(0, width - margin.left - margin.right),
    innerHeight: Math.max(0, height - margin.top - margin.bottom),
  };
}

export function ChartFrame({
  title,
  description,
  summary,
  height = 280,
  minWidth = 280,
  initialWidth = 640,
  margin = DEFAULT_MARGIN,
  legend,
  table,
  tableLabel = "Show the data as a table",
  className,
  interactive = false,
  keyboardHint = KEYBOARD_HINT,
  overlay,
  children,
}: {
  /** Visible chart title; also the start of the SVG's accessible name. */
  title: string;
  /** Text alternative: what the chart shows and its main takeaway. */
  description: string;
  /** Optional visible note under the title (units, interval levels, data period). */
  summary?: ReactNode;
  height?: number;
  minWidth?: number;
  initialWidth?: number;
  margin?: Margin;
  legend?: ReactNode;
  /** The chart's data as a table (see ChartDataTable). */
  table?: ReactNode;
  tableLabel?: string;
  className?: string;
  /** The SVG contains focusable marks: label it as a group rather than an image. */
  interactive?: boolean;
  /** For interactive charts: how to move between points, read as the group's description. */
  keyboardHint?: string;
  /** HTML drawn over the canvas (tooltips); coordinates are canvas pixels, margins included. */
  overlay?: (dimensions: ChartDimensions) => ReactNode;
  children: (dimensions: ChartDimensions) => ReactNode;
}) {
  const id = useId();
  const titleId = `chart${id}-title`;
  const descId = `chart${id}-desc`;
  const hintId = `chart${id}-keys`;
  const [ref, measured] = useElementWidth<HTMLDivElement>(initialWidth);
  const dims = chartDimensions(Math.max(minWidth, measured), height, margin);

  return (
    <figure className={cx("sw-chart", className)}>
      <figcaption className="sw-chart__caption">
        <span className="sw-chart__title">{title}</span>
        {summary && <span className="sw-chart__summary">{summary}</span>}
      </figcaption>
      {legend}
      <div ref={ref} className="sw-chart__canvas">
        <svg
          role={interactive ? "group" : "img"}
          aria-labelledby={`${titleId} ${descId}`}
          aria-describedby={interactive ? hintId : undefined}
          width={dims.width}
          height={dims.height}
          viewBox={`0 0 ${dims.width} ${dims.height}`}
          className="sw-chart__svg"
        >
          <title id={titleId}>{title}</title>
          <desc id={descId}>{description}</desc>
          <g transform={`translate(${margin.left},${margin.top})`}>{children(dims)}</g>
        </svg>
        {overlay?.(dims)}
        {interactive && (
          <p id={hintId} className="sw-visually-hidden">
            {keyboardHint}
          </p>
        )}
      </div>
      {table && (
        <details className="sw-chart__table">
          <summary>{tableLabel}</summary>
          {table}
        </details>
      )}
    </figure>
  );
}
