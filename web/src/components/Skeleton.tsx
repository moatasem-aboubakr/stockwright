import { cx } from "../lib/cx";

export type SkeletonWidth = "25" | "40" | "60" | "80" | "100";

/** A placeholder block while content loads. Decorative: pair it with a status message for AT. */
export function Skeleton({
  width = "100",
  height = "text",
  className,
}: {
  width?: SkeletonWidth;
  height?: "text" | "title" | "block";
  className?: string;
}) {
  return (
    <span
      className={cx("sw-skeleton", `sw-skeleton--w${width}`, `sw-skeleton--${height}`, className)}
      aria-hidden="true"
    />
  );
}

export function SkeletonText({ lines = 3 }: { lines?: number }) {
  const widths: SkeletonWidth[] = ["100", "80", "60", "80", "40"];
  return (
    <span className="sw-skeleton-text" aria-hidden="true">
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} width={widths[i % widths.length]} />
      ))}
    </span>
  );
}
