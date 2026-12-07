import { formatInteger } from "../lib/format";
import { Button } from "./Button";
import { Icon } from "./Icon";

/**
 * Previous/next paging for cursor or offset APIs. With `range` it also says which rows are shown
 * ("51–100 of 1,234"); the summary is a polite live region so page changes are announced.
 */
export function Pagination({
  label = "Pagination",
  hasPrevious,
  hasNext,
  onPrevious,
  onNext,
  previousLabel = "Previous",
  nextLabel = "Next",
  range,
  pending = false,
}: {
  label?: string;
  hasPrevious: boolean;
  hasNext: boolean;
  onPrevious: () => void;
  onNext: () => void;
  previousLabel?: string;
  nextLabel?: string;
  range?: { from: number; to: number; total?: number | null };
  pending?: boolean;
}) {
  return (
    <nav className="sw-pagination" aria-label={label}>
      <p className="sw-pagination__summary sw-num" aria-live="polite">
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
          size="sm"
          onClick={onPrevious}
          disabled={!hasPrevious}
          loading={pending && hasPrevious}
          icon={<Icon name="chevronLeft" />}
        >
          {previousLabel}
        </Button>
        <Button size="sm" onClick={onNext} disabled={!hasNext} loading={pending && hasNext}>
          {nextLabel}
          <Icon name="chevronRight" />
        </Button>
      </div>
    </nav>
  );
}
