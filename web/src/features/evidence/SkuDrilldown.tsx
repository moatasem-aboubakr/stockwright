/** One SKU inside a backtest: forecasts against what sold, each model's error, and the replayed orders. */
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { SelectField } from "../../components/Field";
import { Icon } from "../../components/Icon";
import { DescriptionList, Panel } from "../../components/Page";
import { ErrorState, LoadingState } from "../../components/Status";
import { DataTable } from "../../components/Table";
import { formatInteger, formatNumber, formatPercent } from "../../lib/format";
import { ClassBadge, ProductHeader, decodeSkuParam } from "../product/common";
import { formatUnits } from "../product/format";
import { productKeys } from "../product/keys";
import { familyLabel } from "../product/labels";
import type { BacktestSkuDetail, SkuMetric } from "../product/types";
import { FanChart } from "../forecasts/charts/FanChart";
import { SECTION } from "./EvidencePage";
import { useBacktest } from "./Report";

function modelName(label: string, families: Record<string, string>): string {
  if (label === "champion")
    return `${familyLabel(families.champion ?? "champion")} (current champion)`;
  return familyLabel(families[label] ?? label);
}

export function SkuDrilldown() {
  const params = useParams();
  const backtestId = params.backtestId ?? "";
  const sku = decodeSkuParam(params.sku);
  const { org } = useOrg();
  const backtest = useBacktest(backtestId);
  const detail = useQuery({
    queryKey: productKeys.backtestSku(org.id, backtestId, sku),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/backtests/{backtest_id}/skus/{sku}", {
          params: { path: { org_id: org.id, backtest_id: backtestId, sku } },
        }),
      ),
    staleTime: 5 * 60_000,
  });

  const back = (
    <Link to={productPath(org.id, "evidence", backtestId)} className="sw-inline sw-inline--tight">
      <Icon name="chevronLeft" /> Backtest report
    </Link>
  );
  if (detail.isPending) return <LoadingState label={`Loading ${sku}…`} />;
  if (detail.isError) {
    return (
      <div className="sw-stack">
        {back}
        <ErrorState
          error={detail.error}
          title={`${sku} isn't in this backtest`}
          onRetry={() => void detail.refetch()}
        />
      </div>
    );
  }
  const families: Record<string, string> = Object.fromEntries(
    (backtest.data?.summary?.families ?? []).map((f) => [f.model, f.family]),
  );
  return (
    <div className="sw-stack sw-stack--lg">
      {back}
      <ProductHeader
        title={sku}
        section={SECTION}
        eyebrow="Backtest · SKU"
        description={<ClassBadge cls={detail.data.cls} />}
      />
      <ForecastPanel
        detail={detail.data}
        defaultModel={backtest.data?.summary?.headline.best_model}
        families={families}
      />
      <div className="sw-two-col">
        <Panel
          title="Error by model"
          description="Scaled quantile loss over the scored weeks; lower is better."
        >
          <DataTable<SkuMetric>
            caption={`Error by model for ${sku}`}
            captionHidden
            columns={[
              {
                id: "model",
                header: "Model",
                rowHeader: true,
                cell: (m) => modelName(m.model, families),
              },
              {
                id: "sql",
                header: "SQL",
                numeric: true,
                sortValue: (m) => m.sql,
                cell: (m) => formatNumber(m.sql, { digits: 3 }),
              },
              {
                id: "cov80",
                header: "80% covered",
                numeric: true,
                cell: (m) => formatPercent(m.coverage_80),
              },
              {
                id: "cov95",
                header: "95% covered",
                numeric: true,
                cell: (m) => formatPercent(m.coverage_95),
              },
              { id: "n", header: "Forecasts", numeric: true, cell: (m) => formatInteger(m.n) },
            ]}
            rows={detail.data.metrics}
            rowKey={(m) => m.model}
            defaultSort={{ columnId: "sql", direction: "ascending" }}
            density="compact"
          />
        </Panel>
        <DecisionPanel detail={detail.data} />
      </div>
    </div>
  );
}

function ForecastPanel({
  detail,
  defaultModel,
  families,
}: {
  detail: BacktestSkuDetail;
  defaultModel: string | undefined;
  families: Record<string, string>;
}) {
  const labels = Object.keys(detail.forecasts).sort();
  const [model, setModel] = useState<string | null>(null);
  const [horizon, setHorizon] = useState(1);
  const chosen =
    model ?? (defaultModel && labels.includes(defaultModel) ? defaultModel : labels[0]);
  const points = (chosen ? detail.forecasts[chosen] : undefined) ?? [];
  const horizons = [...new Set(points.map((p) => p.h))].sort((a, b) => a - b);
  const atHorizon = points.filter((p) => p.h === horizon);
  const actuals = atHorizon.flatMap((p) => (p.y === null ? [] : [{ week: p.week, value: p.y }]));

  if (!chosen) return <Panel title="Forecasts">No forecasts were stored for this SKU.</Panel>;
  return (
    <Panel
      title="Forecasts against what sold"
      description="Each point is the forecast made the given number of weeks earlier, using only data available then."
    >
      <div className="sw-stack">
        <div className="sw-toolbar">
          <SelectField
            label="Model"
            options={labels.map((label) => ({ value: label, label: modelName(label, families) }))}
            value={chosen}
            onChange={(event) => setModel(event.target.value)}
          />
          <SelectField
            label="Forecast made"
            options={horizons.map((h) => ({
              value: String(h),
              label: h === 1 ? "1 week ahead" : `${h} weeks ahead`,
            }))}
            value={String(horizon)}
            onChange={(event) => setHorizon(Number(event.target.value))}
          />
        </div>
        <FanChart
          title={`${modelName(chosen, families)}, ${horizon === 1 ? "1 week" : `${horizon} weeks`} ahead`}
          summary="Units per week. Bands are the calibrated 80% and 95% intervals."
          actuals={actuals}
          forecast={atHorizon.map((p) => ({ week: p.week, quantiles: p.quantiles }))}
          levels={[0.8, 0.95]}
        />
      </div>
    </Panel>
  );
}

function DecisionPanel({ detail }: { detail: BacktestSkuDetail }) {
  const d = detail.decision;
  if (!d) {
    return (
      <Panel title="Replayed orders">
        <p>This SKU wasn't part of the order replay (it needs a price and complete forecasts).</p>
      </Panel>
    );
  }
  return (
    <Panel
      title="Replayed orders"
      description="The policy at your service target against your rule, on the same weeks."
    >
      <DescriptionList
        items={[
          {
            term: "Fill rate",
            detail: `${formatPercent(d.policy_fill_rate)} with Stockwright, ${formatPercent(d.rule_fill_rate)} with your rule`,
          },
          {
            term: "Units on hand (average)",
            detail: `${formatUnits(d.policy_average_on_hand)} with Stockwright, ${formatUnits(d.rule_average_on_hand)} with your rule`,
          },
          {
            term: "Weeks out of stock",
            detail: `${formatInteger(d.policy_stockout_weeks)} with Stockwright, ${formatInteger(d.rule_stockout_weeks)} with your rule`,
          },
          { term: "Service target", detail: formatPercent(d.policy_service_level, { digits: 0 }) },
          {
            term: "Your rule",
            detail: `Cover ${formatNumber(d.rule_cover_weeks, { digits: 0 })} weeks`,
          },
          {
            term: "Lead time",
            detail: `${formatNumber(d.lead_time_mean_weeks, { digits: 1 })} weeks on average`,
          },
          {
            term: "Unit cost",
            detail:
              d.cost_source === "simulated"
                ? "Simulated (60% of recent price)"
                : "From your products",
          },
        ]}
      />
    </Panel>
  );
}
