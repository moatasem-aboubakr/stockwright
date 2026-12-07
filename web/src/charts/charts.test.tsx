import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { scaleBand, scaleLinear } from "d3-scale";
import { describe, expect, it } from "vitest";

import {
  AxisBottom,
  AxisLeft,
  ChartDataTable,
  ChartFrame,
  ChartTooltip,
  Legend,
  chartDimensions,
  clamp,
  nearestIndex,
} from ".";

interface Point {
  week: string;
  p50: number;
}

const data: Point[] = [
  { week: "2026-11-02", p50: 12 },
  { week: "2026-11-09", p50: 15 },
  { week: "2026-11-16", p50: 9 },
];

describe("ChartFrame", () => {
  it("gives the SVG a text alternative and offers the data as a table", async () => {
    render(
      <ChartFrame
        title="Weekly demand"
        description="Median forecast for three weeks; highest in the week of 9 November."
        summary="Units per week"
        legend={
          <Legend
            items={[
              { mark: "median", label: "Median" },
              { mark: "band-inner", label: "80% interval" },
            ]}
          />
        }
        table={
          <ChartDataTable
            caption="Weekly demand"
            columns={[
              { id: "week", header: "Week", value: (d: Point) => d.week },
              { id: "p50", header: "Median", value: (d: Point) => d.p50, numeric: true },
            ]}
            rows={data}
            rowKey={(d) => d.week}
          />
        }
      >
        {({ innerWidth, innerHeight }) => {
          const x = scaleBand(
            data.map((d) => d.week),
            [0, innerWidth],
          );
          const y = scaleLinear([0, 20], [innerHeight, 0]);
          return (
            <>
              <AxisLeft scale={y} gridLength={innerWidth} format={(v) => String(v)} />
              <AxisBottom scale={x} offset={innerHeight} />
            </>
          );
        }}
      </ChartFrame>,
    );
    const svg = screen.getByRole("img", { name: /Weekly demand Median forecast for three weeks/ });
    expect(svg).toHaveAttribute("width", "640");
    expect(screen.getByRole("figure")).toHaveTextContent("Units per week");
    expect(screen.getByText("80% interval")).toBeInTheDocument();
    // Axis labels are decorative for AT (the table carries the data).
    expect(svg.querySelectorAll(".sw-axis[aria-hidden='true']")).toHaveLength(2);
    expect(svg.querySelectorAll(".sw-axis--bottom .sw-axis__label")).toHaveLength(3);
    expect(svg.querySelectorAll(".sw-axis--left .sw-axis__grid").length).toBeGreaterThan(2);
    await userEvent.click(screen.getByText("Show the data as a table"));
    expect(screen.getByRole("table", { name: "Weekly demand" })).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(4);
  });

  it("never draws narrower than its minimum width", () => {
    expect(chartDimensions(200, 100, { top: 10, right: 10, bottom: 20, left: 30 })).toMatchObject({
      innerWidth: 160,
      innerHeight: 70,
    });
    expect(chartDimensions(10, 10, { top: 10, right: 10, bottom: 20, left: 30 }).innerWidth).toBe(
      0,
    );
  });
});

describe("ChartTooltip", () => {
  it("flips to the left in the right half of the chart", () => {
    const { container, rerender } = render(
      <ChartTooltip x={100} y={20} containerWidth={600}>
        A
      </ChartTooltip>,
    );
    expect(container.firstElementChild).not.toHaveClass("sw-chart-tooltip--flip");
    rerender(
      <ChartTooltip x={500} y={20} containerWidth={600}>
        A
      </ChartTooltip>,
    );
    expect(container.firstElementChild).toHaveClass("sw-chart-tooltip--flip");
  });
});

describe("geometry", () => {
  it("finds the nearest index", () => {
    expect(nearestIndex([], 3)).toBe(-1);
    expect(nearestIndex([0, 10, 20], 4)).toBe(0);
    expect(nearestIndex([0, 10, 20], 6)).toBe(1);
    expect(nearestIndex([0, 10, 20], 99)).toBe(2);
    expect(nearestIndex([0, 10, 20], -5)).toBe(0);
    expect(clamp(5, 0, 3)).toBe(3);
  });
});
