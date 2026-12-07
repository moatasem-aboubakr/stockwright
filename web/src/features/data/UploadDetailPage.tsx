/** One upload: its metadata, the validation report, and the held-back rows with their reason codes. */
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Badge } from "../../components/Badge";
import { DateTime } from "../../components/DateTime";
import { SelectField } from "../../components/Field";
import { Icon } from "../../components/Icon";
import { DescriptionList, Panel } from "../../components/Page";
import { Pagination } from "../../components/Pagination";
import { ErrorState, LoadingState } from "../../components/Status";
import { DataTable, type Column } from "../../components/Table";
import { formatInteger } from "../../lib/format";
import { ProductHeader, usePaging } from "../product/common";
import { formatBytes } from "../product/format";
import { productKeys } from "../product/keys";
import {
  REASONS,
  UPLOAD_STATUS,
  isUploadActive,
  reasonLabel,
  uploadKindLabel,
} from "../product/labels";
import { POLL_MS } from "../product/jobs";
import type { QuarantineReason, QuarantineRow } from "../product/types";
import { SECTION } from "./shared";
import { UploadReport, reasonRows } from "./UploadReport";

const PAGE_SIZE = 50;

function isReason(value: string): value is QuarantineReason {
  return value in REASONS;
}

/** A raw cell as typed in the file; blanks are made visible. */
export function rawCell(value: unknown): string {
  if (value === null || value === undefined || value === "") return "(blank)";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}

export function UploadDetailPage() {
  const { uploadId = "" } = useParams();
  const { org } = useOrg();
  const upload = useQuery({
    queryKey: productKeys.upload(org.id, uploadId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/uploads/{upload_id}", {
          params: { path: { org_id: org.id, upload_id: uploadId } },
        }),
      ),
    refetchInterval: (q) => (isUploadActive(q.state.data?.status) ? POLL_MS : false),
  });
  const [reason, setReason] = useState<QuarantineReason | null>(null);

  const back = (
    <Link to={productPath(org.id, "data")} className="sw-inline sw-inline--tight">
      <Icon name="chevronLeft" /> All uploads
    </Link>
  );

  if (upload.isPending) return <LoadingState label="Loading the upload…" />;
  if (upload.isError) {
    return (
      <div className="sw-stack">
        {back}
        <ErrorState
          error={upload.error}
          title="This upload couldn't be loaded"
          onRetry={() => void upload.refetch()}
        />
      </div>
    );
  }
  const u = upload.data;
  return (
    <div className="sw-stack sw-stack--lg">
      {back}
      <ProductHeader
        title={u.filename}
        section={SECTION}
        eyebrow={`Upload · ${uploadKindLabel(u.kind)}`}
        description={
          <>
            Uploaded <DateTime value={u.created_at} />.
          </>
        }
      />
      <Panel title="Summary">
        <DescriptionList
          items={[
            {
              term: "Status",
              detail: (
                <Badge tone={UPLOAD_STATUS[u.status].tone}>{UPLOAD_STATUS[u.status].label}</Badge>
              ),
            },
            { term: "Contents", detail: uploadKindLabel(u.kind) },
            { term: "Size", detail: formatBytes(u.size_bytes) },
            {
              term: "SHA-256",
              detail: (
                <code
                  className="sw-code"
                  title="Files are stored by this content fingerprint, never by their name."
                >
                  {u.sha256}
                </code>
              ),
            },
            { term: "Last updated", detail: <DateTime value={u.updated_at} /> },
          ]}
        />
      </Panel>
      <Panel title="Validation report">
        <UploadReport upload={u} onShowRows={(code) => setReason(isReason(code) ? code : null)} />
      </Panel>
      {u.rows_quarantined > 0 && (
        <QuarantinePanel
          uploadId={u.id}
          reason={reason}
          onReasonChange={setReason}
          reasons={reasonRows(u.report)
            .filter((r) => !r.kept)
            .map((r) => r.code)}
        />
      )}
    </div>
  );
}

function QuarantinePanel({
  uploadId,
  reason,
  onReasonChange,
  reasons,
}: {
  uploadId: string;
  reason: QuarantineReason | null;
  onReasonChange: (reason: QuarantineReason | null) => void;
  reasons: string[];
}) {
  const { org } = useOrg();
  const paging = usePaging(PAGE_SIZE);
  const [lastReason, setLastReason] = useState(reason);
  if (lastReason !== reason) {
    setLastReason(reason);
    paging.reset();
  }
  const rows = useQuery({
    queryKey: productKeys.quarantine(org.id, uploadId, reason, paging.offset),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/uploads/{upload_id}/quarantine", {
          params: {
            path: { org_id: org.id, upload_id: uploadId },
            query: { offset: paging.offset, limit: PAGE_SIZE, ...(reason ? { reason } : {}) },
          },
        }),
      ),
    placeholderData: (previous) => previous,
  });

  const items = rows.data?.items;
  const rawColumns = useMemo(() => {
    const names: string[] = [];
    for (const item of items ?? []) {
      for (const key of Object.keys(item.raw)) if (!names.includes(key)) names.push(key);
    }
    return names;
  }, [items]);

  const columns: Column<QuarantineRow>[] = [
    {
      id: "row",
      header: "Row",
      numeric: true,
      rowHeader: true,
      cell: (r) => formatInteger(r.row_number),
    },
    { id: "reason", header: "Reason", cell: (r) => reasonLabel(r.reason_code) },
    ...rawColumns.map((name) => ({
      id: `raw-${name}`,
      header: <code className="sw-code">{name}</code>,
      cell: (r: QuarantineRow) => <span className="sw-raw-cell">{rawCell(r.raw[name])}</span>,
    })),
  ];

  const options = [
    { value: "", label: "All reasons" },
    ...reasons.map((code) => ({ value: code, label: reasonLabel(code) })),
  ];

  return (
    <Panel
      title="Held-back rows"
      description="Row numbers count data rows from 1 (the header is not counted), so you can find them in your file. Customer ids are shown as one-way references."
    >
      <div className="sw-stack">
        <div className="sw-toolbar">
          <SelectField
            label="Reason"
            options={options}
            value={reason ?? ""}
            onChange={(event) =>
              onReasonChange(isReason(event.target.value) ? event.target.value : null)
            }
          />
        </div>
        <DataTable
          caption={reason ? `Rows held back as ${reasonLabel(reason)}` : "Rows held back"}
          columns={columns}
          rows={items}
          rowKey={(r) => `${r.row_number}-${r.reason_code}`}
          loading={rows.isPending}
          error={rows.error}
          onRetry={() => void rows.refetch()}
          density="compact"
          empty="No stored rows for this reason."
        />
        <Pagination
          label="Held-back rows pagination"
          {...paging.pagination(rows.data?.total, rows.isPlaceholderData)}
        />
      </div>
    </Panel>
  );
}
