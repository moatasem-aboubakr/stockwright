import type { ReactNode } from "react";

import { cx } from "../lib/cx";

export type BadgeTone = "neutral" | "accent" | "info" | "success" | "warning" | "danger";

/** A short status label. The text carries the meaning; colour only reinforces it. */
export function Badge({
  tone = "neutral",
  children,
  className,
}: {
  tone?: BadgeTone;
  children: ReactNode;
  className?: string;
}) {
  return <span className={cx("sw-badge", `sw-badge--${tone}`, className)}>{children}</span>;
}
