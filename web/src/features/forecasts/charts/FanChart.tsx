/**
 * A fan chart: recent actual sales as a line, then the forecast's central intervals as nested bands
 * (widest first) and its median as a line, with a marker where the forecast starts. Median points are
 * focusable and show the week's numbers; the data table is the full text equivalent.
 *
 * The same component draws backtest forecasts against what actually sold (actuals overlap the forecast
 * weeks there).
 */
import { scaleLinear, scaleUtc } from "d3-scale";
import { area, line } from "d3-shape";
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
  availableBands,
  formatCompactTick,
  formatWeek,
  paddedDomain,
  quantileAt,
  tickCount,
  useRovingPoints,
  weekAxisFormatter,
  weekDate,
  weekTicks,
  type Band,
  type LegendMark,
  type QuantileMap,
} from "../../../charts";
import { formatPercent } from "../../../lib/format";
import { formatUnits } from "../../product/format";

export interface ActualPoint {
  week: string;
  value: number;
  closed?: boolean;
}

export interface ForecastPoint {
  week: string;
  quantiles: QuantileMap;
}

export interface FanRow {
  week: string;
  date: Date;
  median: number | null;
  bands: Band[];
  actual: number | null;
}

/** Joins forecast weeks with the bands the quantiles support and any actual value for that week. */
export function fanRows(
  forecast: readonly ForecastPoint[],
  levels: readonly number[],
  actuals: readonly ActualPoint[] = [],
): FanRow[] {
  const actualByWeek = new Map(actuals.map((a) => [a.week, a.value]));
  return forecast
    .map((point) => ({
      week: point.week,
      date: weekDate(point.week),
      median: quantileAt(point.quantiles, 0.5),
      bands: availableBands(point.quantiles, levels),
      actual: actualByWeek.get(point.week) ?? null,
    }))
    .sort((a, b) => a.date.getTime() - b.date.getTime());
}

const BAND_MARK: Record<number, LegendMark> = {
  0.95: "band-outer",
  0.8: "band-inner",
  0.5: "band-core",
};

function bandMark(level: number): LegendMark {
  return BAND_MARK[level] ?? "band-outer";
}

function levelLabel(level: number): string {
  return formatPercent(level, { digits: 0 });
}

function bandOf(row: FanRow, level: number): Band | undefined {
  return row.bands.find((b) => b.level === level);
}

export function describeFan(rows: readonly FanRow[], actuals: readonly ActualPoint[]): string {
  if (rows.length === 0) return "No forecast values.";
  const first = rows[0];
  const last = rows.at(-1);
  if (!first || !last) return "No forecast values.";
  const widest = first.bands[0];
  // Weekly medians do not add up to a total (for a slow mover each is often 0), so no total is stated here;
  // the forecast list shows the expected total computed by the server.
  const parts = [
    `Forecast for ${rows.length} weeks, from the week of ${formatWeek(first.week)} to the week of ${formatWeek(last.week)}.`,
    `Median ${formatUnits(first.median)} units in the first week.`,
  ];
  if (widest) {
    parts.push(
      `In the first week, demand should fall between ${formatUnits(widest.lower)} and ${formatUnits(widest.upper)} units with ${levelLabel(widest.level)} probability.`,
    );
  }
  if (actuals.length > 0) parts.push(`Actual weekly sales are shown for ${actuals.length} weeks.`);
  return parts.join(" ");
}

export function FanChart({
  title,
  summary,
  actuals,
  forecast,
  levels,
  origin,
  actualLabel = "Actual units sold",
}: {
  title: string;
  summary?: string;
  actuals: readonly ActualPoint[];
  forecast: readonly ForecastPoint[];
  /** Central interval levels to draw, e.g. [0.5, 0.8, 0.95]. Levels the quantiles can't support are skipped. */
  levels: readonly number[];
  /** ISO week the forecast was made from (drawn as a marker). */
  origin?: string;
  actualLabel?: string;
}) {
  const [active, setActive] = useState<number | null>(null);
  const rows = fanRows(forecast, levels, actuals);
  const roving = useRovingPoints(rows.flatMap((r, index) => (r.median === null ? [] : [index])));
  const shownLevels = [...new Set(rows.flatMap((r) => r.bands.map((b) => b.level)))].sort(
    (a, b) => b - a,
  );
  const interpolated = [
    ...new Set(rows.flatMap((r) => r.bands.filter((b) => b.interpolated).map((b) => b.level))),
  ].sort((a, b) => a - b);
  const actualPoints = actuals.map((a) => ({ ...a, date: weekDate(a.week) }));
  const dates = [...rows.map((r) => r.date), ...actualPoints.map((a) => a.date)];
  const originDate = origin ? weekDate(origin) : null;
  if (originDate) dates.push(originDate);

  const legendItems: {
    mark: LegendMark;
    label: string;
    shape?: "line" | "dashed" | "area" | "point";
  }[] = [
    { mark: "actual", label: actualLabel, shape: "line" },
    { mark: "median", label: "Median forecast", shape: "line" },
    ...shownLevels.map((level) => ({
      mark: bandMark(level),
      label: `${levelLabel(level)} interval`,
      shape: "area" as const,
    })),
  ];

  const tableColumns = [
    {
      id: "week",
      header: "Week of",
      value: (r: FanRow) => r.week,
      format: (r: FanRow) => formatWeek(r.week),
    },
    {
      id: "median",
      header: "Median",
      numeric: true,
      value: (r: FanRow) => r.median,
      format: (r: FanRow) => formatUnits(r.median),
    },
    ...shownLevels
      .slice()
      .sort((a, b) => a - b)
      .map((level) => ({
        id: `band-${level}`,
        header: `${levelLabel(level)} interval`,
        numeric: true,
        value: (r: FanRow) => bandOf(r, level)?.lower ?? null,
        format: (r: FanRow) => {
          const band = bandOf(r, level);
          return band ? `${formatUnits(band.lower)} to ${formatUnits(band.upper)}` : "—";
        },
      })),
    ...(rows.some((r) => r.actual !== null)
      ? [
          {
            id: "actual",
            header: "Actual",
            numeric: true,
            value: (r: FanRow) => r.actual,
            format: (r: FanRow) => formatUnits(r.actual),
          },
        ]
      : []),
  ];

  return (
    <ChartFrame
      title={title}
      description={describeFan(rows, actuals)}
      summary={
        [
          summary,
          interpolated.length > 0
            ? `The ${interpolated.map(levelLabel).join(" and ")} ${interpolated.length > 1 ? "bands are" : "band is"} interpolated between neighbouring forecast quantiles.`
            : null,
        ]
          .filter(Boolean)
          .join(" ") || undefined
      }
      height={300}
      interactive
      margin={{ top: 20, right: 20, bottom: 32, left: 52 }}
      legend={<Legend items={legendItems} />}
      table={
        <ChartDataTable
          caption={`${title}: forecast values`}
          columns={tableColumns}
          rows={rows}
          rowKey={(r) => r.week}
        />
      }
      overlay={(dims) => {
        const row = active === null ? undefined : rows[active];
        if (!row || dates.length === 0) return null;
        const x = scaleUtc(domainOf(dates), [0, dims.innerWidth]);
        const y = scaleLinear(yDomain(rows, actualPoints), [dims.innerHeight, 0]).nice();
        return (
          <ChartTooltip
            x={dims.margin.left + x(row.date)}
            y={dims.margin.top + (row.median === null ? 0 : y(row.median))}
            containerWidth={dims.width}
          >
            <TooltipRows
              rows={[
                { label: "Week of", value: formatWeek(row.week) },
                { label: "Median", value: formatUnits(row.median) },
                ...row.bands
                  .slice()
                  .sort((a, b) => a.level - b.level)
                  .map((band) => ({
                    label: `${levelLabel(band.level)} interval`,
                    value: `${formatUnits(band.lower)}–${formatUnits(band.upper)}`,
                  })),
                ...(row.actual !== null
                  ? [{ label: "Actual", value: formatUnits(row.actual) }]
                  : []),
              ]}
            />
          </ChartTooltip>
        );
      }}
    >
      {({ innerWidth, innerHeight }) => {
        if (dates.length === 0) return null;
        const domain = domainOf(dates);
        const x = scaleUtc(domain, [0, innerWidth]);
        const y = scaleLinear(yDomain(rows, actualPoints), [innerHeight, 0]).nice();
        const median = line<FanRow>()
          .defined((r) => r.median !== null)
          .x((r) => x(r.date))
          .y((r) => y(r.median ?? 0));
        const actualLine = line<(typeof actualPoints)[number]>()
          .x((a) => x(a.date))
          .y((a) => y(a.value));
        return (
          <>
            <AxisLeft
              scale={y}
              ticks={tickCount(innerHeight, 50)}
              gridLength={innerWidth}
              format={(v) => formatCompactTick(v)}
            />
            <AxisBottom
              scale={x}
              offset={innerHeight}
              tickValues={weekTicks(dates, tickCount(innerWidth, 90))}
              format={weekAxisFormatter(domain)}
            />
            {shownLevels.map((level) => {
              const band = area<FanRow>()
                .defined((r) => bandOf(r, level) !== undefined)
                .x((r) => x(r.date))
                .y0((r) => y(bandOf(r, level)?.lower ?? 0))
                .y1((r) => y(bandOf(r, level)?.upper ?? 0));
              return (
                <path
                  key={level}
                  className={`sw-mark-fill--${bandMark(level)}`}
                  d={band(rows) ?? ""}
                />
              );
            })}
            {originDate && (
              <g aria-hidden="true">
                <line
                  className="sw-chart-reference-line"
                  x1={x(originDate)}
                  x2={x(originDate)}
                  y1={0}
                  y2={innerHeight}
                />
                <text className="sw-chart-label" x={x(originDate) + 4} y={-6}>
                  Forecast from
                </text>
              </g>
            )}
            {actualPoints.length > 1 && (
              <path className="sw-mark-stroke--actual" d={actualLine(actualPoints) ?? ""} />
            )}
            {actualPoints.length === 1 && actualPoints[0] && (
              <circle
                className="sw-mark-fill--actual"
                cx={x(actualPoints[0].date)}
                cy={y(actualPoints[0].value)}
                r={3}
                aria-hidden="true"
              />
            )}
            <path className="sw-mark-stroke--median" d={median(rows) ?? ""} />
            {rows.map((row, index) =>
              row.median === null ? null : (
                <ChartPoint
                  key={row.week}
                  x={x(row.date)}
                  y={y(row.median)}
                  mark="median"
                  radius={3.5}
                  active={active === index}
                  label={fanPointLabel(row)}
                  tabStop={roving.isTabStop(index)}
                  onFocus={() => roving.onPointFocus(index)}
                  onActivate={() => setActive(index)}
                  onDeactivate={() => setActive((current) => (current === index ? null : current))}
                />
              ),
            )}
          </>
        );
      }}
    </ChartFrame>
  );
}

export function fanPointLabel(row: FanRow): string {
  const bands = row.bands
    .slice()
    .sort((a, b) => a.level - b.level)
    .map(
      (b) => `${levelLabel(b.level)} interval ${formatUnits(b.lower)} to ${formatUnits(b.upper)}`,
    );
  return [
    `Week of ${formatWeek(row.week)}: median ${formatUnits(row.median)} units`,
    ...bands,
    ...(row.actual !== null ? [`actual ${formatUnits(row.actual)}`] : []),
  ].join(", ");
}

function domainOf(dates: readonly Date[]): [Date, Date] {
  const times = dates.map((d) => d.getTime());
  const lo = Math.min(...times);
  const hi = Math.max(...times);
  return [new Date(lo), new Date(hi === lo ? lo + 7 * 86_400_000 : hi)];
}

function yDomain(rows: readonly FanRow[], actuals: readonly { value: number }[]): [number, number] {
  return paddedDomain([
    ...rows.flatMap((r) => [r.median, ...r.bands.flatMap((b) => [b.lower, b.upper])]),
    ...actuals.map((a) => a.value),
  ]);
}
