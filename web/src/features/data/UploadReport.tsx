/**
 * The server-side validation report of one upload (uploads.report, from the ingest contract): file-level
 * errors that rejected the file, warnings, and the count of rows per reason code.
 */
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { Stat, StatGrid } from "../../components/Stat";
import { Spinner } from "../../components/Status";
import { DataTable, type Column } from "../../components/Table";
import { formatInteger } from "../../lib/format";
import { countsAt, numberAt } from "../product/format";
import {
  UPLOAD_STATUS,
  isUploadActive,
  issueLabel,
  reasonDescription,
  reasonLabel,
  sentence,
} from "../product/labels";
import type { UploadView } from "../product/types";

export interface ReportIssue {
  code: string;
  message: string;
  details: Record<string, unknown>;
}

function issuesAt(report: unknown, key: "errors" | "warnings"): ReportIssue[] {
  if (typeof report !== "object" || report === null) return [];
  const list = (report as Record<string, unknown>)[key];
  if (!Array.isArray(list)) return [];
  return list.flatMap((entry: unknown) => {
    if (typeof entry !== "object" || entry === null) return [];
    const { code, message, details } = entry as Record<string, unknown>;
    if (typeof code !== "string") return [];
    return [
      {
        code,
        message: typeof message === "string" ? message : "",
        details:
          typeof details === "object" && details !== null
            ? (details as Record<string, unknown>)
            : {},
      },
    ];
  });
}

/** Column lists in an issue's details ("missing columns: x, y"), shown as code. */
function detailColumns(issue: ReportIssue): string[] {
  const value = issue.details.columns ?? issue.details.missing;
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

export interface ReasonRow {
  code: string;
  count: number;
  kept: boolean;
}

export function reasonRows(report: unknown): ReasonRow[] {
  const quarantined = Object.entries(countsAt(report, "quarantine_reasons")).map(
    ([code, count]) => ({
      code,
      count,
      kept: false,
    }),
  );
  const flagged = Object.entries(countsAt(report, "flagged_reasons")).map(([code, count]) => ({
    code,
    count,
    kept: true,
  }));
  return [...quarantined, ...flagged].sort((a, b) => b.count - a.count);
}

export function UploadReport({
  upload,
  onShowRows,
}: {
  upload: UploadView;
  /** Offered per quarantine reason when the page can filter the quarantined rows. */
  onShowRows?: (reason: string) => void;
}) {
  if (isUploadActive(upload.status)) {
    return (
      <div className="sw-inline" role="status">
        <Spinner />
        <span>
          {UPLOAD_STATUS[upload.status].label}… Each row is checked against the data contract. This
          page updates by itself.
        </span>
      </div>
    );
  }
  const report = upload.report;
  const errors = issuesAt(report, "errors");
  const warnings = issuesAt(report, "warnings");
  const rows = reasonRows(report);
  const stored = numberAt(report, "quarantine_rows_stored");
  const created = numberAt(report, "skus_created");

  const columns: Column<ReasonRow>[] = [
    {
      id: "reason",
      header: "Reason",
      rowHeader: true,
      sortValue: (r) => reasonLabel(r.code),
      cell: (r) => (
        <span className="sw-cell-stack">
          <span>{reasonLabel(r.code)}</span>
          {reasonDescription(r.code) && (
            <span className="sw-muted sw-text-sm">{reasonDescription(r.code)}</span>
          )}
        </span>
      ),
    },
    {
      id: "outcome",
      header: "Outcome",
      sortValue: (r) => (r.kept ? 1 : 0),
      cell: (r) => (r.kept ? "Kept, flagged" : r.code === "cancellation" ? "Handled" : "Held back"),
    },
    {
      id: "count",
      header: "Rows",
      numeric: true,
      sortValue: (r) => r.count,
      cell: (r) => formatInteger(r.count),
    },
    ...(onShowRows
      ? [
          {
            id: "actions",
            header: "Actions",
            hideHeader: true,
            align: "end" as const,
            cell: (r: ReasonRow) =>
              r.kept ? null : (
                <Button size="sm" variant="ghost" onClick={() => onShowRows(r.code)}>
                  Show rows{" "}
                  <span className="sw-visually-hidden">held back as {reasonLabel(r.code)}</span>
                </Button>
              ),
          },
        ]
      : []),
  ];

  return (
    <div className="sw-stack">
      <StatGrid>
        <Stat label="Rows in file" value={formatInteger(upload.rows_total)} />
        <Stat label="Accepted" value={formatInteger(upload.rows_accepted)} />
        <Stat label="Held back" value={formatInteger(upload.rows_quarantined)} />
        {created !== null && <Stat label="New SKUs" value={formatInteger(created)} />}
      </StatGrid>
      {upload.status === "rejected" && (
        <Alert tone="danger" title="The file was rejected; nothing from it was stored">
          {errors.length > 0 ? (
            <ul className="sw-list">
              {errors.map((issue, index) => (
                <li key={`${issue.code}-${index}`}>
                  <strong>{issueLabel(issue.code)}.</strong>{" "}
                  {issue.message && sentence(issue.message)}
                  {detailColumns(issue).length > 0 && (
                    <>
                      {" "}
                      Columns:{" "}
                      {detailColumns(issue).map((c, i) => (
                        <span key={c}>
                          {i > 0 && ", "}
                          <code className="sw-code">{c}</code>
                        </span>
                      ))}
                    </>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p>Fix the file and upload it again.</p>
          )}
        </Alert>
      )}
      {warnings.length > 0 && (
        <Alert tone="warning" title="Warnings">
          <ul className="sw-list">
            {warnings.map((issue, index) => (
              <li key={`${issue.code}-${index}`}>
                <strong>{issueLabel(issue.code)}.</strong>{" "}
                {issue.message && sentence(issue.message)}
              </li>
            ))}
          </ul>
        </Alert>
      )}
      {rows.length > 0 ? (
        <DataTable
          caption="Rows by reason"
          columns={columns}
          rows={rows}
          rowKey={(r) => `${r.kept ? "flagged" : "held"}-${r.code}`}
          density="compact"
        />
      ) : (
        upload.status === "accepted" && <p>Every row passed the checks.</p>
      )}
      {stored !== null && stored < upload.rows_quarantined && (
        <p className="sw-muted sw-text-sm">
          The first {formatInteger(stored)} held-back rows are kept for review; counts above include
          all {formatInteger(upload.rows_quarantined)}.
        </p>
      )}
    </div>
  );
}
