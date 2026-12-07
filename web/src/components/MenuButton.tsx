/**
 * A button that discloses a panel of links or actions (disclosure pattern). Escape closes it and returns
 * focus to the button; clicking outside or tabbing away closes it; following a link closes it.
 */
import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import { cx } from "../lib/cx";
import { Icon } from "./Icon";

export function MenuButton({
  label,
  buttonContent,
  children,
  align = "start",
  className,
}: {
  /** Accessible name of the button when its visible content is not descriptive enough. */
  label?: string;
  buttonContent: ReactNode;
  /** The panel content; call `close` after an item is chosen. */
  children: (close: () => void) => ReactNode;
  align?: "start" | "end";
  className?: string;
}) {
  const panelId = `menu${useId()}`;
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return undefined;
    function onPointerDown(event: PointerEvent) {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      if (!rootRef.current?.contains(document.activeElement)) return;
      event.stopPropagation();
      setOpen(false);
      buttonRef.current?.focus();
    }
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const close = () => setOpen(false);

  return (
    <div ref={rootRef} className={cx("sw-menu", className)}>
      <button
        ref={buttonRef}
        type="button"
        className="sw-menu__button"
        aria-expanded={open}
        aria-controls={panelId}
        aria-label={label}
        onClick={() => setOpen((value) => !value)}
      >
        {buttonContent}
        <Icon name="chevronDown" className="sw-menu__chevron" />
      </button>
      {/* Blur only closes the panel when focus leaves it; the panel itself is not interactive. */}
      {/* eslint-disable-next-line jsx-a11y/no-static-element-interactions */}
      <div
        id={panelId}
        className={cx("sw-menu__panel", `sw-menu__panel--${align}`)}
        hidden={!open}
        onBlur={(event) => {
          if (!rootRef.current?.contains(event.relatedTarget)) setOpen(false);
        }}
      >
        {open && children(close)}
      </div>
    </div>
  );
}
