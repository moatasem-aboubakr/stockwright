/**
 * Tabs (WAI-ARIA tabs pattern, automatic activation): arrow keys move between tabs, Home/End jump to the
 * ends, only the selected tab is in the tab order, and the panel is focusable.
 */
import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { cx } from "../lib/cx";

export interface TabItem {
  id: string;
  label: ReactNode;
  panel: ReactNode;
  disabled?: boolean;
}

export function Tabs({
  label,
  items,
  selectedId,
  onSelect,
  className,
}: {
  /** Accessible name of the tab list. */
  label: string;
  items: readonly TabItem[];
  selectedId?: string;
  onSelect?: (id: string) => void;
  className?: string;
}) {
  const base = `tabs${useId()}`;
  const [localSelected, setLocalSelected] = useState(items.find((i) => !i.disabled)?.id ?? "");
  const selected = selectedId ?? localSelected;
  const refs = useRef(new Map<string, HTMLButtonElement>());
  const enabled = items.filter((item) => !item.disabled);

  function select(id: string, focus: boolean) {
    if (selectedId === undefined) setLocalSelected(id);
    onSelect?.(id);
    if (focus) refs.current.get(id)?.focus();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    const index = enabled.findIndex((item) => item.id === selected);
    let next: TabItem | undefined;
    if (event.key === "ArrowRight") next = enabled[(index + 1) % enabled.length];
    else if (event.key === "ArrowLeft")
      next = enabled[(index - 1 + enabled.length) % enabled.length];
    else if (event.key === "Home") next = enabled[0];
    else if (event.key === "End") next = enabled[enabled.length - 1];
    if (next) {
      event.preventDefault();
      select(next.id, true);
    }
  }

  const active = items.find((item) => item.id === selected);
  return (
    <div className={cx("sw-tabs", className)}>
      <div role="tablist" aria-label={label} className="sw-tabs__list">
        {items.map((item) => {
          const isSelected = item.id === selected;
          return (
            <button
              key={item.id}
              ref={(el) => {
                if (el) refs.current.set(item.id, el);
                else refs.current.delete(item.id);
              }}
              type="button"
              role="tab"
              id={`${base}-tab-${item.id}`}
              aria-selected={isSelected}
              aria-controls={`${base}-panel-${item.id}`}
              tabIndex={isSelected ? 0 : -1}
              disabled={item.disabled}
              className="sw-tabs__tab"
              onClick={() => select(item.id, false)}
              onKeyDown={handleKeyDown}
            >
              {item.label}
            </button>
          );
        })}
      </div>
      {active && (
        <div
          role="tabpanel"
          id={`${base}-panel-${active.id}`}
          aria-labelledby={`${base}-tab-${active.id}`}
          // The APG tabs pattern makes the panel focusable so keyboard users can reach its content.
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          className="sw-tabs__panel"
        >
          {active.panel}
        </div>
      )}
    </div>
  );
}
