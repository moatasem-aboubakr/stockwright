/**
 * Monitoring: the champion's live interval coverage against the nominal level, the pre-registered breach
 * rule and its current state, breaches and model events, and the weekly cycle.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { api, unwrap } from "../../api/client";
import { productPath } from "../../app/routes";
import type { JobView } from "../../api/types";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { DateTime } from "../../components/DateTime";
import { SelectField } from "../../components/Field";
import { FormError } from "../../components/FormError";
import { Panel } from "../../components/Page";
import { Stat, StatGrid } from "../../components/Stat";
import { EmptyState, ErrorState, LoadingState } from "../../components/Status";
import { DataTable } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { formatInteger, formatPercent } from "../../lib/format";
import { formatWeek } from "../../charts";
import { ProductHeader, RoleHint } from "../product/common";
import { booleanAt, numberAt, stringAt } from "../product/format";
import { JobProgress, useJob } from "../product/jobs";
import { productKeys } from "../product/keys";
import { MODEL_STAGE, eventLabel, familyLabel, humanise, shortId } from "../product/labels";
import type { ModelStage, MonitoringEvent } from "../product/types";
import { CoverageChart } from "./charts/CoverageChart";
import { ModelsNav, SECTION, invalidateModelQueries } from "./shared";

function stageLabel(stage: string): string {
  return stage in MODEL_STAGE ? MODEL_STAGE[stage as ModelStage].label : humanise(stage);
}

export function MonitoringPage() {
  const { org, can } = useOrg();
  const [versionId, setVersionId] = useState<string | null>(null);
  const monitoring = useQuery({
    queryKey: productKeys.monitoring(org.id, versionId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/monitoring", {
          params: {
            path: { org_id: org.id },
            query: versionId ? { model_version_id: versionId } : {},
          },
        }),
      ),
    placeholderData: (previous) => previous,
  });

  const data = monitoring.data;
  const series = data?.series ?? [];
  const selected =
    series.find((s) => s.model_version_id === versionId) ??
    series.find((s) => s.model_version_id === data?.champion_id) ??
    series[0];

  return (
    <div className="sw-stack sw-stack--lg">
      <ProductHeader
        title="Monitoring"
        section={SECTION}
        description="Each week the cycle scores last week's forecasts against what sold. If the champion's intervals stop covering reality, it is rolled back automatically to the previous champion, when there is one."
      />
      <ModelsNav />
      {can("operate") ? (
        <CyclePanel />
      ) : (
        <Panel title="Weekly cycle">
          <RoleHint capability="operate" what="run the weekly cycle" />
        </Panel>
      )}
      {monitoring.isPending ? (
        <LoadingState label="Loading monitoring…" />
      ) : monitoring.isError ? (
        <ErrorState error={monitoring.error} onRetry={() => void monitoring.refetch()} />
      ) : data ? (
        <>
          <Panel title="Breach rule" description={data.rule.description}>
            <div className="sw-stack">
              {data.current ? (
                <StatGrid>
                  <Stat
                    label="Status"
                    value={
                      data.current.breach ? (
                        <Badge tone="danger">Breach</Badge>
                      ) : (
                        <Badge tone="success">Within limits</Badge>
                      )
                    }
                    detail={`Window ending ${formatWeek(data.current.window_end)}`}
                  />
                  <Stat
                    label={`80% coverage, last ${data.current.weeks} weeks`}
                    value={formatPercent(data.current.coverage)}
                    detail={`${formatInteger(data.current.covered)} of ${formatInteger(data.current.n)} SKU-weeks`}
                  />
                  <Stat
                    label="Plausible coverage at most"
                    value={formatPercent(data.current.upper_bound)}
                    detail={`Breach if below ${formatPercent(data.current.threshold, { digits: 0 })}`}
                    tone={data.current.breach ? "danger" : undefined}
                  />
                </StatGrid>
              ) : (
                <p className="sw-muted">
                  The rule needs {data.rule.window_weeks} scored weeks and{" "}
                  {data.rule.min_observations} SKU-weeks before it can fire
                  {data.champion_id ? "" : ", and a champion to watch"}.
                </p>
              )}
            </div>
          </Panel>
          <Panel
            title="Coverage over time"
            actions={
              series.length > 1 ? (
                <SelectField
                  label="Model version"
                  options={series.map((s) => ({
                    value: s.model_version_id,
                    label: `${familyLabel(s.family)} · ${shortId(s.model_version_id)} (${stageLabel(s.stage)})`,
                  }))}
                  value={selected?.model_version_id ?? ""}
                  onChange={(event) => setVersionId(event.target.value)}
                />
              ) : undefined
            }
          >
            {selected && selected.points.length > 0 ? (
              <CoverageChart
                points={selected.points}
                title={`Interval coverage by week: ${familyLabel(selected.family)} (${stageLabel(selected.stage)})`}
              />
            ) : (
              <EmptyState title="No weeks scored yet">
                Coverage appears after the weekly cycle has scored forecasts against a week of new
                sales.
              </EmptyState>
            )}
          </Panel>
          {data.breaches.length > 0 && (
            <Panel title="Breaches">
              <DataTable
                caption="Coverage breaches"
                captionHidden
                columns={[
                  {
                    id: "week",
                    header: "Window ending",
                    rowHeader: true,
                    cell: (b) => <time dateTime={b.window_end}>{formatWeek(b.window_end)}</time>,
                  },
                  {
                    id: "model",
                    header: "Model version",
                    cell: (b) => shortId(b.model_version_id),
                  },
                  {
                    id: "coverage",
                    header: "80% coverage",
                    numeric: true,
                    cell: (b) => formatPercent(b.coverage),
                  },
                  {
                    id: "bound",
                    header: "Upper bound",
                    numeric: true,
                    cell: (b) => formatPercent(b.upper_bound),
                  },
                  { id: "n", header: "SKU-weeks", numeric: true, cell: (b) => formatInteger(b.n) },
                ]}
                rows={data.breaches}
                rowKey={(b) => `${b.model_version_id}-${b.window_end}`}
                density="compact"
              />
            </Panel>
          )}
          <Panel title="Model events">
            {data.events.length === 0 ? (
              <p className="sw-muted">No promotions, rollbacks or breaches yet.</p>
            ) : (
              <ol className="sw-timeline">
                {data.events.map((event, index) => (
                  <EventItem key={`${event.created_at}-${index}`} event={event} />
                ))}
              </ol>
            )}
          </Panel>
        </>
      ) : null}
    </div>
  );
}

function EventItem({ event }: { event: MonitoringEvent }) {
  // `reason` is the event's own field; `details.reason` is the deprecated copy older APIs sent.
  const reason = event.reason ?? stringAt(event.details, "reason");
  const tone =
    event.action === "monitoring.breach" || event.action === "model.artifact_corrupt"
      ? "danger"
      : event.action === "model.rolled_back"
        ? "warning"
        : "success";
  return (
    <li className="sw-timeline__item">
      <Badge tone={tone}>{eventLabel(event.action)}</Badge>
      <DateTime value={event.created_at} />
      {reason && (
        <span className="sw-muted">
          {reason === "coverage_breach"
            ? "after a coverage breach"
            : humanise(reason).toLowerCase()}
        </span>
      )}
      {event.target_id && <code className="sw-code">{shortId(event.target_id)}</code>}
    </li>
  );
}

/** One-line outcomes of a weekly cycle job (jobs.result for kind weekly_cycle). */
export function cycleOutcome(result: JobView["result"]): string[] {
  if (!result) return [];
  const lines: string[] = [];
  if (result.demo !== undefined) lines.push("Demo data: advanced one week.");
  const scored = numberAt(result, "scored_points");
  if (scored !== null)
    lines.push(`Scored ${formatInteger(scored)} model-weeks of earlier forecasts.`);
  if (booleanAt(result, "monitoring", "checked")) {
    const breach = booleanAt(result, "monitoring", "breach");
    const rolled = booleanAt(result, "monitoring", "rolled_back");
    lines.push(
      breach
        ? rolled
          ? "Coverage breach detected; the champion was rolled back and owners and admins were e-mailed."
          : "Coverage breach detected. There is no previous champion to roll back to, so this model still drives forecasts and order proposals."
        : `Coverage check passed (${formatPercent(numberAt(result, "monitoring", "coverage"))} of SKU-weeks inside the 80% interval).`,
    );
  } else {
    const reason = stringAt(result, "monitoring", "reason");
    if (reason) lines.push(`Coverage not checked: ${humanise(reason).toLowerCase()}.`);
  }
  if (stringAt(result, "forecast", "skipped") === "no_champion")
    lines.push("No forecast: there is no champion.");
  else if (stringAt(result, "forecast", "error"))
    lines.push(`Forecast failed: ${stringAt(result, "forecast", "error") ?? ""}.`);
  else if (stringAt(result, "forecast", "forecast_run_id")) lines.push("New forecast created.");
  const proposalError = stringAt(result, "proposal", "error");
  if (proposalError) lines.push(`No order proposal: ${humanise(proposalError).toLowerCase()}.`);
  return lines;
}

function CyclePanel() {
  const { org } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useJob(org.id, jobId, (finished) => {
    void invalidateModelQueries(queryClient, org.id);
    for (const key of [productKeys.forecasts(org.id), productKeys.proposals(org.id)]) {
      void queryClient.invalidateQueries({ queryKey: key });
    }
    if (finished.status === "succeeded")
      toast.show({ tone: "success", title: "Weekly cycle finished" });
  });
  const run = useMutation({
    mutationFn: () =>
      unwrap(api.POST("/api/v1/orgs/{org_id}/cycles", { params: { path: { org_id: org.id } } })),
    onSuccess: (created) => setJobId(created.id),
  });
  const result = job.data?.status === "succeeded" ? job.data.result : null;
  const outcome = cycleOutcome(result);
  const proposalId = result ? stringAt(result, "proposal_id") : null;
  const active = job.data?.status === "queued" || job.data?.status === "running";
  return (
    <Panel
      title="Weekly cycle"
      description="Takes in the latest sales, scores last week's forecasts, checks the breach rule (rolling back if needed), forecasts again and drafts an order proposal."
    >
      <div className="sw-stack">
        <JobProgress job={job.data} what="The weekly cycle" />
        {outcome.length > 0 && (
          <Alert tone="success" title="What the cycle did">
            <ul className="sw-list">
              {outcome.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
            {proposalId && (
              <p>
                <Link to={productPath(org.id, "orders", proposalId)}>
                  Open the drafted proposal
                </Link>
              </p>
            )}
          </Alert>
        )}
        <FormError error={run.error} />
        <div>
          <Button variant="primary" onClick={() => run.mutate()} loading={run.isPending || active}>
            Run weekly cycle
          </Button>
        </div>
        {job.data?.finished_at && (
          <p className="sw-muted sw-text-sm">
            Last run finished <DateTime value={job.data.finished_at} mode="relative" />.
          </p>
        )}
      </div>
    </Panel>
  );
}
