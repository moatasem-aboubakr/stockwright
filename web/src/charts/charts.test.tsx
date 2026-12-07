import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { scaleBand, scaleLinear } from "d3-scale";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import {
  AxisBottom,
  AxisLeft,
  ChartDataTable,
  ChartFrame,
  ChartPoint,
  ChartTooltip,
  KEYBOARD_HINT,
  Legend,
  chartDimensions,
  clamp,
  nearestIndex,
  useRovingPoints,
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

/** Two series of points: "a" at x = 0, 10, 20, 30 and "b" at x = 4, 26; a null value is not drawn. */
function PointsChart() {
  const values: { series: string; x: number; y: number | null }[] = [
    { series: "a", x: 0, y: 1 },
    { series: "a", x: 10, y: 2 },
    { series: "a", x: 20, y: null },
    { series: "a", x: 30, y: 4 },
    { series: "b", x: 4, y: 5 },
    { series: "b", x: 26, y: 6 },
  ];
  const [active, setActive] = useState<number | null>(null);
  const roving = useRovingPoints(values.flatMap((v, i) => (v.y === null ? [] : [i])));
  return (
    <>
      <button type="button">Before</button>
      <ChartFrame title="Points" description="Six points in two series." interactive>
        {() =>
          values.map((v, i) =>
            v.y === null ? null : (
              <ChartPoint
                key={i}
                x={v.x}
                y={v.y}
                mark="series-1"
                series={v.series}
                label={`${v.series} at ${v.x}`}
                active={active === i}
                tabStop={roving.isTabStop(i)}
                onFocus={() => roving.onPointFocus(i)}
                onActivate={() => setActive(i)}
              />
            ),
          )
        }
      </ChartFrame>
      <button type="button">After</button>
      <output>{active === null ? "none" : `active ${active}`}</output>
    </>
  );
}

describe("chart keyboard access", () => {
  it("is one tab stop, with the arrow keys, Home and End moving between points", async () => {
    render(<PointsChart />);
    const chart = screen.getByRole("group", { name: /Points/ });
    expect(chart).toHaveAccessibleDescription(KEYBOARD_HINT);
    const points = within(chart).getAllByRole("img");
    expect(points).toHaveLength(5);
    expect(points.filter((p) => p.getAttribute("tabindex") === "0")).toHaveLength(1);

    await userEvent.click(screen.getByRole("button", { name: "Before" }));
    await userEvent.tab();
    expect(screen.getByRole("img", { name: "a at 0" })).toHaveFocus();
    expect(screen.getByRole("status")).toHaveTextContent("active 0");

    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("img", { name: "a at 10" })).toHaveFocus();
    // The undrawn point is skipped.
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("img", { name: "a at 30" })).toHaveFocus();
    expect(screen.getByRole("status")).toHaveTextContent("active 3");
    // The end of a series is a wall, not a wrap into the next series.
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("img", { name: "a at 30" })).toHaveFocus();
    await userEvent.keyboard("{Home}");
    expect(screen.getByRole("img", { name: "a at 0" })).toHaveFocus();
    await userEvent.keyboard("{End}");
    expect(screen.getByRole("img", { name: "a at 30" })).toHaveFocus();

    // Down switches to the next series, at the nearest x; Up comes back.
    await userEvent.keyboard("{ArrowDown}");
    expect(screen.getByRole("img", { name: "b at 26" })).toHaveFocus();
    await userEvent.keyboard("{ArrowLeft}");
    expect(screen.getByRole("img", { name: "b at 4" })).toHaveFocus();
    await userEvent.keyboard("{ArrowUp}");
    expect(screen.getByRole("img", { name: "a at 0" })).toHaveFocus();

    // Tab leaves the chart in one step, and the tab stop remembers the last point visited.
    await userEvent.keyboard("{End}");
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "After" })).toHaveFocus();
    await userEvent.tab({ shift: true });
    expect(screen.getByRole("img", { name: "a at 30" })).toHaveFocus();
    expect(
      within(chart)
        .getAllByRole("img")
        .filter((p) => p.tabIndex === 0),
    ).toHaveLength(1);
  });
});
