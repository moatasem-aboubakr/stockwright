/**
 * A data table with a caption, sortable column headers (aria-sort on the header, a button inside it),
 * and loading, error and empty states in place of rows. Sorting is client-side by default; pass `sort`
 * and `onSortChange` to sort on the server instead. The scroll container is focusable and labelled so
 * keyboard users can scroll wide tables (WCAG 2.1.1).
 */
import { useId, useMemo, useState, type ReactNode } from "react";

import { userMessage } from "../api/errors";
import { cx } from "../lib/cx";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { Skeleton } from "./Skeleton";

export type SortDirection = "ascending" | "descending";
export interface SortState {
  columnId: string;
  direction: SortDirection;
}

type SortValue = string | number | Date | null | undefined;

export interface Column<Row> {
  id: string;
  header: ReactNode;
  cell: (row: Row) => ReactNode;
  /** Makes the column sortable. */
  sortValue?: (row: Row) => SortValue;
  align?: "start" | "end";
  /** Numeric columns are end-aligned with tabular figures. */
  numeric?: boolean;
  /** Visually hide the header text (e.g. an actions column); it stays available to screen readers. */
  hideHeader?: boolean;
  /** Use a row header (<th scope="row">) for this column's cells. */
  rowHeader?: boolean;
}

export interface DataTableProps<Row> {
  caption: ReactNode;
  /** Keep the caption for screen readers only (when a visible heading already names the table). */
  captionHidden?: boolean;
  columns: readonly Column<Row>[];
  rows: readonly Row[] | undefined;
  rowKey: (row: Row) => string;
  loading?: boolean;
  error?: unknown;
  onRetry?: () => void;
  empty?: ReactNode;
  sort?: SortState | null;
  onSortChange?: (sort: SortState) => void;
  defaultSort?: SortState;
  loadingRows?: number;
  density?: "comfortable" | "compact";
  className?: string;
}

function compare(a: SortValue, b: SortValue): number {
  if (a === b) return 0;
  // Missing values sort last in either direction.
  if (a === null || a === undefined) return 1;
  if (b === null || b === undefined) return -1;
  if (a instanceof Date && b instanceof Date) return a.getTime() - b.getTime();
  if (typeof a === "number" && typeof b === "number") return a - b;
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" });
}

function isEnd(column: Column<never>): boolean {
  return column.numeric === true || column.align === "end";
}

export function sortRows<Row>(
  rows: readonly Row[],
  columns: readonly Column<Row>[],
  sort: SortState | null | undefined,
): readonly Row[] {
  const column = sort ? columns.find((c) => c.id === sort.columnId) : undefined;
  if (!sort || !column?.sortValue) return rows;
  const value = column.sortValue;
  const sign = sort.direction === "ascending" ? 1 : -1;
  return [...rows].sort((x, y) => {
    const a = value(x);
    const b = value(y);
    if (a === null || a === undefined || b === null || b === undefined) return compare(a, b);
    return sign * compare(a, b);
  });
}

export function DataTable<Row>({
  caption,
  captionHidden = false,
  columns,
  rows,
  rowKey,
  loading = false,
  error,
  onRetry,
  empty = "Nothing here yet.",
  sort: controlledSort,
  onSortChange,
  defaultSort,
  loadingRows = 3,
  density = "comfortable",
  className,
}: DataTableProps<Row>) {
  const captionId = `table${useId()}`;
  const [localSort, setLocalSort] = useState<SortState | null>(defaultSort ?? null);
  const controlled = onSortChange !== undefined;
  const sort = controlled ? (controlledSort ?? null) : localSort;
  const shown = useMemo(
    () => (rows === undefined ? [] : controlled ? rows : sortRows(rows, columns, sort)),
    [rows, columns, sort, controlled],
  );
  const hasError = error !== undefined && error !== null;
  const showLoading = loading && !hasError;

  function toggle(column: Column<Row>) {
    const next: SortState =
      sort?.columnId === column.id
        ? {
            columnId: column.id,
            direction: sort.direction === "ascending" ? "descending" : "ascending",
          }
        : { columnId: column.id, direction: "ascending" };
    if (controlled) onSortChange(next);
    else setLocalSort(next);
  }

  let body: ReactNode;
  if (hasError) {
    body = (
      <tr>
        <td colSpan={columns.length} className="sw-table__state">
          <div className="sw-table__error" role="alert">
            <Icon name="error" size={18} />
            <span>{userMessage(error)}</span>
            {onRetry && (
              <Button size="sm" onClick={onRetry}>
                Try again
              </Button>
            )}
          </div>
        </td>
      </tr>
    );
  } else if (showLoading) {
    body = Array.from({ length: loadingRows }, (_, i) => (
      <tr key={`loading-${i}`} aria-hidden="true">
        {columns.map((column) => (
          <td key={column.id}>
            <Skeleton width={column.numeric ? "40" : "80"} />
          </td>
        ))}
      </tr>
    ));
  } else if (shown.length === 0) {
    body = (
      <tr>
        <td colSpan={columns.length} className="sw-table__state">
          <div className="sw-table__empty">{empty}</div>
        </td>
      </tr>
    );
  } else {
    body = shown.map((row) => (
      <tr key={rowKey(row)}>
        {columns.map((column) => {
          const classes = cx(isEnd(column) && "sw-table__cell--end", column.numeric && "sw-num");
          return column.rowHeader ? (
            <th key={column.id} scope="row" className={classes}>
              {column.cell(row)}
            </th>
          ) : (
            <td key={column.id} className={classes || undefined}>
              {column.cell(row)}
            </td>
          );
        })}
      </tr>
    ));
  }

  return (
    <div
      className={cx("sw-table-scroll", className)}
      role="region"
      aria-labelledby={captionId}
      // A focusable scroll container lets keyboard users scroll wide tables.
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
    >
      <table
        className={cx("sw-table", `sw-table--${density}`)}
        aria-busy={showLoading || undefined}
      >
        <caption
          id={captionId}
          className={captionHidden ? "sw-visually-hidden" : "sw-table__caption"}
        >
          {caption}
          {showLoading && <span className="sw-visually-hidden"> (loading)</span>}
        </caption>
        <thead>
          <tr>
            {columns.map((column) => {
              const active = sort?.columnId === column.id;
              const end = isEnd(column);
              return (
                <th
                  key={column.id}
                  scope="col"
                  aria-sort={column.sortValue && active ? sort.direction : undefined}
                  className={cx(end && "sw-table__cell--end")}
                >
                  {column.sortValue ? (
                    <button
                      type="button"
                      className={cx("sw-table__sort", active && "sw-table__sort--active")}
                      onClick={() => toggle(column)}
                    >
                      <span className={column.hideHeader ? "sw-visually-hidden" : undefined}>
                        {column.header}
                      </span>
                      <Icon
                        name={
                          active
                            ? sort.direction === "ascending"
                              ? "sortAsc"
                              : "sortDesc"
                            : "sortNone"
                        }
                        size={14}
                      />
                    </button>
                  ) : (
                    <span className={column.hideHeader ? "sw-visually-hidden" : undefined}>
                      {column.header}
                    </span>
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>{body}</tbody>
      </table>
    </div>
  );
}
