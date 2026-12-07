/**
 * Background job progress (GET /orgs/{org_id}/jobs/{job_id}): poll while the job is queued or running,
 * then stop. The status is announced politely so screen-reader users hear when a long job finishes.
 */
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import { api, unwrap } from "../../api/client";
import { queryKeys } from "../../api/queryKeys";
import type { JobStatus, JobView } from "../../api/types";
import { Alert } from "../../components/Alert";
import { Badge, type BadgeTone } from "../../components/Badge";
import { DateTime } from "../../components/DateTime";
import { Spinner } from "../../components/Status";

export const POLL_MS = 2000;

export const JOB_STATUS: Record<JobStatus, { label: string; tone: BadgeTone }> = {
  queued: { label: "Queued", tone: "neutral" },
  running: { label: "Running", tone: "info" },
  succeeded: { label: "Done", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

export function isJobActive(status: JobStatus | undefined): boolean {
  return status === "queued" || status === "running";
}

/** The job, refetched every POLL_MS while active. `onSettled` runs once when it leaves the active states. */
export function useJob(
  orgId: string,
  jobId: string | null | undefined,
  onSettled?: (job: JobView) => void,
) {
  const query = useQuery({
    queryKey: queryKeys.job(orgId, jobId ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/jobs/{job_id}", {
          params: { path: { org_id: orgId, job_id: jobId ?? "" } },
        }),
      ),
    enabled: Boolean(jobId),
    refetchInterval: (q) => (isJobActive(q.state.data?.status) ? POLL_MS : false),
  });
  const settledRef = useRef<string | null>(null);
  const callbackRef = useRef(onSettled);
  useEffect(() => {
    callbackRef.current = onSettled;
  });
  const job = query.data;
  useEffect(() => {
    if (!job || isJobActive(job.status) || settledRef.current === job.id) return;
    settledRef.current = job.id;
    callbackRef.current?.(job);
  }, [job]);
  return query;
}

/**
 * Inline progress for one job: a status badge with a spinner while active, the error when it failed,
 * and a polite live announcement of every status change.
 */
export function JobProgress({
  job,
  what,
  runningText,
}: {
  job: JobView | undefined;
  /** "The backtest", "The forecast"... used in announcements. */
  what: string;
  /** Extra guidance while the job runs, e.g. how long it usually takes. */
  runningText?: string;
}) {
  if (!job) return null;
  const status = JOB_STATUS[job.status];
  const active = isJobActive(job.status);
  return (
    <div className="sw-job" data-status={job.status}>
      <div className="sw-inline">
        {active && <Spinner />}
        <Badge tone={status.tone}>{status.label}</Badge>
        <span className="sw-muted sw-text-sm">
          Started <DateTime value={job.started_at ?? job.created_at} mode="relative" />
          {job.attempts > 0 && job.max_attempts > 1 && active
            ? ` · retry ${job.attempts} of ${job.max_attempts - 1}`
            : ""}
        </span>
      </div>
      {active && runningText && <p className="sw-muted sw-text-sm">{runningText}</p>}
      <p className="sw-visually-hidden" role="status">
        {`${what} is ${status.label.toLowerCase()}.`}
      </p>
      {job.status === "failed" && (
        <Alert tone="danger" title={`${what} failed`}>
          {job.error ??
            "The job stopped without a message. Try again; if it fails again, contact support."}
        </Alert>
      )}
    </div>
  );
}
