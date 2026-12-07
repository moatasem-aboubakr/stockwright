import type { ReactNode } from "react";

import { cx } from "../lib/cx";
import { Icon, type IconName } from "./Icon";

export type Tone = "info" | "success" | "warning" | "danger";

const ICONS: Record<Tone, IconName> = {
  info: "info",
  success: "success",
  warning: "warning",
  danger: "error",
};

/**
 * An inline message. Static guidance is plain content; set `live` when the message appears in response to
 * an action so screen readers announce it (role="alert" for danger, role="status" otherwise).
 */
export function Alert({
  tone = "info",
  title,
  children,
  actions,
  live = false,
  className,
}: {
  tone?: Tone;
  title?: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
  live?: boolean;
  className?: string;
}) {
  const role = live ? (tone === "danger" ? "alert" : "status") : undefined;
  return (
    <div className={cx("sw-alert", `sw-alert--${tone}`, className)} role={role}>
      <Icon name={ICONS[tone]} className="sw-alert__icon" size={18} />
      <div className="sw-alert__body">
        {title && <p className="sw-alert__title">{title}</p>}
        {children && <div className="sw-alert__text">{children}</div>}
        {actions && <div className="sw-alert__actions">{actions}</div>}
      </div>
    </div>
  );
}
