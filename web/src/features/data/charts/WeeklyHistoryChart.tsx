/**
 * Weekly units sold for one SKU: thin bars on a UTC week axis, with weeks the shop was closed shaded
 * (no order line at all that week, PREREGISTRATION §2.1 rule 7). Hover shows the week's values; the data
 * table is the keyboard and screen-reader equivalent.
 */
import { scaleLinear, scaleUtc } from "d3-scale";
import { useState } from "react";

import {
  AxisBottom,
  AxisLeft,
  ChartDataTable,
  ChartFrame,
  ChartTooltip,
  Crosshair,
  HoverLayer,
  Legend,
  TooltipRows,
  formatCompactTick,
  formatWeek,
  paddedDomain,
  tickCount,
  weekAxisFormatter,
  weekDate,
  weekTicks,
} from "../../../charts";
import { formatCurrency, formatInteger } from "../../../lib/format";
import { formatUnits } from "../../product/format";
import type { HistoryPoint } from "../../product/types";

const DAY = 86_400_000;

export interface HistorySummary {
  weeks: number;
  total: number;
  closed: number;
  peak: HistoryPoint | null;
  first: string | null;
  last: string | null;
}

export function summariseHistory(history: readonly HistoryPoint[]): HistorySummary {
  let total = 0;
  let closed = 0;
  let peak: HistoryPoint | null = null;
  for (const point of history) {
    total += point.quantity;
    if (point.closed) closed += 1;
    if (!peak || point.quantity > peak.quantity) peak = point;
  }
  return {
    weeks: history.length,
    total,
    closed,
    peak,
    first: history[0]?.week ?? null,
    last: history.at(-1)?.week ?? null,
  };
}

export function describeHistory(history: readonly HistoryPoint[]): string {
  const s = summariseHistory(history);
  if (s.weeks === 0 || !s.first || !s.last) return "No weekly sales recorded yet.";
  const parts = [
    `Units sold per week for ${formatInteger(s.weeks)} weeks, from the week of ${formatWeek(s.first)} to the week of ${formatWeek(s.last)}.`,
    `${formatUnits(s.total)} units in total.`,
  ];
  if (s.peak && s.peak.quantity > 0) {
    parts.push(
      `The busiest week was ${formatWeek(s.peak.week)} with ${formatUnits(s.peak.quantity)} units.`,
    );
  }
  if (s.closed > 0)
    parts.push(`${formatInteger(s.closed)} weeks were closures with no sales at all.`);
  return parts.join(" ");
}

export function WeeklyHistoryChart({
  history,
  currency,
  title = "Weekly units sold",
}: {
  history: readonly HistoryPoint[];
  currency: string | null;
  title?: string;
}) {
  const [active, setActive] = useState<number | null>(null);
  const points = history.map((p) => ({ ...p, date: weekDate(p.week) }));
  const hasClosures = points.some((p) => p.closed);

  return (
    <ChartFrame
      title={title}
      description={describeHistory(history)}
      summary="Units per week (Monday to Sunday)"
      height={260}
      margin={{ top: 16, right: 16, bottom: 32, left: 48 }}
      legend={
        hasClosures ? (
          <Legend
            items={[
              { mark: "series-1", label: "Units sold", shape: "square" },
              { mark: "reference", label: "Closed week (no sales at all)", shape: "square" },
            ]}
          />
        ) : undefined
      }
      table={
        <ChartDataTable
          caption={title}
          columns={[
            {
              id: "week",
              header: "Week of",
              value: (p: HistoryPoint) => p.week,
              format: (p) => formatWeek(p.week),
            },
            {
              id: "units",
              header: "Units",
              value: (p) => p.quantity,
              numeric: true,
              format: (p) => formatUnits(p.quantity),
            },
            {
              id: "price",
              header: "Average price",
              value: (p) => p.mean_price,
              numeric: true,
              format: (p) =>
                p.mean_price === null
                  ? "—"
                  : currency
                    ? formatCurrency(p.mean_price, currency)
                    : formatUnits(p.mean_price),
            },
            { id: "closed", header: "Closed", value: (p) => (p.closed ? "Yes" : "No") },
          ]}
          rows={history}
          rowKey={(p) => p.week}
        />
      }
      overlay={(dims) => {
        const point = active === null ? undefined : points[active];
        if (!point || points.length === 0) return null;
        const first = points[0];
        const last = points.at(-1);
        if (!first || !last) return null;
        const x = scaleUtc(
          [first.date, new Date(last.date.getTime() + 7 * DAY)],
          [0, dims.innerWidth],
        );
        const centre = (x(point.date) + x(new Date(point.date.getTime() + 7 * DAY))) / 2;
        return (
          <ChartTooltip
            x={dims.margin.left + centre}
            y={dims.margin.top}
            containerWidth={dims.width}
          >
            <TooltipRows
              rows={[
                { label: "Week of", value: formatWeek(point.week) },
                { label: "Units", value: formatUnits(point.quantity) },
                ...(point.mean_price !== null && currency
                  ? [{ label: "Average price", value: formatCurrency(point.mean_price, currency) }]
                  : []),
                ...(point.closed ? [{ label: "Status", value: "Closed" }] : []),
              ]}
            />
          </ChartTooltip>
        );
      }}
    >
      {({ innerWidth, innerHeight }) => {
        const first = points[0];
        const last = points.at(-1);
        if (!first || !last) return null;
        const end = new Date(last.date.getTime() + 7 * DAY);
        const x = scaleUtc([first.date, end], [0, innerWidth]);
        const y = scaleLinear(paddedDomain(points.map((p) => p.quantity)), [innerHeight, 0]).nice();
        const step = innerWidth / points.length;
        const gap = step > 4 ? 2 : 0;
        const width = Math.max(1, step - gap);
        const centres = points.map((p) => x(p.date) + step / 2);
        const activePoint = active === null ? undefined : points[active];
        return (
          <>
            {points.map((p) =>
              p.closed ? (
                <g key={`closed-${p.week}`}>
                  <rect
                    className="sw-chart-closed"
                    x={x(p.date)}
                    width={Math.max(1, step)}
                    height={innerHeight}
                  />
                  <rect
                    className="sw-chart-closed-marker"
                    x={x(p.date) + gap / 2}
                    y={innerHeight - 4}
                    width={width}
                    height={4}
                  />
                </g>
              ) : null,
            )}
            <AxisLeft
              scale={y}
              ticks={tickCount(innerHeight, 50)}
              gridLength={innerWidth}
              format={(v) => formatCompactTick(v)}
            />
            <AxisBottom
              scale={x}
              offset={innerHeight}
              tickValues={weekTicks(
                points.map((p) => p.date),
                tickCount(innerWidth, 90),
              )}
              format={weekAxisFormatter([first.date, end])}
            />
            {points.map((p, index) => {
              const top = y(p.quantity);
              const height = Math.max(0, innerHeight - top);
              if (height <= 0) return null;
              return (
                <rect
                  key={p.week}
                  className={
                    index === active ? "sw-chart-bar sw-chart-bar--active" : "sw-chart-bar"
                  }
                  x={x(p.date) + gap / 2}
                  y={top}
                  width={width}
                  height={height}
                />
              );
            })}
            {activePoint && <Crosshair x={x(activePoint.date) + step / 2} height={innerHeight} />}
            <HoverLayer
              width={innerWidth}
              height={innerHeight}
              positions={centres}
              onHover={setActive}
            />
          </>
        );
      }}
    </ChartFrame>
  );
}
