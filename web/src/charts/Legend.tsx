import { cx } from "../lib/cx";

export type LegendMark =
  | "actual"
  | "median"
  | "band-core"
  | "band-inner"
  | "band-outer"
  | "reference"
  | "breach"
  | "series-1"
  | "series-2"
  | "series-3"
  | "series-4";

/** A chart legend; marks use the same token classes as the chart, plus a text label. */
export function Legend({
  items,
  className,
}: {
  items: readonly {
    mark: LegendMark;
    label: string;
    shape?: "line" | "dashed" | "area" | "point" | "square" | "triangle";
  }[];
  className?: string;
}) {
  return (
    <ul className={cx("sw-legend", className)}>
      {items.map((item) => {
        const shape = item.shape ?? (item.mark.startsWith("band") ? "area" : "line");
        return (
          <li key={`${item.mark}-${item.label}`} className="sw-legend__item">
            <svg width="20" height="12" viewBox="0 0 20 12" aria-hidden="true" focusable="false">
              {shape === "area" && (
                <rect className={`sw-mark-fill--${item.mark}`} width="20" height="12" rx="2" />
              )}
              {shape === "point" && (
                <circle className={`sw-mark-fill--${item.mark}`} cx="10" cy="6" r="4" />
              )}
              {shape === "square" && (
                <rect className={`sw-mark-fill--${item.mark}`} x="6" y="2" width="8" height="8" />
              )}
              {shape === "triangle" && (
                <path className={`sw-mark-fill--${item.mark}`} d="M10 1.5 L15 10.5 L5 10.5 Z" />
              )}
              {(shape === "line" || shape === "dashed") && (
                <line
                  className={cx(
                    `sw-mark-stroke--${item.mark}`,
                    shape === "dashed" && "sw-mark--dashed",
                  )}
                  x1="0"
                  x2="20"
                  y1="6"
                  y2="6"
                />
              )}
            </svg>
            <span>{item.label}</span>
          </li>
        );
      })}
    </ul>
  );
}
