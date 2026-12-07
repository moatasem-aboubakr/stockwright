/**
 * The service-level frontier: average stock on hand (x) against fill rate (y) for the calibrated policy
 * over a sweep of service targets and for the merchant's N-weeks rule over a sweep of N. Up and to the
 * left is better. The two series differ by colour, marker shape and line style; the merchant's current
 * rule and the policy at the target service level are labelled directly. Points are focusable.
 */
import { scaleLinear } from "d3-scale";
import { line } from "d3-shape";
import { useState } from "react";

import {
  AxisBottom,
  AxisLeft,
  ChartDataTable,
  ChartFrame,
  ChartPoint,
  ChartTooltip,
  KEYBOARD_HINT_SERIES,
  Legend,
  TooltipRows,
  formatPercentTick,
  paddedDomain,
  tickCount,
  useRovingPoints,
} from "../../../charts";
import { formatPercent } from "../../../lib/format";
import { formatUnits } from "../../product/format";
import type { DecisionSummary, FrontierPoint } from "../../product/types";

export type Series = "policy" | "rule";

export interface PlotPoint {
  series: Series;
  parameter: number;
  onHand: number;
  fill: number;
  efficient: boolean;
  /** The merchant's current N, or the policy at the configured service target. */
  current: boolean;
}

function settingLabel(point: Pick<PlotPoint, "series" | "parameter">): string {
  return point.series === "policy"
    ? `${formatPercent(point.parameter, { digits: Math.abs(point.parameter * 100 - Math.round(point.parameter * 100)) < 1e-6 ? 0 : 1 })} service target`
    : `N = ${point.parameter} weeks`;
}

/** Points with both coordinates, sorted by stock, with the current settings marked. */
export function frontierPoints(decision: DecisionSummary): PlotPoint[] {
  const convert = (
    series: Series,
    points: readonly FrontierPoint[],
    current: number,
  ): PlotPoint[] =>
    points
      .filter(
        (p): p is FrontierPoint & { average_on_hand: number; fill_rate: number } =>
          p.average_on_hand !== null && p.fill_rate !== null,
      )
      .map((p) => ({
        series,
        parameter: p.parameter,
        onHand: p.average_on_hand,
        fill: p.fill_rate,
        efficient: p.efficient,
        current: Math.abs(p.parameter - current) < 1e-9,
      }))
      .sort((a, b) => a.onHand - b.onHand);
  return [
    ...convert("policy", decision.policy_frontier, decision.target_service_level),
    ...convert("rule", decision.rule_frontier, decision.merchant_cover_weeks),
  ];
}

const SERIES = {
  policy: { name: "Stockwright policy", mark: "series-1", shape: "circle", dashed: false },
  rule: { name: "Your N-weeks rule", mark: "series-2", shape: "square", dashed: true },
} as const;

export function pointLabel(point: PlotPoint): string {
  return `${SERIES[point.series].name}, ${settingLabel(point)}${point.current ? " (current setting)" : ""}: ${formatPercent(
    point.fill,
  )} fill rate with ${formatUnits(point.onHand)} units on hand per SKU`;
}

export function describeFrontier(points: readonly PlotPoint[]): string {
  const current = points.find((p) => p.series === "rule" && p.current);
  const target = points.find((p) => p.series === "policy" && p.current);
  const parts = [
    "Average units on hand per SKU against fill rate, for Stockwright's policy at several service targets and for your N-weeks rule at several values of N. Higher and further left is better.",
  ];
  if (current)
    parts.push(
      `Your current rule: ${formatPercent(current.fill)} fill with ${formatUnits(current.onHand)} units on hand.`,
    );
  if (target)
    parts.push(
      `The policy at your service target: ${formatPercent(target.fill)} fill with ${formatUnits(target.onHand)} units on hand.`,
    );
  return parts.join(" ");
}

export function FrontierChart({ decision }: { decision: DecisionSummary }) {
  const points = frontierPoints(decision);
  const [active, setActive] = useState<number | null>(null);
  const roving = useRovingPoints(points.map((_, index) => index));

  const scales = (innerWidth: number, innerHeight: number) => ({
    x: scaleLinear(
      paddedDomain(
        points.map((p) => p.onHand),
        { includeZero: true },
      ),
      [0, innerWidth],
    ).nice(),
    y: scaleLinear(
      paddedDomain(
        points.map((p) => p.fill),
        { includeZero: false, padding: 0.1, max: 1 },
      ),
      [innerHeight, 0],
    ).nice(),
  });

  return (
    <ChartFrame
      title="Fill rate against stock held"
      description={describeFrontier(points)}
      summary={`Fill rate (up) against average units on hand per SKU (across), simulated over the last ${decision.weeks} weeks for ${decision.skus} SKUs. Each point is one setting.`}
      height={320}
      interactive
      keyboardHint={KEYBOARD_HINT_SERIES}
      margin={{ top: 24, right: 24, bottom: 40, left: 56 }}
      legend={
        <Legend
          items={[
            { mark: SERIES.policy.mark, label: SERIES.policy.name, shape: "point" },
            { mark: SERIES.rule.mark, label: SERIES.rule.name, shape: "square" },
          ]}
        />
      }
      table={
        <ChartDataTable<PlotPoint>
          caption="Fill rate against stock held"
          columns={[
            { id: "series", header: "Approach", value: (p) => SERIES[p.series].name },
            {
              id: "setting",
              header: "Setting",
              value: (p) => p.parameter,
              format: (p) => `${settingLabel(p)}${p.current ? " (current)" : ""}`,
            },
            {
              id: "onhand",
              header: "Units on hand per SKU",
              numeric: true,
              value: (p) => p.onHand,
              format: (p) => formatUnits(p.onHand),
            },
            {
              id: "fill",
              header: "Fill rate",
              numeric: true,
              value: (p) => p.fill,
              format: (p) => formatPercent(p.fill),
            },
            {
              id: "efficient",
              header: "On the frontier",
              value: (p) => (p.efficient ? "Yes" : "No"),
            },
          ]}
          rows={points}
          rowKey={(p) => `${p.series}-${p.parameter}`}
        />
      }
      overlay={(dims) => {
        const point = active === null ? undefined : points[active];
        if (!point) return null;
        const { x, y } = scales(dims.innerWidth, dims.innerHeight);
        return (
          <ChartTooltip
            x={dims.margin.left + x(point.onHand)}
            y={dims.margin.top + y(point.fill)}
            containerWidth={dims.width}
          >
            <TooltipRows
              rows={[
                { label: SERIES[point.series].name, value: settingLabel(point) },
                { label: "Fill rate", value: formatPercent(point.fill) },
                { label: "On hand per SKU", value: formatUnits(point.onHand) },
              ]}
            />
          </ChartTooltip>
        );
      }}
    >
      {({ innerWidth, innerHeight }) => {
        if (points.length === 0) return null;
        const { x, y } = scales(innerWidth, innerHeight);
        const path = line<PlotPoint>()
          .x((p) => x(p.onHand))
          .y((p) => y(p.fill));
        return (
          <>
            <AxisLeft
              scale={y}
              ticks={tickCount(innerHeight, 50)}
              gridLength={innerWidth}
              format={(v) => formatPercentTick(v)}
            />
            <AxisBottom
              scale={x}
              offset={innerHeight}
              ticks={tickCount(innerWidth, 80)}
              format={(v) => formatUnits(v)}
              label="Units on hand per SKU"
            />
            {(["policy", "rule"] as const).map((series) => (
              <path
                key={series}
                className={`sw-mark-stroke--${SERIES[series].mark}${SERIES[series].dashed ? " sw-mark--dashed" : ""}`}
                d={path(points.filter((p) => p.series === series)) ?? ""}
              />
            ))}
            {points.map((point, index) => (
              <ChartPoint
                key={`${point.series}-${point.parameter}`}
                x={x(point.onHand)}
                y={y(point.fill)}
                mark={SERIES[point.series].mark}
                shape={SERIES[point.series].shape}
                radius={point.current ? 6 : 4.5}
                active={active === index}
                label={pointLabel(point)}
                series={point.series}
                tabStop={roving.isTabStop(index)}
                onFocus={() => roving.onPointFocus(index)}
                onActivate={() => setActive(index)}
                onDeactivate={() => setActive((current) => (current === index ? null : current))}
              />
            ))}
            {points
              .filter((p) => p.current)
              .map((p) => {
                // The policy curve lies above the rule's and both rise to the right, so the policy's
                // label goes above-left of its point and the rule's below-right, clear of both lines.
                const px = x(p.onHand);
                const policy = p.series === "policy";
                const leftward = policy ? px > 120 : px > innerWidth - 120;
                return (
                  <text
                    key={`label-${p.series}`}
                    className="sw-chart-label sw-chart-label--strong"
                    x={px + (leftward ? -10 : 10)}
                    y={y(p.fill) + (policy ? -10 : 18)}
                    textAnchor={leftward ? "end" : "start"}
                    aria-hidden="true"
                  >
                    {p.series === "rule"
                      ? `Your rule (N = ${p.parameter})`
                      : `Policy at ${formatPercent(p.parameter, { digits: 0 })}`}
                  </text>
                );
              })}
          </>
        );
      }}
    </ChartFrame>
  );
}
