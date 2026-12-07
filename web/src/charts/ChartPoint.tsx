/**
 * A data point that keyboard and pointer users can inspect. It is focusable (Tab moves through points in
 * document order), names itself with `label` (read by screen readers on focus), shows a focus ring, and
 * reports focus/hover so the chart can show a tooltip. Use inside a ChartFrame with `interactive`.
 *
 * The marker shape is a secondary encoding next to colour (circle, square, triangle), so series never
 * differ by colour alone.
 */
import { cx } from "../lib/cx";
import type { LegendMark } from "./Legend";

export type PointShape = "circle" | "square" | "triangle";

/** SVG path for a marker centred on (0, 0) with the given radius. */
export function markerPath(shape: PointShape, radius: number): string {
  const r = radius;
  if (shape === "square") {
    const s = r * 0.9;
    return `M${-s},${-s}H${s}V${s}H${-s}Z`;
  }
  if (shape === "triangle") {
    const h = r * 1.15;
    return `M0,${-h}L${h},${h * 0.8}L${-h},${h * 0.8}Z`;
  }
  return `M${-r},0A${r},${r} 0 1,0 ${r},0A${r},${r} 0 1,0 ${-r},0Z`;
}

export function ChartPoint({
  x,
  y,
  label,
  mark,
  shape = "circle",
  radius = 4.5,
  active = false,
  focusable = true,
  onActivate,
  onDeactivate,
  className,
}: {
  x: number;
  y: number;
  /** Full text alternative, e.g. "Week of 7 Dec 2026: 82% covered". */
  label: string;
  mark: LegendMark;
  shape?: PointShape;
  radius?: number;
  active?: boolean;
  focusable?: boolean;
  onActivate?: () => void;
  onDeactivate?: () => void;
  className?: string;
}) {
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  const handlers = {
    onFocus: () => onActivate?.(),
    onBlur: () => onDeactivate?.(),
    onPointerEnter: () => onActivate?.(),
    onPointerLeave: () => onDeactivate?.(),
  };
  return (
    <g
      className={cx("sw-chart-point", active && "sw-chart-point--active", className)}
      transform={`translate(${x},${y})`}
      {...(focusable
        ? { tabIndex: 0, role: "img", "aria-label": label, ...handlers }
        : { "aria-hidden": true, ...handlers })}
    >
      {/* A transparent target larger than the mark (WCAG 2.5.8 target size for pointer users). */}
      <circle className="sw-chart-point__hit" r={Math.max(12, radius + 6)} />
      <circle className="sw-chart-point__ring" r={radius + 4} />
      <path
        className={cx("sw-chart-point__mark", `sw-mark-fill--${mark}`)}
        d={markerPath(shape, radius)}
      />
    </g>
  );
}
