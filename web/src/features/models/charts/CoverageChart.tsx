/**
 * Live coverage over time: the share of SKUs whose actual demand fell inside the forecast's 80% and 95%
 * intervals each week, the rolling 80% coverage the breach rule uses, the nominal levels as reference
 * lines, and breach markers. Weekly 80% points are focusable; the table is the full text equivalent.
 */
import { scaleLinear, scaleUtc } from "d3-scale";
import { line } from "d3-shape";
import { useState } from "react";

import {
  AxisBottom,
  AxisLeft,
  ChartDataTable,
  ChartFrame,
  ChartPoint,
  ChartTooltip,
  Legend,
  TooltipRows,
  formatPercentTick,
  formatWeek,
  markerPath,
  paddedDomain,
  tickCount,
  useRovingPoints,
  weekAxisFormatter,
  weekDate,
  weekTicks,
} from "../../../charts";
import { formatInteger, formatNumber, formatPercent } from "../../../lib/format";
import type { MonitorPoint } from "../../product/types";

interface Row extends MonitorPoint {
  date: Date;
}

export function coverageLabel(point: MonitorPoint): string {
  const parts = [
    `Week of ${formatWeek(point.week)}: ${formatPercent(point.coverage80)} inside the 80% interval`,
    `${formatPercent(point.coverage95)} inside the 95% interval`,
    `${formatInteger(point.n)} SKUs`,
  ];
  if (point.rolling_coverage80 !== null)
    parts.push(`rolling 80% coverage ${formatPercent(point.rolling_coverage80)}`);
  if (point.breach) parts.push("coverage breach");
  return parts.join(", ");
}

export function describeCoverage(points: readonly MonitorPoint[]): string {
  if (points.length === 0) return "No weeks scored yet.";
  const first = points[0];
  const last = points.at(-1);
  if (!first || !last) return "No weeks scored yet.";
  const breaches = points.filter((p) => p.breach).length;
  return [
    `Weekly interval coverage for ${points.length} scored weeks, from ${formatWeek(first.week)} to ${formatWeek(last.week)}.`,
    `In the latest week ${formatPercent(last.coverage80)} of SKUs fell inside the 80% interval (target 80%) and ${formatPercent(
      last.coverage95,
    )} inside the 95% interval (target 95%).`,
    breaches > 0
      ? `${breaches} ${breaches === 1 ? "week was" : "weeks were"} flagged as a coverage breach.`
      : "No coverage breach.",
  ].join(" ");
}

export function CoverageChart({
  points,
  title = "Interval coverage by week",
}: {
  points: readonly MonitorPoint[];
  title?: string;
}) {
  const [active, setActive] = useState<number | null>(null);
  const rows: Row[] = points
    .map((p) => ({ ...p, date: weekDate(p.week) }))
    .sort((a, b) => a.date.getTime() - b.date.getTime());
  const roving = useRovingPoints(
    rows.flatMap((r, index) => (r.coverage80 === null ? [] : [index])),
  );

  const scales = (innerWidth: number, innerHeight: number) => {
    const first = rows[0]?.date ?? new Date(0);
    const last = rows.at(-1)?.date ?? first;
    const end =
      last.getTime() === first.getTime() ? new Date(first.getTime() + 7 * 86_400_000) : last;
    const lows = rows.flatMap((r) => [r.coverage80, r.coverage95, r.rolling_coverage80]);
    return {
      x: scaleUtc([first, end], [0, innerWidth]),
      y: scaleLinear(
        paddedDomain([...lows, 0.8, 1], { includeZero: false, padding: 0.05, min: 0, max: 1 }),
        [innerHeight, 0],
      ),
      domain: [first, end] as [Date, Date],
    };
  };

  return (
    <ChartFrame
      title={title}
      description={describeCoverage(rows)}
      summary="Share of SKUs whose actual weekly demand fell inside the forecast interval. Dashed lines are the targets."
      height={300}
      interactive
      margin={{ top: 20, right: 80, bottom: 32, left: 48 }}
      legend={
        <Legend
          items={[
            { mark: "series-1", label: "80% interval, weekly", shape: "point" },
            { mark: "median", label: "80% interval, rolling (breach rule)", shape: "line" },
            { mark: "series-2", label: "95% interval, weekly", shape: "dashed" },
            { mark: "breach", label: "Coverage breach", shape: "triangle" },
          ]}
        />
      }
      table={
        <ChartDataTable<Row>
          caption={title}
          columns={[
            {
              id: "week",
              header: "Week of",
              value: (r) => r.week,
              format: (r) => formatWeek(r.week),
            },
            {
              id: "n",
              header: "SKUs",
              numeric: true,
              value: (r) => r.n,
              format: (r) => formatInteger(r.n),
            },
            {
              id: "c80",
              header: "80% coverage",
              numeric: true,
              value: (r) => r.coverage80,
              format: (r) => formatPercent(r.coverage80),
            },
            {
              id: "r80",
              header: "Rolling 80%",
              numeric: true,
              value: (r) => r.rolling_coverage80,
              format: (r) => formatPercent(r.rolling_coverage80),
            },
            {
              id: "ub",
              header: "Rolling upper bound",
              numeric: true,
              value: (r) => r.rolling_upper_bound,
              format: (r) => formatPercent(r.rolling_upper_bound),
            },
            {
              id: "c95",
              header: "95% coverage",
              numeric: true,
              value: (r) => r.coverage95,
              format: (r) => formatPercent(r.coverage95),
            },
            {
              id: "sql",
              header: "Error (SQL)",
              numeric: true,
              value: (r) => r.sql,
              format: (r) => formatNumber(r.sql, { digits: 3 }),
            },
            { id: "breach", header: "Breach", value: (r) => (r.breach ? "Yes" : "No") },
          ]}
          rows={rows}
          rowKey={(r) => r.week}
        />
      }
      overlay={(dims) => {
        const row = active === null ? undefined : rows[active];
        if (!row) return null;
        const { x, y } = scales(dims.innerWidth, dims.innerHeight);
        return (
          <ChartTooltip
            x={dims.margin.left + x(row.date)}
            y={dims.margin.top + y(row.coverage80 ?? 0.8)}
            containerWidth={dims.width}
          >
            <TooltipRows
              rows={[
                { label: "Week of", value: formatWeek(row.week) },
                { label: "80% coverage", value: formatPercent(row.coverage80) },
                { label: "Rolling 80%", value: formatPercent(row.rolling_coverage80) },
                { label: "95% coverage", value: formatPercent(row.coverage95) },
                { label: "SKUs", value: formatInteger(row.n) },
                ...(row.breach ? [{ label: "Status", value: "Breach" }] : []),
              ]}
            />
          </ChartTooltip>
        );
      }}
    >
      {({ innerWidth, innerHeight }) => {
        if (rows.length === 0) return null;
        const { x, y, domain } = scales(innerWidth, innerHeight);
        const lineOf = (value: (r: Row) => number | null) =>
          line<Row>()
            .defined((r) => value(r) !== null)
            .x((r) => x(r.date))
            .y((r) => y(value(r) ?? 0))(rows) ?? "";
        return (
          <>
            <AxisLeft
              scale={y}
              ticks={tickCount(innerHeight, 45)}
              gridLength={innerWidth}
              format={(v) => formatPercentTick(v)}
            />
            <AxisBottom
              scale={x}
              offset={innerHeight}
              tickValues={weekTicks(
                rows.map((r) => r.date),
                tickCount(innerWidth, 90),
              )}
              format={weekAxisFormatter(domain)}
            />
            {[0.8, 0.95].map((level) => (
              <g key={level} aria-hidden="true">
                <line
                  className="sw-chart-reference-line"
                  x1={0}
                  x2={innerWidth}
                  y1={y(level)}
                  y2={y(level)}
                />
                {/* Clear of the last week's markers, which sit on the plot's right edge. */}
                <text className="sw-chart-label" x={innerWidth + 10} y={y(level)} dy="0.32em">
                  {formatPercent(level, { digits: 0 })} target
                </text>
              </g>
            ))}
            <path
              className="sw-mark-stroke--series-2 sw-mark--dashed"
              d={lineOf((r) => r.coverage95)}
            />
            {rows.map((r) =>
              r.coverage95 === null ? null : (
                <path
                  key={`c95-${r.week}`}
                  className="sw-mark-fill--series-2"
                  transform={`translate(${x(r.date)},${y(r.coverage95)})`}
                  d={markerPath("square", 3)}
                  aria-hidden="true"
                />
              ),
            )}
            <path className="sw-mark-stroke--median" d={lineOf((r) => r.rolling_coverage80)} />
            {rows.map((r, index) =>
              r.coverage80 === null ? null : (
                <ChartPoint
                  key={`c80-${r.week}`}
                  x={x(r.date)}
                  y={y(r.coverage80)}
                  mark="series-1"
                  radius={3.5}
                  active={active === index}
                  label={coverageLabel(r)}
                  tabStop={roving.isTabStop(index)}
                  onFocus={() => roving.onPointFocus(index)}
                  onActivate={() => setActive(index)}
                  onDeactivate={() => setActive((current) => (current === index ? null : current))}
                />
              ),
            )}
            {rows.map((r) =>
              r.breach ? (
                <g key={`breach-${r.week}`} aria-hidden="true">
                  <line
                    className="sw-mark-stroke--breach"
                    x1={x(r.date)}
                    x2={x(r.date)}
                    y1={10}
                    y2={innerHeight}
                    strokeDasharray="2 3"
                  />
                  <path
                    className="sw-mark-fill--breach"
                    transform={`translate(${x(r.date)},4)`}
                    d={markerPath("triangle", 5)}
                  />
                </g>
              ) : null,
            )}
          </>
        );
      }}
    </ChartFrame>
  );
}
