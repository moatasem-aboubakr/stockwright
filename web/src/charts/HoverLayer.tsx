import type { PointerEvent } from "react";

import { nearestIndex } from "./geometry";

/**
 * A transparent rectangle over the plot that reports the data index nearest the pointer along x
 * (crosshair behaviour for line and area charts). `positions` are the x pixel positions of the data,
 * sorted ascending. Pointer-only by design: keyboard and screen-reader users get the same values from
 * focusable points or the chart's data table.
 */
export function HoverLayer({
  width,
  height,
  positions,
  onHover,
}: {
  width: number;
  height: number;
  positions: readonly number[];
  onHover: (index: number | null) => void;
}) {
  function handleMove(event: PointerEvent<SVGRectElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const scale = box.width > 0 ? width / box.width : 1;
    const index = nearestIndex(positions, (event.clientX - box.left) * scale);
    onHover(index >= 0 ? index : null);
  }
  return (
    <rect
      className="sw-chart-hover"
      width={Math.max(0, width)}
      height={Math.max(0, height)}
      aria-hidden="true"
      onPointerMove={handleMove}
      onPointerDown={handleMove}
      onPointerLeave={() => onHover(null)}
    />
  );
}

/** A vertical guide line at x across the plot. */
export function Crosshair({ x, height }: { x: number; height: number }) {
  if (!Number.isFinite(x)) return null;
  return (
    <line className="sw-chart-crosshair" x1={x} x2={x} y1={0} y2={height} aria-hidden="true" />
  );
}
