import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, unwrap } from "../../api/client";
import { queryKeys } from "../../api/queryKeys";
import type { AuditEntry } from "../../api/types";
import { useOrg } from "../../auth/OrgContext";
import { DateTime } from "../../components/DateTime";
import { Pagination } from "../../components/Pagination";
import { DataTable, type Column } from "../../components/Table";
import { auditActionLabel, auditDetailsText } from "./audit";
import { RequireCapability, SettingsHeader } from "./common";

export const AUDIT_PAGE_SIZE = 50;

export default function AuditLogPage() {
  return (
    <div className="sw-stack sw-stack--lg">
      <SettingsHeader
        title="Audit log"
        description="Security-relevant actions in this organisation, newest first. Entries can't be edited or deleted."
      />
      <RequireCapability capability="viewAuditLog" what="see the audit log">
        <AuditTable />
      </RequireCapability>
    </div>
  );
}

function AuditTable() {
  const { org, can } = useOrg();
  // Cursor stack: cursors[i] is the `before` id that fetches page i (null = newest).
  const [cursors, setCursors] = useState<(number | null)[]>([null]);
  const page = cursors.length - 1;
  const before = cursors[page] ?? null;

  const entries = useQuery({
    queryKey: queryKeys.audit(org.id, before),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/audit", {
          params: {
            path: { org_id: org.id },
            query: { limit: AUDIT_PAGE_SIZE, ...(before !== null ? { before } : {}) },
          },
        }),
      ),
    placeholderData: keepPreviousData,
  });
  const members = useQuery({
    queryKey: queryKeys.members(org.id),
    queryFn: () =>
      unwrap(api.GET("/api/v1/orgs/{org_id}/members", { params: { path: { org_id: org.id } } })),
    enabled: can("viewAuditLog"),
  });
  const names = new Map(members.data?.map((m) => [m.user_id, m.display_name]));

  function actor(entry: AuditEntry): string {
    if (entry.actor_api_key_id) return "API key";
    if (entry.actor_user_id) return names.get(entry.actor_user_id) ?? "Former member";
    return "Stockwright";
  }

  const columns: Column<AuditEntry>[] = [
    { id: "time", header: "Time", cell: (e) => <DateTime value={e.created_at} /> },
    {
      id: "action",
      header: "Action",
      rowHeader: true,
      cell: (e) => (
        <span className="sw-cell-stack">
          <span>{auditActionLabel(e.action)}</span>
          <code className="sw-code sw-muted">{e.action}</code>
        </span>
      ),
    },
    { id: "actor", header: "By", cell: actor },
    {
      id: "target",
      header: "Target",
      cell: (e) =>
        e.target_type ? (
          <span className="sw-cell-stack">
            <span>{e.target_type.replace(/_/g, " ")}</span>
            {e.target_id && (
              <code className="sw-code sw-muted sw-truncate" title={e.target_id}>
                {e.target_id}
              </code>
            )}
          </span>
        ) : (
          <span className="sw-muted">—</span>
        ),
    },
    { id: "ip", header: "IP address", cell: (e) => <span className="sw-mono">{e.ip ?? "—"}</span> },
    {
      id: "details",
      header: "Details",
      cell: (e) => <span className="sw-text-sm">{auditDetailsText(e.details) || "—"}</span>,
    },
  ];

  const data = entries.data;
  const from = page * AUDIT_PAGE_SIZE + 1;
  return (
    <div className="sw-stack">
      <DataTable
        caption="Audit log entries"
        captionHidden
        columns={columns}
        rows={data?.entries}
        rowKey={(e) => String(e.id)}
        loading={entries.isPending}
        error={entries.error}
        onRetry={() => void entries.refetch()}
        empty="No entries yet."
        density="compact"
      />
      {data && (cursors.length > 1 || data.next_before !== null) && (
        <Pagination
          label="Audit log pagination"
          hasPrevious={page > 0}
          hasNext={data.next_before !== null}
          pending={entries.isFetching}
          previousLabel="Newer"
          nextLabel="Older"
          range={{ from, to: from + data.entries.length - 1 }}
          onPrevious={() => setCursors((c) => c.slice(0, -1))}
          onNext={() => {
            const next = data.next_before;
            if (next !== null) setCursors((c) => [...c, next]);
          }}
        />
      )}
    </div>
  );
}
