/**
 * The backtest report ("proof before purchase", PRD FR-6): the headline comparison with the merchant's
 * N-weeks rule at matched service, caveats generated from the summary, forecast accuracy with
 * confidence intervals, the service-level frontier, the model and demand-class tables, and a per-SKU
 * drill-down.
 */
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { api, unwrap } from "../../api/client";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge } from "../../components/Badge";
import { TextField } from "../../components/Field";
import { Icon } from "../../components/Icon";
import { DescriptionList, Panel } from "../../components/Page";
import { Stat, StatGrid } from "../../components/Stat";
import { ErrorState, LoadingState } from "../../components/Status";
import { DataTable, type Column } from "../../components/Table";
import {
  formatDate,
  formatInteger,
  formatNumber,
  formatPercent,
  formatSkill,
} from "../../lib/format";
import { formatWeek } from "../../charts";
import { ClassBadge } from "../product/common";
import {
  COVERAGE_TEXT,
  ciRange,
  coverageReading,
  explainDifference,
  fmt,
  formatPoints,
  formatUnits,
  originCount,
  withCi,
} from "../product/format";
import { productKeys } from "../product/keys";
import { BACKTEST_STATUS, familyLabel } from "../product/labels";
import type {
  BacktestSummary,
  BacktestView,
  ClassRow,
  DecisionSummary,
  FamilyRow,
} from "../product/types";
import { FrontierChart } from "./charts/FrontierChart";
import {
  buildCaveats,
  fillStatement,
  inventoryStatement,
  originWindows,
  ruleName,
  selectionStatement,
} from "./statements";

const ROLE_LABEL: Record<FamilyRow["role"], string> = {
  candidate: "Candidate",
  benchmark: "Benchmark",
  champion: "Current champion",
};

export function useBacktest(backtestId: string) {
  const { org } = useOrg();
  return useQuery({
    queryKey: productKeys.backtest(org.id, backtestId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/backtests/{backtest_id}", {
          params: { path: { org_id: org.id, backtest_id: backtestId } },
        }),
      ),
    enabled: backtestId !== "",
    staleTime: 5 * 60_000,
  });
}

/** Loads a backtest and renders its report, or its state when it hasn't finished. */
export function BacktestReport({ backtestId }: { backtestId: string }) {
  const backtest = useBacktest(backtestId);
  if (backtest.isPending) return <LoadingState label="Loading the report…" />;
  if (backtest.isError)
    return <ErrorState error={backtest.error} onRetry={() => void backtest.refetch()} />;
  return <ReportBody backtest={backtest.data} />;
}

export function ReportBody({ backtest }: { backtest: BacktestView }) {
  if (backtest.status !== "succeeded" || !backtest.summary) {
    const status = BACKTEST_STATUS[backtest.status];
    return (
      <Alert
        tone={backtest.status === "failed" ? "danger" : "info"}
        title={`This backtest is ${status.label.toLowerCase()}`}
      >
        {backtest.error ?? "The report appears here when it finishes."}
      </Alert>
    );
  }
  const summary = backtest.summary;
  return (
    <div className="sw-stack sw-stack--lg">
      <HeadlinePanel summary={summary} />
      <CaveatsPanel summary={summary} />
      <AccuracyPanel summary={summary} />
      {summary.decision && (
        <Panel
          title="Service-level frontier"
          description="Every setting of each approach, from lean to generous. A curve higher and further left reaches the same fill rate with less stock."
        >
          <FrontierChart decision={summary.decision} />
        </Panel>
      )}
      <FamiliesPanel summary={summary} />
      <ClassesPanel summary={summary} />
      <SkuLookup backtestId={backtest.id} />
      <ProtocolPanel summary={summary} backtest={backtest} />
    </div>
  );
}

function HeadlinePanel({ summary }: { summary: BacktestSummary }) {
  const decision = summary.decision;
  if (!decision) {
    return (
      <Panel title="Stockwright against your rule">
        <Alert tone="warning" title="The stock comparison was skipped">
          Too few SKUs had prices and complete forecasts to replay ordering, so only forecast
          accuracy is reported. Upload products with prices and run the backtest again.
        </Alert>
      </Panel>
    );
  }
  const fill = fillStatement(decision);
  const inventory = inventoryStatement(decision);
  const matched = decision.fill_rate_at_matched_inventory;
  const stock = decision.inventory_at_matched_fill;
  return (
    <Panel
      title={`Stockwright against ${ruleName(decision)}`}
      description={`Replayed on your own history: ${ruleName(decision)} orders up to ${decision.merchant_cover_weeks} weeks of average sales over the last ${decision.merchant_lookback_weeks} weeks; Stockwright orders up to a calibrated forecast quantile.`}
    >
      <div className="sw-headline">
        <section className="sw-headline__card" aria-labelledby="headline-fill">
          <h3 id="headline-fill" className="sw-headline__label">
            Fill rate at the same stock
          </h3>
          <dl className="sw-headline__values">
            <div className="sw-headline__value">
              <dt>Stockwright</dt>
              <dd>{formatPercent(matched.policy)}</dd>
            </div>
            <div className="sw-headline__value sw-headline__value--muted">
              <dt>Your rule</dt>
              <dd>{formatPercent(matched.rule)}</dd>
            </div>
            <div className="sw-headline__value">
              <dt>Difference</dt>
              <dd>{formatPoints(matched.difference.estimate)}</dd>
            </div>
          </dl>
          {fill ? (
            <>
              <p className="sw-headline__text">{fill.text}</p>
              <p className="sw-headline__text sw-muted">{fill.confidence}</p>
            </>
          ) : (
            <p className="sw-headline__text">
              Your rule holds stock outside the range the policy reached, so fill rates can't be
              compared at the same stock.
            </p>
          )}
        </section>
        <section className="sw-headline__card" aria-labelledby="headline-stock">
          <h3 id="headline-stock" className="sw-headline__label">
            Stock needed for the same fill rate
          </h3>
          <dl className="sw-headline__values">
            <div className="sw-headline__value">
              <dt>Stockwright</dt>
              <dd>{formatUnits(stock.policy)}</dd>
            </div>
            <div className="sw-headline__value sw-headline__value--muted">
              <dt>Your rule</dt>
              <dd>{formatUnits(stock.rule)}</dd>
            </div>
            <div className="sw-headline__value">
              <dt>Change</dt>
              <dd>
                {stock.relative_change === null
                  ? "—"
                  : `${stock.relative_change > 0 ? "+" : stock.relative_change < 0 ? "−" : ""}${formatPercent(Math.abs(stock.relative_change), { digits: 0 })}`}
              </dd>
            </div>
          </dl>
          {inventory ? (
            <>
              <p className="sw-headline__text">{inventory.text}</p>
              <p className="sw-headline__text sw-muted">{inventory.confidence}</p>
            </>
          ) : (
            <p className="sw-headline__text">
              The policy never reached your rule's fill rate within the settings tried.
            </p>
          )}
        </section>
      </div>
      <p className="sw-muted sw-text-sm">
        Units are average units on hand per SKU per week. Simulated: unmet demand is lost, orders
        are reviewed weekly, lead times are drawn from each SKU's profile. This is evidence from the
        past, not a promise of future savings.
      </p>
    </Panel>
  );
}

function CaveatsPanel({ summary }: { summary: BacktestSummary }) {
  const caveats = buildCaveats(summary);
  return (
    <Panel
      title="Before you rely on this"
      description="Generated from this backtest's data and results."
    >
      <ul className="sw-caveats">
        {caveats.map((caveat) => (
          <li key={caveat.id} className={`sw-caveats__item sw-caveats__item--${caveat.tone}`}>
            <Icon
              name={caveat.tone === "warning" ? "warning" : "info"}
              label={caveat.tone === "warning" ? "Caution" : "Note"}
            />
            <span>{caveat.text}</span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function AccuracyPanel({ summary }: { summary: BacktestSummary }) {
  const h = summary.headline;
  const cov80 = coverageReading(h.coverage_80, 0.8);
  const cov95 = coverageReading(h.coverage_95, 0.95);
  const selected = selectionStatement(summary.data);
  return (
    <Panel
      title="Forecast accuracy"
      description={
        selected
          ? `${familyLabel(h.best_model)} had the lowest error on the selection origins and is saved as a candidate model. The figures below are from the held-out origins only. Errors are scaled quantile loss (lower is better), averaged over SKUs.`
          : `${familyLabel(h.best_model)} had the lowest error and is saved as a candidate model. Errors are scaled quantile loss (lower is better), averaged over SKUs.`
      }
    >
      <div className="sw-stack">
        {selected && (
          <p>
            <strong>{selected}.</strong>
          </p>
        )}
        <StatGrid>
          <Stat
            label="Best model"
            value={familyLabel(h.best_model)}
            detail={`Calibration: ${h.calibration}`}
          />
          <Stat
            label="Forecast error (SQL)"
            value={formatNumber(h.sql.estimate, { digits: 3 })}
            detail={`95% CI ${ciRange(h.sql, fmt.number(3))}`}
          />
          <Stat
            label={`Error vs ${familyLabel(h.benchmark).toLowerCase()}`}
            value={formatSkill(h.relative_skill)}
            detail={`Benchmark error minus model error: ${withCi(h.skill_vs_benchmark, fmt.number(3))}`}
            tone={h.relative_skill !== null && h.relative_skill < 0 ? "warning" : undefined}
          />
          <Stat
            label="80% intervals covered"
            value={formatPercent(h.coverage_80.estimate)}
            detail={`${ciRange(h.coverage_80, fmt.percent(1))}; ${COVERAGE_TEXT[cov80]}`}
            tone={cov80 === "calibrated" ? undefined : cov80 === "unknown" ? undefined : "warning"}
          />
          <Stat
            label="95% intervals covered"
            value={formatPercent(h.coverage_95.estimate)}
            detail={`${ciRange(h.coverage_95, fmt.percent(1))}; ${COVERAGE_TEXT[cov95]}`}
            tone={cov95 === "calibrated" ? undefined : cov95 === "unknown" ? undefined : "warning"}
          />
        </StatGrid>
        <p className="sw-prose">
          {explainDifference(h.skill_vs_benchmark, (v) => formatNumber(v, { digits: 3 }), {
            subject: `the reduction in error against the ${familyLabel(h.benchmark).toLowerCase()} benchmark`,
          })}{" "}
          Coverage is pooled over every scored SKU-week; its range is a SKU bootstrap, because weeks
          of one product are not independent, and the per-class table below shows where it differs.
          Before calibration the 80% intervals covered {formatPercent(h.coverage_80_uncalibrated)}{" "}
          and the 95% intervals {formatPercent(h.coverage_95_uncalibrated)}.
        </p>
      </div>
    </Panel>
  );
}

function coverageCell(value: number | null, nominal: number) {
  if (value === null) return "—";
  const diff = value - nominal;
  return (
    <span className="sw-cell-stack">
      <span>{formatPercent(value)}</span>
      <span className="sw-muted sw-text-sm">
        {formatPoints(diff)} vs {formatPercent(nominal, { digits: 0 })}
      </span>
    </span>
  );
}

function FamiliesPanel({ summary }: { summary: BacktestSummary }) {
  const best = summary.headline.best_model;
  const h = summary.headline;
  const columns: Column<FamilyRow>[] = [
    {
      id: "model",
      header: "Model",
      rowHeader: true,
      sortValue: (r) => familyLabel(r.family),
      cell: (r) => (
        <span className="sw-cell-stack">
          <span>
            {r.model === "champion"
              ? `${familyLabel(r.family)} (current champion)`
              : familyLabel(r.family)}
          </span>
          <span className="sw-inline sw-inline--tight">
            <Badge
              tone={r.role === "benchmark" ? "neutral" : r.role === "champion" ? "success" : "info"}
            >
              {ROLE_LABEL[r.role]}
            </Badge>
            {r.model === best && <Badge tone="accent">Best</Badge>}
          </span>
        </span>
      ),
    },
    {
      id: "sql",
      header: "SQL",
      numeric: true,
      sortValue: (r) => r.sql,
      cell: (r) =>
        r.model === best ? (
          <span className="sw-cell-stack">
            <span>{formatNumber(r.sql, { digits: 3 })}</span>
            <span className="sw-muted sw-text-sm">CI {ciRange(h.sql, fmt.number(3))}</span>
          </span>
        ) : (
          formatNumber(r.sql, { digits: 3 })
        ),
    },
    ...(summary.families.some((r) => r.selection_sql !== null && r.selection_sql !== undefined)
      ? [
          {
            id: "selection",
            header: "SQL on selection origins",
            numeric: true,
            sortValue: (r: FamilyRow) => r.selection_sql ?? null,
            cell: (r: FamilyRow) => formatNumber(r.selection_sql ?? null, { digits: 3 }),
          },
        ]
      : []),
    {
      id: "wql",
      header: "WQL",
      numeric: true,
      sortValue: (r) => r.wql,
      cell: (r) => formatNumber(r.wql, { digits: 3 }),
    },
    {
      id: "mase",
      header: "MASE",
      numeric: true,
      sortValue: (r) => r.mase,
      cell: (r) => formatNumber(r.mase, { digits: 3 }),
    },
    {
      id: "cov80",
      header: "80% coverage",
      numeric: true,
      sortValue: (r) => r.coverage_80,
      cell: (r) => coverageCell(r.coverage_80, 0.8),
    },
    {
      id: "cov95",
      header: "95% coverage",
      numeric: true,
      sortValue: (r) => r.coverage_95,
      cell: (r) => coverageCell(r.coverage_95, 0.95),
    },
    {
      id: "raw",
      header: "Before calibration (80% / 95%)",
      numeric: true,
      cell: (r) =>
        `${formatPercent(r.coverage_80_uncalibrated)} / ${formatPercent(r.coverage_95_uncalibrated)}`,
    },
    {
      id: "skus",
      header: "SKUs",
      numeric: true,
      sortValue: (r) => r.n_skus,
      cell: (r) => formatInteger(r.n_skus),
    },
    {
      id: "time",
      header: "Fit + predict",
      numeric: true,
      sortValue: (r) => r.fit_seconds + r.predict_seconds,
      cell: (r) => `${formatNumber(r.fit_seconds + r.predict_seconds, { digits: 1 })} s`,
    },
  ];
  return (
    <Panel
      title="Models compared"
      description={`SQL: scaled quantile loss; WQL: weighted quantile loss; MASE: scaled error of the median. Lower is better for all three. Confidence intervals are computed for the best model; the others are point estimates on the same weeks and SKUs.${
        originWindows(summary.data).split
          ? " The model with the lowest SQL on the selection origins was chosen; every other column is measured on the held-out origins."
          : ""
      }`}
    >
      <DataTable
        caption="Accuracy and calibration by model"
        captionHidden
        columns={columns}
        rows={summary.families}
        rowKey={(r) => r.model}
        defaultSort={{ columnId: "sql", direction: "ascending" }}
        density="compact"
      />
    </Panel>
  );
}

function ClassesPanel({ summary }: { summary: BacktestSummary }) {
  const best = summary.headline.best_model;
  const benchmark = summary.headline.benchmark;
  const hasChampion = summary.families.some((f) => f.model === "champion");
  const models = [
    best,
    benchmark,
    ...(hasChampion && best !== "champion" ? ["champion"] : []),
  ].filter((m, i, all) => all.indexOf(m) === i);
  const columns: Column<ClassRow>[] = [
    { id: "cls", header: "Demand class", rowHeader: true, cell: (r) => <ClassBadge cls={r.cls} /> },
    {
      id: "skus",
      header: "SKUs now",
      numeric: true,
      sortValue: (r) => r.n_skus,
      cell: (r) => formatInteger(r.n_skus),
    },
    ...models.map((model) => ({
      id: `sql-${model}`,
      header: `SQL, ${model === "champion" ? "current champion" : familyLabel(model)}`,
      numeric: true,
      sortValue: (r: ClassRow) => r.sql[model] ?? null,
      cell: (r: ClassRow) => formatNumber(r.sql[model] ?? null, { digits: 3 }),
    })),
    {
      id: "cov80",
      header: "80% coverage",
      numeric: true,
      sortValue: (r) => r.coverage_80,
      cell: (r) => coverageCell(r.coverage_80, 0.8),
    },
    {
      id: "cov95",
      header: "95% coverage",
      numeric: true,
      sortValue: (r) => r.coverage_95,
      cell: (r) => coverageCell(r.coverage_95, 0.95),
    },
  ];
  return (
    <Panel
      title="By demand class"
      description="Coverage is for the best model. Lumpy and intermittent SKUs are naturally harder to forecast. A SKU is classed again at every forecast origin and scored under the class it had then; SKUs now counts each SKU once, by its class at the latest origin, so a class can have scores and no SKUs now."
    >
      <DataTable
        caption="Accuracy by demand class"
        captionHidden
        columns={columns}
        rows={summary.per_class}
        rowKey={(r) => r.cls}
        density="compact"
      />
    </Panel>
  );
}

function SkuLookup({ backtestId }: { backtestId: string }) {
  const { org } = useOrg();
  const [query, setQuery] = useState("");
  const trimmed = query.trim();
  const matches = useQuery({
    queryKey: productKeys.catalogList(org.id, {
      q: trimmed,
      cls: null,
      sort: "-total",
      offset: 0,
      limit: 8,
    }),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/catalog", {
          params: {
            path: { org_id: org.id },
            query: { ...(trimmed ? { q: trimmed } : {}), sort: "-total", limit: 8 },
          },
        }),
      ),
    placeholderData: (previous) => previous,
  });
  return (
    <Panel
      title="Look at one SKU"
      description="Its forecasts against what sold, each model's error, and the replayed orders."
    >
      <div className="sw-stack">
        <TextField
          label="Find a SKU"
          type="search"
          value={query}
          maxLength={100}
          onChange={(event) => setQuery(event.target.value)}
        />
        {matches.data && matches.data.items.length > 0 ? (
          <ul className="sw-list" aria-label={trimmed ? "Matching SKUs" : "Best-selling SKUs"}>
            {matches.data.items.map((item) => (
              <li key={item.sku}>
                <Link to={productPath(org.id, "evidence", backtestId, "skus", item.sku)}>
                  {item.sku}
                </Link>
                {item.description && <span className="sw-muted"> · {item.description}</span>}
              </li>
            ))}
          </ul>
        ) : (
          matches.data && <p className="sw-muted">No SKU matches “{trimmed}”.</p>
        )}
      </div>
    </Panel>
  );
}

function ProtocolPanel({
  summary,
  backtest,
}: {
  summary: BacktestSummary;
  backtest: BacktestView;
}) {
  const d = summary.data;
  const windows = originWindows(d);
  const decision: DecisionSummary | null = summary.decision;
  return (
    <Panel title="How this was tested">
      <DescriptionList
        items={[
          {
            term: "Run",
            detail: `${formatDate(backtest.created_at)}${backtest.finished_at ? `, finished ${formatDate(backtest.finished_at)}` : ""}`,
          },
          {
            term: "History",
            detail: `${formatInteger(d.weeks)} weeks, ${formatWeek(d.panel_start)} to ${formatWeek(d.panel_end)}`,
          },
          {
            term: "SKUs scored",
            detail: `${formatInteger(d.skus)} (${formatInteger(d.skus_excluded)} left out)`,
          },
          {
            term: "Forecast origins",
            detail: windows.split
              ? `Model selected on ${originCount(windows.selection)}${d.selection_origins?.[0] ? ` from ${formatWeek(d.selection_origins[0])}` : ""}, then evaluated on ${originCount(windows.evaluation, "held-out ")}${d.scored_origins[0] ? ` from ${formatWeek(d.scored_origins[0])}` : ""}; each origin forecasts ${d.horizon} weeks ahead, plus ${originCount(windows.warmup, "warm-up ")} for calibration. The selection used no week the evaluation scores${d.selection_cutoff ? ` (nothing after ${formatWeek(d.selection_cutoff)})` : ""}.`
              : `${d.scored_origins.length} scored weeks${d.scored_origins[0] ? ` from ${formatWeek(d.scored_origins[0])}` : ""}, each forecasting ${d.horizon} weeks ahead, plus ${d.origins.length - d.scored_origins.length} warm-up weeks for calibration`,
          },
          {
            term: "Models",
            detail: summary.families
              .map((f) => (f.model === "champion" ? "current champion" : familyLabel(f.family)))
              .join(", "),
          },
          ...(decision
            ? [
                {
                  term: "Order replay",
                  detail: `${formatInteger(decision.skus)} SKUs over ${decision.weeks} weeks; target service ${formatPercent(decision.target_service_level, { digits: 0 })}; ${ruleName(decision)} with ${decision.merchant_lookback_weeks}-week average`,
                },
              ]
            : []),
        ]}
      />
    </Panel>
  );
}
