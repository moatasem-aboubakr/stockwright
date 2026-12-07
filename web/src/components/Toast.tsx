/**
 * Transient notifications. Two live regions exist from the first render so announcements are reliable:
 * a polite one (role="status") for confirmations and an assertive one (role="alert") for failures.
 * Confirmations disappear after a while (paused while hovered or focused); failures stay until
 * dismissed (WCAG 2.2.1).
 *
 * The regions are rendered straight into <body> and marked `data-sw-live-region`, which modal dialogs
 * leave out when they make the rest of the page inert: a toast raised as a dialog closes (for example
 * the confirmation after a ConfirmDialog action) would otherwise land in an inert, hence unannounced,
 * region.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { cx } from "../lib/cx";
import { Icon, type IconName } from "./Icon";
import { ToastContext, type ToastApi, type ToastInput, type ToastTone } from "./ToastContext";

interface ToastItem extends ToastInput {
  id: string;
  tone: ToastTone;
}

const AUTO_DISMISS_MS = 6000;
const MAX_VISIBLE = 4;
const ICONS: Record<ToastTone, IconName> = {
  info: "info",
  success: "success",
  warning: "warning",
  danger: "error",
};

let counter = 0;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const dismiss = useCallback((id: string) => {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);

  const show = useCallback((input: ToastInput) => {
    counter += 1;
    const id = `toast-${counter}`;
    setToasts((current) =>
      [...current, { ...input, tone: input.tone ?? "info", id }].slice(-MAX_VISIBLE),
    );
    return id;
  }, []);

  const api = useMemo<ToastApi>(() => ({ show, dismiss }), [show, dismiss]);
  const polite = toasts.filter((toast) => toast.tone !== "danger");
  const assertive = toasts.filter((toast) => toast.tone === "danger");

  return (
    <ToastContext value={api}>
      {children}
      {createPortal(
        <ToastRegions polite={polite} assertive={assertive} dismiss={dismiss} />,
        document.body,
      )}
    </ToastContext>
  );
}

function ToastRegions({
  polite,
  assertive,
  dismiss,
}: {
  polite: readonly ToastItem[];
  assertive: readonly ToastItem[];
  dismiss: (id: string) => void;
}) {
  return (
    <div className="sw-toasts" data-sw-live-region="">
      <div role="status" aria-live="polite" className="sw-toasts__region">
        {polite.map((toast) => (
          <Toast key={toast.id} toast={toast} onDismiss={dismiss} autoDismiss />
        ))}
      </div>
      <div role="alert" aria-live="assertive" className="sw-toasts__region">
        {assertive.map((toast) => (
          <Toast key={toast.id} toast={toast} onDismiss={dismiss} autoDismiss={false} />
        ))}
      </div>
    </div>
  );
}

function Toast({
  toast,
  onDismiss,
  autoDismiss,
}: {
  toast: ToastItem;
  onDismiss: (id: string) => void;
  autoDismiss: boolean;
}) {
  const [paused, setPaused] = useState(false);
  const remaining = useRef(AUTO_DISMISS_MS);

  useEffect(() => {
    if (!autoDismiss || paused) return undefined;
    const started = Date.now();
    const timer = window.setTimeout(() => {
      onDismiss(toast.id);
    }, remaining.current);
    return () => {
      window.clearTimeout(timer);
      remaining.current = Math.max(0, remaining.current - (Date.now() - started));
    };
  }, [autoDismiss, paused, onDismiss, toast.id]);

  return (
    // Hover and focus only pause the auto-dismiss timer; they are not interactions with the element.
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions
    <div
      className={cx("sw-toast", `sw-toast--${toast.tone}`)}
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
    >
      <Icon name={ICONS[toast.tone]} className="sw-toast__icon" size={18} />
      <div className="sw-toast__body">
        <p className="sw-toast__title">{toast.title}</p>
        {toast.description && <div className="sw-toast__text">{toast.description}</div>}
      </div>
      <button type="button" className="sw-icon-button" onClick={() => onDismiss(toast.id)}>
        <Icon name="close" label={`Dismiss: ${toast.title}`} />
      </button>
    </div>
  );
}
