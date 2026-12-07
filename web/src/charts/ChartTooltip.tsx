import type { ReactNode } from "react";

import { cx } from "../lib/cx";

/**
 * A tooltip positioned over the chart canvas at (x, y) in canvas pixels. Its position is applied through
 * the CSSOM (React's style prop), which the CSP permits; no inline style attribute is ever parsed.
 * The content must also be reachable without a pointer (the data table, or keyboard focus on marks).
 */
export function ChartTooltip({
  x,
  y,
  children,
  align = "auto",
  containerWidth,
  className,
}: {
  x: number;
  y: number;
  children: ReactNode;
  /** "auto" flips the tooltip to the left of the point in the right half of the chart. */
  align?: "auto" | "left" | "right";
  containerWidth?: number;
  className?: string;
}) {
  const flip =
    align === "left" ||
    (align === "auto" && containerWidth !== undefined && x > containerWidth / 2);
  return (
    <div
      className={cx("sw-chart-tooltip", flip && "sw-chart-tooltip--flip", className)}
      style={{ transform: `translate(${Math.round(x)}px, ${Math.round(y)}px)` }}
      role="presentation"
    >
      <div className="sw-chart-tooltip__box">{children}</div>
    </div>
  );
}

/** Rows of label/value pairs for a tooltip. */
export function TooltipRows({ rows }: { rows: readonly { label: ReactNode; value: ReactNode }[] }) {
  return (
    <dl className="sw-chart-tooltip__rows">
      {rows.map((row, index) => (
        <div key={index}>
          <dt>{row.label}</dt>
          <dd className="sw-num">{row.value}</dd>
        </div>
      ))}
    </dl>
  );
}
