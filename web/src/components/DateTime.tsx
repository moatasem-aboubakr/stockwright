import { formatDate, formatDateTime, formatRelative } from "../lib/format";

/** A machine-readable <time>; `relative` shows "3 hours ago" with the full date as its title. */
export function DateTime({
  value,
  mode = "datetime",
}: {
  value: string | null | undefined;
  mode?: "date" | "datetime" | "relative";
}) {
  if (!value) return <span className="sw-muted">—</span>;
  const full = formatDateTime(value);
  const shown =
    mode === "date" ? formatDate(value) : mode === "relative" ? formatRelative(value) : full;
  return (
    <time dateTime={value} title={mode === "datetime" ? undefined : full} className="sw-num">
      {shown}
    </time>
  );
}
