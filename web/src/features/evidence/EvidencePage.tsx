/** Evidence: run a backtest (with job progress), the latest report, and earlier backtests. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { api, unwrap } from "../../api/client";
import { isApiError } from "../../api/errors";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { DateTime } from "../../components/DateTime";
import { Checkbox, Fieldset } from "../../components/Field";
import { FormError } from "../../components/FormError";
import { Panel } from "../../components/Page";
import { DataTable, type Column } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { formatInteger, formatNumber, formatPercent, formatSkill } from "../../lib/format";
import { PlanLimitNotice } from "../settings/PlanLimitNotice";
import { ProductHeader, RoleHint } from "../product/common";
import { JobProgress, POLL_MS, useJob } from "../product/jobs";
import { productKeys } from "../product/keys";
import { BACKTEST_STATUS, IN_APP_FAMILIES, familyLabel } from "../product/labels";
import type { BacktestView } from "../product/types";
import { BacktestReport } from "./Report";

export const SECTION = "Evidence";

function isActive(b: BacktestView): boolean {
  return b.status === "queued" || b.status === "running";
}

export function EvidencePage() {
  const { org, can } = useOrg();
  const list = useQuery({
    queryKey: productKeys.backtestList(org.id, 0),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/backtests", {
          params: { path: { org_id: org.id }, query: { limit: 20 } },
        }),
      ),
    refetchInterval: (q) => (q.state.data?.items.some(isActive) ? POLL_MS : false),
  });
  const items = list.data?.items ?? [];
  const running = items.find(isActive);
  const latest = items.find((b) => b.status === "succeeded");

  return (
    <div className="sw-stack sw-stack--lg">
      <ProductHeader
        title={SECTION}
        section={SECTION}
        description="Proof before purchase: replay your own history to see how forecasts and orders would have done against how you order today."
      />
      {can("operate") ? (
        <RunPanel running={running} />
      ) : (
        <Panel title="Run a backtest">
          <RoleHint capability="operate" what="run backtests" />
        </Panel>
      )}
      {list.isError ? null : latest ? (
        <section className="sw-stack sw-stack--lg" aria-labelledby="latest-report">
          <div className="sw-inline">
            <h2 id="latest-report" className="sw-panel__title">
              Latest report
            </h2>
            <span className="sw-muted sw-text-sm">
              <DateTime value={latest.finished_at ?? latest.created_at} />
            </span>
          </div>
          <BacktestReport backtestId={latest.id} />
        </section>
      ) : (
        list.data && (
          <Alert tone="info" title="No report yet">
            Run a backtest once your order history is uploaded. It usually takes a few minutes.
          </Alert>
        )
      )}
      <HistoryPanel
        items={list.data?.items}
        loading={list.isPending}
        error={list.error}
        onRetry={() => void list.refetch()}
      />
    </div>
  );
}

function RunPanel({ running }: { running: BacktestView | undefined }) {
  const { org } = useOrg();
  const toast = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [families, setFamilies] = useState<string[]>([...IN_APP_FAMILIES]);
  const [started, setStarted] = useState<BacktestView | null>(null);
  const [choiceError, setChoiceError] = useState<string | null>(null);
  const tracked = started ?? running ?? null;

  const job = useJob(org.id, tracked?.job_id, (finished) => {
    void queryClient.invalidateQueries({ queryKey: productKeys.backtests(org.id) });
    void queryClient.invalidateQueries({ queryKey: productKeys.models(org.id) });
    if (finished.status === "succeeded" && started) {
      toast.show({
        tone: "success",
        title: "Backtest finished",
        description: "The report is ready.",
      });
      setStarted(null);
      void navigate(productPath(org.id, "evidence", started.id));
    }
  });

  const run = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/orgs/{org_id}/backtests", {
          params: { path: { org_id: org.id } },
          body: families.length === IN_APP_FAMILIES.length ? {} : { families },
        }),
      ),
    onSuccess: async (backtest) => {
      setStarted(backtest);
      await queryClient.invalidateQueries({ queryKey: productKeys.backtests(org.id) });
    },
  });

  function start() {
    if (families.length === 0) {
      setChoiceError("Choose at least one model.");
      return;
    }
    setChoiceError(null);
    run.mutate();
  }

  const error = run.error;
  const history = isApiError(error, "insufficient_history") ? error.details : null;

  return (
    <Panel
      title="Run a backtest"
      description="Forecasts each of the last weeks from data before it, scores every model, picks the best, and replays orders under the policy and under your rule. Seasonal and plain naive always run as benchmarks."
    >
      <div className="sw-stack">
        {tracked ? (
          <div className="sw-stack">
            <p>
              Backtest started <DateTime value={tracked.created_at} mode="relative" />.
            </p>
            <JobProgress
              job={job.data}
              what="The backtest"
              runningText="This page updates by itself; you can leave it and come back."
            />
          </div>
        ) : (
          <>
            <details>
              <summary>
                Choose models ({families.length} of {IN_APP_FAMILIES.length})
              </summary>
              <Fieldset legend="Models to compare" error={choiceError}>
                {IN_APP_FAMILIES.map((family) => (
                  <Checkbox
                    key={family}
                    label={familyLabel(family)}
                    checked={families.includes(family)}
                    onChange={(event) =>
                      setFamilies((current) =>
                        event.target.checked
                          ? [...current, family]
                          : current.filter((f) => f !== family),
                      )
                    }
                  />
                ))}
              </Fieldset>
            </details>
            {history ? (
              <Alert tone="warning" title="Not enough history yet" live>
                A backtest needs at least {formatInteger(Number(history.required_weeks))} weeks of
                order history; you have {formatInteger(Number(history.available_weeks))}.{" "}
                <Link to={productPath(org.id, "data")}>Upload more orders</Link>.
              </Alert>
            ) : isApiError(error, "backtest_in_progress") ? (
              <Alert tone="info" live>
                A backtest is already running. It appears below.
              </Alert>
            ) : isApiError(error, "plan_limit_exceeded") ? (
              <PlanLimitNotice error={error} />
            ) : (
              <FormError error={error} />
            )}
            <div>
              <Button variant="primary" onClick={start} loading={run.isPending}>
                Run backtest
              </Button>
            </div>
          </>
        )}
        {job.data?.status === "failed" && (
          <div>
            <Button onClick={() => setStarted(null)}>Try again</Button>
          </div>
        )}
      </div>
    </Panel>
  );
}

function HistoryPanel({
  items,
  loading,
  error,
  onRetry,
}: {
  items: BacktestView[] | undefined;
  loading: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  const { org } = useOrg();
  const columns: Column<BacktestView>[] = [
    {
      id: "started",
      header: "Started",
      rowHeader: true,
      cell: (b) =>
        b.status === "succeeded" ? (
          <Link to={productPath(org.id, "evidence", b.id)}>
            <DateTime value={b.created_at} />
          </Link>
        ) : (
          <DateTime value={b.created_at} />
        ),
    },
    {
      id: "status",
      header: "Status",
      cell: (b) => (
        <Badge tone={BACKTEST_STATUS[b.status].tone}>{BACKTEST_STATUS[b.status].label}</Badge>
      ),
    },
    {
      id: "best",
      header: "Best model",
      cell: (b) => (b.headline ? familyLabel(b.headline.best_model) : "—"),
    },
    {
      id: "sql",
      header: "Error (SQL)",
      numeric: true,
      cell: (b) => formatNumber(b.headline?.sql.estimate, { digits: 3 }),
    },
    {
      id: "skill",
      header: "Error vs benchmark",
      numeric: true,
      cell: (b) =>
        b.headline?.relative_skill === undefined ? "—" : formatSkill(b.headline.relative_skill),
    },
    {
      id: "cov80",
      header: "80% covered",
      numeric: true,
      cell: (b) => formatPercent(b.headline?.coverage_80.estimate),
    },
    {
      id: "note",
      header: "Note",
      cell: (b) => (b.error ? <span className="sw-text-sm">{b.error}</span> : null),
    },
  ];
  return (
    <Panel title="All backtests">
      <DataTable
        caption="Backtests, newest first"
        captionHidden
        columns={columns}
        rows={items}
        rowKey={(b) => b.id}
        loading={loading}
        error={error}
        onRetry={onRetry}
        empty="No backtests yet."
      />
    </Panel>
  );
}
