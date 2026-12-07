import type { ReactNode } from "react";

import { userMessage } from "../api/errors";
import { cx } from "../lib/cx";
import { Alert } from "./Alert";
import { Button } from "./Button";
import { SkeletonText } from "./Skeleton";

export function Spinner({ className }: { className?: string }) {
  return <span className={cx("sw-spinner", className)} aria-hidden="true" />;
}

/** A loading placeholder that is announced politely. */
export function LoadingState({
  label = "Loading…",
  lines = 3,
}: {
  label?: string;
  lines?: number;
}) {
  return (
    <div className="sw-loading" role="status">
      <span className="sw-visually-hidden">{label}</span>
      <SkeletonText lines={lines} />
    </div>
  );
}

/** An error in place of content, with an optional retry. */
export function ErrorState({
  error,
  title = "This couldn't be loaded",
  onRetry,
}: {
  error: unknown;
  title?: string;
  onRetry?: () => void;
}) {
  return (
    <Alert
      tone="danger"
      title={title}
      live
      actions={
        onRetry && (
          <Button size="sm" onClick={onRetry}>
            Try again
          </Button>
        )
      }
    >
      <p>{userMessage(error)}</p>
    </Alert>
  );
}

export function EmptyState({
  title,
  children,
  action,
}: {
  title: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="sw-empty">
      <p className="sw-empty__title">{title}</p>
      {children && <div className="sw-empty__text">{children}</div>}
      {action && <div className="sw-empty__action">{action}</div>}
    </div>
  );
}
