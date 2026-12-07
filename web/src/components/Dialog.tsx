/**
 * A modal dialog (WAI-ARIA dialog pattern):
 *   - rendered in a portal; everything else on the page is made inert while it is open,
 *   - focus moves inside on open (to `initialFocusRef`, else the first field, else the dialog) and is
 *     trapped there; if content swapped in place removes the focused element, focus is placed again
 *     the same way; it returns to the element that opened it on close,
 *   - Escape and the close button dismiss it (unless `dismissible` is false while an action runs),
 *   - labelled by its title and described by its description.
 */
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";

import { cx } from "../lib/cx";
import { Icon } from "./Icon";

const FOCUSABLE = [
  "a[href]",
  "area[href]",
  "button:not([disabled])",
  "input:not([disabled]):not([type='hidden'])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "iframe",
  "[contenteditable='true']",
  "[tabindex]:not([tabindex='-1'])",
].join(",");

export function focusableWithin(root: HTMLElement): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
    (el) => !el.closest("[inert]") && !el.hasAttribute("hidden"),
  );
}

/**
 * Make every other child of <body> inert; returns the function that restores them. Live regions marked
 * `data-sw-live-region` (the toasts) stay as they are so announcements made while a dialog is open, or
 * as it closes, are not lost. The dialog's focus trap still keeps keyboard focus inside the dialog.
 */
function isolate(container: HTMLElement): () => void {
  const changed: HTMLElement[] = [];
  for (const child of Array.from(document.body.children)) {
    if (
      child === container ||
      !(child instanceof HTMLElement) ||
      child.hasAttribute("inert") ||
      child.hasAttribute("data-sw-live-region")
    )
      continue;
    child.setAttribute("inert", "");
    changed.push(child);
  }
  document.body.classList.add("sw-scroll-locked");
  return () => {
    for (const el of changed) el.removeAttribute("inert");
    if (!document.querySelector("[data-sw-dialog]"))
      document.body.classList.remove("sw-scroll-locked");
  };
}

/** Initial focus: `initialFocusRef`, else `[data-autofocus]`, else the first field, else the panel. */
function focusInitial(panel: HTMLElement, initialFocusRef?: RefObject<HTMLElement | null>) {
  const target =
    initialFocusRef?.current ??
    panel.querySelector<HTMLElement>("[data-autofocus]") ??
    panel.querySelector<HTMLElement>("input:not([disabled]), select, textarea") ??
    panel;
  target.focus();
}

export interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  /** Buttons, right-aligned at the bottom. */
  footer?: ReactNode;
  initialFocusRef?: RefObject<HTMLElement | null>;
  size?: "sm" | "md" | "lg";
  /** False while an action is in flight: Escape, backdrop and the close button do nothing. */
  dismissible?: boolean;
  role?: "dialog" | "alertdialog";
}

export function Dialog(props: DialogProps) {
  if (!props.open) return null;
  return <OpenDialog {...props} />;
}

function OpenDialog({
  onClose,
  title,
  description,
  children,
  footer,
  initialFocusRef,
  size = "md",
  dismissible = true,
  role = "dialog",
}: DialogProps) {
  const id = useId();
  const titleId = `dialog${id}-title`;
  const descriptionId = description ? `dialog${id}-description` : undefined;
  const containerRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const dismissibleRef = useRef(dismissible);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    dismissibleRef.current = dismissible;
    onCloseRef.current = onClose;
  });

  useEffect(() => {
    const container = containerRef.current;
    const panel = panelRef.current;
    if (!container || !panel) return undefined;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const restore = isolate(container);
    focusInitial(panel, initialFocusRef);
    return () => {
      restore();
      // If the opener went away (e.g. the row it belonged to was deleted), land on the page heading.
      if (opener?.isConnected) opener.focus();
      else document.querySelector<HTMLElement>("[data-page-heading]")?.focus();
    };
    // Focus is placed once, when the dialog opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A dialog can swap its content in place (a result replacing the form, recovery codes replacing the
  // setup steps). React keeps this instance, and the focused button is removed, so focus falls to
  // <body>, where the Escape and Tab handlers on the panel never see a key. After every render, if focus
  // was lost that way and no dialog above this one holds it, place it again as on open.
  useEffect(() => {
    const container = containerRef.current;
    const panel = panelRef.current;
    if (!container || !panel || container.hasAttribute("inert")) return;
    const active = document.activeElement;
    if (active === null || active === document.body) focusInitial(panel, initialFocusRef);
  });

  const requestClose = useCallback(() => {
    if (dismissibleRef.current) onCloseRef.current();
  }, []);

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      event.stopPropagation();
      requestClose();
      return;
    }
    if (event.key !== "Tab" || !panelRef.current) return;
    const items = focusableWithin(panelRef.current);
    if (items.length === 0) {
      event.preventDefault();
      panelRef.current.focus();
      return;
    }
    const first = items.at(0);
    const last = items.at(-1);
    if (!first || !last) return;
    const active = document.activeElement;
    if (event.shiftKey && (active === first || active === panelRef.current)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  }

  return createPortal(
    <div ref={containerRef} className="sw-dialog-root" data-sw-dialog="">
      <div
        className="sw-dialog-backdrop"
        aria-hidden="true"
        onMouseDown={(event) => {
          if (event.target === event.currentTarget) requestClose();
        }}
      />
      {/* The keydown handler implements the focus trap and Escape for the whole dialog. */}
      {/* The panel has role="dialog" (set via a prop, which the linter cannot see). */}
      {/* eslint-disable-next-line jsx-a11y/no-static-element-interactions */}
      <div
        ref={panelRef}
        className={cx("sw-dialog", `sw-dialog--${size}`)}
        role={role}
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descriptionId}
        tabIndex={-1}
        onKeyDown={handleKeyDown}
      >
        <div className="sw-dialog__header">
          <h2 className="sw-dialog__title" id={titleId}>
            {title}
          </h2>
          {dismissible && (
            <button type="button" className="sw-icon-button" onClick={requestClose}>
              <Icon name="close" label="Close" />
            </button>
          )}
        </div>
        {description && (
          <p className="sw-dialog__description" id={descriptionId}>
            {description}
          </p>
        )}
        {children && <div className="sw-dialog__body">{children}</div>}
        {footer && <div className="sw-dialog__footer">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}
