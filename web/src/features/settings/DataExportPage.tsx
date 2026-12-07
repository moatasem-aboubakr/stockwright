import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, unwrap } from "../../api/client";
import { apiErrorFrom, userMessage } from "../../api/errors";
import { queryKeys } from "../../api/queryKeys";
import type { JobView } from "../../api/types";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge, type BadgeTone } from "../../components/Badge";
import { Button } from "../../components/Button";
import { DateTime } from "../../components/DateTime";
import { Icon } from "../../components/Icon";
import { DescriptionList, Panel } from "../../components/Page";
import { readPreference, writePreference } from "../../lib/storage";
import { RequireCapability, SettingsHeader } from "./common";

const POLL_MS = 2000;

const STATUS: Record<JobView["status"], { label: string; tone: BadgeTone }> = {
  queued: { label: "Queued", tone: "neutral" },
  running: { label: "Preparing", tone: "info" },
  succeeded: { label: "Ready", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

export function isJobActive(job: JobView | undefined): boolean {
  return job?.status === "queued" || job?.status === "running";
}

/** "attachment; filename=stockwright-export-acme-20261207.zip" -> the file name. */
export function filenameFromDisposition(header: string | null, fallback: string): string {
  const match = header ? /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(header) : null;
  if (!match?.[1]) return fallback;
  try {
    return decodeURIComponent(match[1]).replace(/[/\\]/g, "_");
  } catch {
    return fallback;
  }
}

export default function DataExportPage() {
  return (
    <div className="sw-stack sw-stack--lg">
      <SettingsHeader
        title="Data export"
        description="Download everything this organisation stores in Stockwright as a ZIP of CSV and JSON files."
      />
      <RequireCapability capability="exportData" what="export the organisation's data">
        <ExportPanel />
      </RequireCapability>
    </div>
  );
}

function ExportPanel() {
  const { org } = useOrg();
  const storageKey = `export-job:${org.id}`;
  const [jobId, setJobId] = useState<string | null>(() => readPreference(storageKey));

  const job = useQuery({
    queryKey: queryKeys.job(org.id, jobId ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/jobs/{job_id}", {
          params: { path: { org_id: org.id, job_id: jobId ?? "" } },
        }),
      ),
    enabled: jobId !== null,
    refetchInterval: (query) => (isJobActive(query.state.data) ? POLL_MS : false),
  });

  const request = useMutation({
    mutationFn: () =>
      unwrap(api.POST("/api/v1/orgs/{org_id}/export", { params: { path: { org_id: org.id } } })),
    onSuccess: (created) => {
      writePreference(storageKey, created.id);
      setJobId(created.id);
    },
  });

  const download = useMutation({
    mutationFn: async (id: string) => {
      const { data, error, response } = await api.GET("/api/v1/orgs/{org_id}/exports/{job_id}", {
        params: { path: { org_id: org.id, job_id: id } },
        parseAs: "blob",
      });
      if (!response.ok || !(data instanceof Blob)) throw apiErrorFrom(response, error);
      const name = filenameFromDisposition(
        response.headers.get("content-disposition"),
        `stockwright-export-${org.slug}.zip`,
      );
      const url = URL.createObjectURL(data);
      const link = document.createElement("a");
      link.href = url;
      link.download = name;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
    },
  });

  const current = job.data;
  const active = isJobActive(current);
  const forgotten = job.isError && jobId !== null;

  return (
    <Panel
      title="Export"
      description="Exports are prepared in the background and kept for a limited time. Downloads are recorded in the audit log."
    >
      <div className="sw-stack">
        {current && !forgotten && (
          <DescriptionList
            items={[
              {
                term: "Latest export",
                detail: (
                  <Badge tone={STATUS[current.status].tone}>{STATUS[current.status].label}</Badge>
                ),
              },
              { term: "Requested", detail: <DateTime value={current.created_at} /> },
              ...(current.finished_at
                ? [{ term: "Finished", detail: <DateTime value={current.finished_at} /> }]
                : []),
            ]}
          />
        )}
        <p className="sw-visually-hidden" role="status">
          {current ? `Export ${STATUS[current.status].label.toLowerCase()}` : ""}
        </p>
        {current?.status === "failed" && (
          <Alert tone="danger" title="The export failed">
            {current.error ?? "Request a new export; if it fails again, contact support."}
          </Alert>
        )}
        {forgotten && (
          <Alert tone="info">The previous export is no longer available. Request a new one.</Alert>
        )}
        {download.isError && (
          <Alert tone="danger" live>
            {userMessage(download.error)}
          </Alert>
        )}
        {request.isError && (
          <Alert tone="danger" live>
            {userMessage(request.error)}
          </Alert>
        )}
        <div className="sw-inline">
          {current?.status === "succeeded" && !forgotten && (
            <Button
              variant="primary"
              icon={<Icon name="download" />}
              loading={download.isPending}
              onClick={() => download.mutate(current.id)}
            >
              Download ZIP
            </Button>
          )}
          <Button
            variant={current?.status === "succeeded" && !forgotten ? "secondary" : "primary"}
            loading={request.isPending || active}
            onClick={() => request.mutate()}
          >
            {active
              ? "Preparing export…"
              : current && !forgotten
                ? "Request a new export"
                : "Request export"}
          </Button>
        </div>
      </div>
    </Panel>
  );
}
