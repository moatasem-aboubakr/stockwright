import { useId, type MouseEvent } from "react";

import type { ErrorSummaryItem } from "../lib/forms";
import { Icon } from "./Icon";

/**
 * Every error of a submitted form in one place, at the top of the form (see useFormErrors). It takes
 * focus when shown, so the heading and the list are read out; each item links to its field, and fields
 * the form doesn't show are listed as text. Inline errors stay next to their fields.
 */
export function ErrorSummary({ items }: { items: readonly ErrorSummaryItem[] }) {
  const id = useId();
  if (items.length === 0) return null;
  const titleId = `errors${id}`;

  function jump(event: MouseEvent<HTMLAnchorElement>, targetId: string) {
    const target = document.getElementById(targetId);
    if (!target) return;
    // Focus the field itself (focusing scrolls it into view) rather than changing the URL fragment.
    event.preventDefault();
    target.focus();
  }

  return (
    <div
      className="sw-alert sw-alert--danger sw-error-summary"
      data-error-summary=""
      tabIndex={-1}
      role="group"
      aria-labelledby={titleId}
    >
      <Icon name="error" className="sw-alert__icon" size={18} />
      <div className="sw-alert__body">
        <h2 className="sw-alert__title sw-error-summary__title" id={titleId}>
          {items.length === 1 ? "There is a problem" : `There are ${items.length} problems`}
        </h2>
        <ul className="sw-error-summary__list">
          {items.map((item, index) => (
            <li key={index}>
              {item.targetId ? (
                <a href={`#${item.targetId}`} onClick={(event) => jump(event, item.targetId ?? "")}>
                  {item.label}: {item.message}
                </a>
              ) : (
                <span>
                  {item.label}: {item.message}
                </span>
              )}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
