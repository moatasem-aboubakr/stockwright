import { useId } from "react";

import { cx } from "../lib/cx";
import { formatInteger } from "../lib/format";

/**
 * Usage against a limit (plan entitlements). The bar is SVG, so its width needs no inline style; the
 * numbers are always shown as text. Warns at 80% and flags at 100%.
 */
export function Meter({
  label,
  value,
  max,
  unit,
}: {
  label: string;
  value: number;
  max: number;
  unit?: string;
}) {
  const id = useId();
  const ratio = max > 0 ? Math.min(1, Math.max(0, value / max)) : 1;
  const tone = value >= max ? "danger" : ratio >= 0.8 ? "warning" : "normal";
  const text = `${formatInteger(value)} of ${formatInteger(max)}${unit ? ` ${unit}` : ""}`;
  return (
    <div className={cx("sw-meter", `sw-meter--${tone}`)}>
      <div className="sw-meter__header">
        <span className="sw-meter__label" id={`meter${id}`}>
          {label}
        </span>
        <span className="sw-meter__value sw-num">{text}</span>
      </div>
      <div
        role="meter"
        aria-labelledby={`meter${id}`}
        aria-valuemin={0}
        aria-valuemax={max}
        aria-valuenow={Math.min(value, max)}
        aria-valuetext={text}
        className="sw-meter__track"
      >
        <svg viewBox="0 0 100 6" preserveAspectRatio="none" aria-hidden="true" focusable="false">
          <rect className="sw-meter__rail" x="0" y="0" width="100" height="6" rx="3" />
          <rect className="sw-meter__fill" x="0" y="0" width={ratio * 100} height="6" rx="3" />
        </svg>
      </div>
    </div>
  );
}
