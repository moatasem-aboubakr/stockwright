/**
 * Forecasts: the latest run's per-SKU summary and a fan chart per SKU (ARCHITECTURE §5 Forecasts;
 * PRD FR-8).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, Route, Routes, useParams, useSearchParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { isApiError } from "../../api/errors";
import { NotFoundPage } from "../../app/NotFoundPage";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Button, ButtonLink } from "../../components/Button";
import { DateTime } from "../../components/DateTime";
import { TextField } from "../../components/Field";
import { Icon } from "../../components/Icon";
import { Panel } from "../../components/Page";
import { Pagination } from "../../components/Pagination";
import { Stat, StatGrid } from "../../components/Stat";
import { EmptyState, ErrorState, LoadingState } from "../../components/Status";
import { DataTable, type Column } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { formatInteger } from "../../lib/format";
import { formatWeek } from "../../charts";
import { FormError } from "../../components/FormError";
import { ChampionBreachNotice } from "../product/BreachNotice";
import { ProductHeader, RoleHint, useSkuParam } from "../product/common";
import { formatUnits } from "../product/format";
import { JobProgress, useJob } from "../product/jobs";
import { productKeys } from "../product/keys";
import { familyLabel, shortId } from "../product/labels";
import type { ForecastSummaryItem } from "../product/types";
import { FanChart } from "./charts/FanChart";

const SECTION = "Forecasts";
const PAGE_SIZE = 50;

function useLatest(q: string, offset: number) {
  const { org } = useOrg();
  return useQuery({
    queryKey: productKeys.latestForecast(org.id, q, offset),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/forecasts/latest", {
          params: {
            path: { org_id: org.id },
            query: { ...(q ? { q } : {}), offset, limit: PAGE_SIZE },
          },
        }),
      ),
    placeholderData: (previous) => previous,
    retry: false,
  });
}

function ForecastsPage() {
  const { org, can } = useOrg();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const page = Math.max(0, Number.parseInt(params.get("page") ?? "0", 10) || 0);
  const offset = page * PAGE_SIZE;
  const [search, setSearch] = useState(q);
  const latest = useLatest(q, offset);

  useEffect(() => {
    if (search.trim() === q) return undefined;
    const timer = window.setTimeout(() => {
      setParams(search.trim() ? { q: search.trim() } : {}, { replace: true });
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search, q, setParams]);

  const noForecast = isApiError(latest.error, "forecast_run_not_found");
  const run = latest.data?.run;

  const columns: Column<ForecastSummaryItem>[] = [
    {
      id: "sku",
      header: "SKU",
      rowHeader: true,
      cell: (i) =>
        run ? (
          <Link to={productPath(org.id, "forecasts", "runs", run.id, "skus", i.sku)}>{i.sku}</Link>
        ) : (
          i.sku
        ),
    },
    {
      id: "recent",
      header: "Recent units / week",
      numeric: true,
      cell: (i) => formatUnits(i.recent_weekly_mean),
    },
    {
      id: "median",
      header: "Next week, median",
      numeric: true,
      cell: (i) => formatUnits(i.next_week.p50),
    },
    {
      id: "range",
      header: "Next week, 80% range",
      numeric: true,
      cell: (i) =>
        i.next_week.p10 === null || i.next_week.p90 === null
          ? "—"
          : `${formatUnits(i.next_week.p10)} to ${formatUnits(i.next_week.p90)}`,
    },
    {
      id: "total",
      header: "Whole horizon, expected total",
      numeric: true,
      cell: (i) => formatUnits(i.horizon_expected_total),
    },
  ];

  return (
    <div className="sw-stack sw-stack--lg">
      <ProductHeader
        title={SECTION}
        section={SECTION}
        description="Weekly demand forecasts from the champion model, as ranges rather than single numbers."
      />
      <ChampionBreachNotice />
      {can("operate") ? <RunForecastPanel /> : null}
      {latest.isPending ? (
        <LoadingState label="Loading the latest forecast…" />
      ) : noForecast ? (
        <EmptyState
          title="No forecast yet"
          action={
            can("operate") ? undefined : <RoleHint capability="operate" what="run forecasts" />
          }
        >
          Forecasts come from the champion model. Run a backtest, promote its candidate on the
          Models page, then run a forecast.
        </EmptyState>
      ) : latest.isError ? (
        <ErrorState error={latest.error} onRetry={() => void latest.refetch()} />
      ) : run ? (
        <>
          <Panel title="Latest forecast run">
            <StatGrid>
              <Stat
                label="Forecast from"
                value={formatWeek(run.origin)}
                detail="The last week of data used"
              />
              <Stat
                label="Model"
                value={familyLabel(run.family)}
                detail={`Version ${shortId(run.model_version_id)}`}
              />
              <Stat label="SKUs" value={formatInteger(run.skus)} />
              <Stat label="Created" value={<DateTime value={run.created_at} mode="relative" />} />
            </StatGrid>
          </Panel>
          <Panel
            title="By SKU"
            description="The 80% range: in 8 of 10 weeks like this, demand falls inside it."
          >
            <div className="sw-stack">
              <form
                role="search"
                aria-label="Forecasts"
                className="sw-toolbar"
                onSubmit={(event) => event.preventDefault()}
              >
                <TextField
                  className="sw-toolbar__grow"
                  label="Search SKU or description"
                  type="search"
                  value={search}
                  maxLength={100}
                  onChange={(event) => setSearch(event.target.value)}
                />
              </form>
              <DataTable
                caption={q ? `Forecasts matching “${q}”` : "Forecasts by SKU"}
                columns={columns}
                rows={latest.data.items}
                rowKey={(i) => i.sku}
                empty={q ? "No SKU matches." : "This run has no SKUs."}
              />
              <Pagination
                label="Forecasts pagination"
                hasPrevious={page > 0}
                hasNext={offset + PAGE_SIZE < latest.data.total}
                onPrevious={() =>
                  setParams({
                    ...(q ? { q } : {}),
                    ...(page > 1 ? { page: String(page - 1) } : {}),
                  })
                }
                onNext={() => setParams({ ...(q ? { q } : {}), page: String(page + 1) })}
                range={{
                  from: latest.data.total === 0 ? 0 : offset + 1,
                  to: Math.min(offset + PAGE_SIZE, latest.data.total),
                  total: latest.data.total,
                }}
                pending={latest.isPlaceholderData}
              />
            </div>
          </Panel>
        </>
      ) : null}
    </div>
  );
}

function RunForecastPanel() {
  const { org } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useJob(org.id, jobId, (finished) => {
    void queryClient.invalidateQueries({ queryKey: productKeys.forecasts(org.id) });
    if (finished.status === "succeeded") toast.show({ tone: "success", title: "Forecast ready" });
  });
  const run = useMutation({
    mutationFn: () =>
      unwrap(api.POST("/api/v1/orgs/{org_id}/forecasts", { params: { path: { org_id: org.id } } })),
    onSuccess: (created) => setJobId(created.id),
  });
  const error = run.error;
  return (
    <Panel
      title="Run a forecast"
      description="Forecasts every active SKU from the latest week of data with the champion model. The weekly cycle also does this."
    >
      <div className="sw-stack">
        <JobProgress job={job.data} what="The forecast" />
        {isApiError(error, "no_champion") ? (
          <Alert
            tone="info"
            title="No champion model yet"
            live
            actions={
              <ButtonLink size="sm" to={productPath(org.id, "models")}>
                Go to models
              </ButtonLink>
            }
          >
            Promote a candidate from a backtest before forecasting.
          </Alert>
        ) : isApiError(error, "no_demand") ? (
          <Alert
            tone="info"
            title="No order history yet"
            live
            actions={
              <ButtonLink size="sm" to={productPath(org.id, "data")}>
                Upload orders
              </ButtonLink>
            }
          >
            Upload order history before forecasting.
          </Alert>
        ) : (
          <FormError error={error} />
        )}
        <div>
          <Button
            variant="primary"
            onClick={() => run.mutate()}
            loading={
              run.isPending || job.data?.status === "queued" || job.data?.status === "running"
            }
          >
            Run forecast
          </Button>
        </div>
      </div>
    </Panel>
  );
}

function FanPage() {
  const params = useParams();
  const runId = params.runId ?? "";
  const sku = useSkuParam();
  const { org } = useOrg();
  const fan = useQuery({
    queryKey: productKeys.fan(org.id, runId, sku),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/forecasts/{run_id}/skus/{sku}", {
          params: { path: { org_id: org.id, run_id: runId, sku } },
        }),
      ),
  });
  const back = (
    <Link to={productPath(org.id, "forecasts")} className="sw-inline sw-inline--tight">
      <Icon name="chevronLeft" /> All forecasts
    </Link>
  );
  if (fan.isPending) return <LoadingState label={`Loading the forecast for ${sku}…`} />;
  if (fan.isError) {
    return (
      <div className="sw-stack">
        {back}
        <ErrorState
          error={fan.error}
          title={`No forecast for ${sku} in this run`}
          onRetry={() => void fan.refetch()}
        />
      </div>
    );
  }
  const data = fan.data;
  const levels = [0.5, 0.8, 0.95];
  return (
    <div className="sw-stack sw-stack--lg">
      {back}
      <ProductHeader
        title={data.sku}
        section={SECTION}
        eyebrow="Forecast"
        description={`Made from the week of ${formatWeek(data.origin)} by ${familyLabel(data.family)} (version ${shortId(data.model_version_id)}).`}
        actions={<Link to={productPath(org.id, "data", "catalog", data.sku)}>Product details</Link>}
      />
      <Panel>
        <FanChart
          title={`Weekly demand forecast for ${data.sku}`}
          summary="Units per week. Shaded bands: 95%, 80% and 50% ranges, darkest in the middle."
          actuals={[
            ...data.history.map((h) => ({ week: h.week, value: h.quantity, closed: h.closed })),
            ...data.actuals.map((a) => ({ week: a.week, value: a.quantity, closed: a.closed })),
          ]}
          forecast={data.forecast}
          levels={levels}
          origin={data.origin}
        />
      </Panel>
      <Panel title="Reading the bands">
        <p className="sw-prose">
          The median is as likely to be beaten as missed. In 8 weeks out of 10 like these, demand
          should land inside the 80% band, and in 19 out of 20 inside the 95% band. The bands are
          calibrated on this organisation's past forecast errors; the Models page tracks whether
          they keep their promise.
        </p>
      </Panel>
    </div>
  );
}

export default function ForecastsFeature() {
  return (
    <Routes>
      <Route index element={<ForecastsPage />} />
      <Route path="runs/:runId/skus/:sku" element={<FanPage />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
