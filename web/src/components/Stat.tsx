import type { ReactNode } from "react";

import { cx } from "../lib/cx";

/** A grid of key figures; children are <Stat>s. Rendered as a description list. */
export function StatGrid({ children, className }: { children: ReactNode; className?: string }) {
  return <dl className={cx("sw-stat-grid", className)}>{children}</dl>;
}

export function Stat({
  label,
  value,
  unit,
  detail,
  tone,
}: {
  label: ReactNode;
  value: ReactNode;
  unit?: ReactNode;
  /** Context under the value: a comparison, an interval or a date. */
  detail?: ReactNode;
  tone?: "success" | "warning" | "danger";
}) {
  return (
    <div className={cx("sw-stat", tone && `sw-stat--${tone}`)}>
      <dt className="sw-stat__label">{label}</dt>
      <dd className="sw-stat__value sw-num">
        {value}
        {unit && <span className="sw-stat__unit"> {unit}</span>}
      </dd>
      {detail && <dd className="sw-stat__detail">{detail}</dd>}
    </div>
  );
}
