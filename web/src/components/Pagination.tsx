import { useEffect, useRef, type FocusEvent } from "react";

import { formatInteger } from "../lib/format";
import { Button } from "./Button";
import { Icon } from "./Icon";

type Direction = "previous" | "next";

/**
 * Previous/next paging for cursor or offset APIs. With `range` it also says which rows are shown
 * ("51–100 of 1,234"); the summary is a polite live region so page changes are announced.
 *
 * `label` names the navigation landmark and must be unique on the page ("Uploads pagination").
 *
 * Focus: a disabled button can't hold focus, so when paging reaches the first or last page while focus is
 * on the button just used, focus moves to the range summary (which reads out the rows now shown), or to
 * the other button when there is no summary. It never moves when focus is elsewhere.
 */
export function Pagination({
  label,
  hasPrevious,
  hasNext,
  onPrevious,
  onNext,
  previousLabel = "Previous",
  nextLabel = "Next",
  range,
  pending = false,
}: {
  label: string;
  hasPrevious: boolean;
  hasNext: boolean;
  onPrevious: () => void;
  onNext: () => void;
  previousLabel?: string;
  nextLabel?: string;
  range?: { from: number; to: number; total?: number | null };
  pending?: boolean;
}) {
  const navRef = useRef<HTMLElement>(null);
  const summaryRef = useRef<HTMLParagraphElement>(null);
  const previousRef = useRef<HTMLButtonElement>(null);
  const nextRef = useRef<HTMLButtonElement>(null);
  /** The button last used, while focus may still be on it. */
  const used = useRef<Direction | null>(null);

  useEffect(() => {
    const direction = used.current;
    if (direction === null) return;
    const button = direction === "next" ? nextRef.current : previousRef.current;
    const stillAvailable = direction === "next" ? hasNext : hasPrevious;
    if (!button || stillAvailable) return;
    used.current = null;
    // Browsers drop focus to <body> when the focused button is disabled; others leave it on the button.
    const active = document.activeElement;
    if (active !== button && active !== document.body && active !== null) return;
    const other = direction === "next" ? previousRef.current : nextRef.current;
    const otherAvailable = direction === "next" ? hasPrevious : hasNext;
    if (range && summaryRef.current) summaryRef.current.focus();
    else if (other && otherAvailable) other.focus();
    else navRef.current?.focus();
  }, [hasNext, hasPrevious, range]);

  function press(direction: Direction, action: () => void) {
    used.current = direction;
    action();
  }

  /**
   * Focus left the button for something else on purpose: stop looking after it. (A button being disabled
   * blurs with no related target, which is the case the effect handles.)
   */
  function leave(event: FocusEvent<HTMLButtonElement>) {
    const to = event.relatedTarget;
    if (to instanceof Node && !navRef.current?.contains(to)) used.current = null;
  }

  return (
    <nav ref={navRef} className="sw-pagination" aria-label={label} tabIndex={-1}>
      <p
        ref={summaryRef}
        className="sw-pagination__summary sw-num"
        aria-live="polite"
        tabIndex={range ? -1 : undefined}
      >
        {range &&
          (range.to < range.from
            ? "No rows"
            : `${formatInteger(range.from)}–${formatInteger(range.to)}${
                range.total !== undefined && range.total !== null
                  ? ` of ${formatInteger(range.total)}`
                  : ""
              }`)}
      </p>
      <div className="sw-pagination__buttons">
        <Button
          ref={previousRef}
          size="sm"
          onClick={() => press("previous", onPrevious)}
          onBlur={leave}
          disabled={!hasPrevious}
          loading={pending && hasPrevious}
          icon={<Icon name="chevronLeft" />}
        >
          {previousLabel}
        </Button>
        <Button
          ref={nextRef}
          size="sm"
          onClick={() => press("next", onNext)}
          onBlur={leave}
          disabled={!hasNext}
          loading={pending && hasNext}
        >
          {nextLabel}
          <Icon name="chevronRight" />
        </Button>
      </div>
    </nav>
  );
}
