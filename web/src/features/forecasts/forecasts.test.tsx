import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ORG_A } from "../../test/fixtures";
import { apiError, json } from "../../test/mockApi";
import { renderApp } from "../../test/render";
import {
  RUN_ID,
  fanChart,
  job,
  latestForecast,
  monitoringView,
  quantiles,
  signedIn,
} from "../product/testing";
import { formatWeek } from "../../charts";
import { describeFan, fanPointLabel, fanRows } from "./charts/FanChart";

describe("fan chart data", () => {
  const forecast = [
    { week: "2026-12-14", quantiles: quantiles(10, 2) },
    { week: "2026-12-07", quantiles: quantiles(8, 2) },
  ];

  it("sorts weeks, reads the median and the bands the quantiles support", () => {
    const rows = fanRows(forecast, [0.5, 0.8, 0.95], [{ week: "2026-12-07", value: 9 }]);
    expect(rows.map((r) => r.week)).toEqual(["2026-12-07", "2026-12-14"]);
    expect(rows[0]?.median).toBe(8);
    expect(rows[0]?.actual).toBe(9);
    expect(rows[1]?.actual).toBeNull();
    expect(rows[0]?.bands.map((b) => [b.level, b.interpolated])).toEqual([
      [0.95, false],
      [0.8, false],
      [0.5, true],
    ]);
    expect(rows[0]?.bands[1]).toMatchObject({ lower: 4.8, upper: 11.2 });
  });

  it("describes the forecast and each point in words", () => {
    const rows = fanRows(forecast, [0.8], []);
    expect(describeFan(rows, [])).toBe(
      `Forecast for 2 weeks, from the week of ${formatWeek("2026-12-07")} to the week of ${formatWeek("2026-12-14")}. Median 8 units in the first week. In the first week, demand should fall between 4.8 and 11.2 units with 80% probability.`,
    );
    expect(fanPointLabel(rows[0]!)).toBe(
      `Week of ${formatWeek("2026-12-07")}: median 8 units, 80% interval 4.8 to 11.2`,
    );
    expect(describeFan([], [])).toBe("No forecast values.");
  });
});

describe("forecasts page", () => {
  it("lists the latest run by SKU and links each to its fan chart", async () => {
    const server = signedIn("viewer", {
      "GET /api/v1/orgs/:org/forecasts/latest": () => json(200, latestForecast()),
    });
    renderApp(`/orgs/${ORG_A}/forecasts?q=mug`);
    const table = await screen.findByRole("table", { name: "Forecasts matching “mug”" });
    expect(within(table).getByRole("link", { name: "MUG-BLUE" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/forecasts/runs/${RUN_ID}/skus/MUG-BLUE`,
    );
    expect(within(table).getByText("6 to 17")).toBeInTheDocument();
    expect(screen.getByText("Moving average")).toBeInTheDocument();
    expect(server.calls("GET /api/v1/orgs/:org/forecasts/latest")[0]?.search).toContain("q=mug");
    expect(screen.queryByRole("button", { name: "Run forecast" })).not.toBeInTheDocument();
  });

  it("warns while the champion fails its coverage check, and only then", async () => {
    signedIn("viewer", {
      "GET /api/v1/orgs/:org/forecasts/latest": () => json(200, latestForecast()),
      "GET /api/v1/orgs/:org/monitoring": () => json(200, monitoringView()),
    });
    renderApp(`/orgs/${ORG_A}/forecasts`);
    const notice = await screen.findByText("The champion is failing its coverage check");
    const alert = notice.closest(".sw-alert");
    expect(alert).toHaveTextContent("62.0% of actual sales (104 of 168 SKU-weeks)");
    expect(alert).toHaveTextContent("first champion does not have");
    expect(
      within(alert as HTMLElement).getByRole("link", { name: "See monitoring" }),
    ).toHaveAttribute("href", `/orgs/${ORG_A}/models/monitoring`);
  });

  it("shows no coverage warning while the champion is within limits", async () => {
    const healthy = monitoringView();
    signedIn("viewer", {
      "GET /api/v1/orgs/:org/forecasts/latest": () => json(200, latestForecast()),
      "GET /api/v1/orgs/:org/monitoring": () =>
        json(200, {
          ...healthy,
          current: healthy.current && { ...healthy.current, breach: false },
        }),
    });
    renderApp(`/orgs/${ORG_A}/forecasts`);
    expect(await screen.findByRole("table")).toBeInTheDocument();
    expect(
      screen.queryByText("The champion is failing its coverage check"),
    ).not.toBeInTheDocument();
  });

  it("explains what to do when there is no forecast or champion", async () => {
    signedIn("analyst", {
      "GET /api/v1/orgs/:org/forecasts/latest": () =>
        apiError(404, "forecast_run_not_found", "Forecast run not found."),
      "POST /api/v1/orgs/:org/forecasts": () =>
        apiError(409, "no_champion", "Promote a model to champion before forecasting."),
    });
    renderApp(`/orgs/${ORG_A}/forecasts`);
    expect(await screen.findByText("No forecast yet")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run forecast" }));
    expect(await screen.findByText("No champion model yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to models" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/models`,
    );
  });

  it("runs a forecast and refreshes when the job is done", async () => {
    let finished = false;
    const server = signedIn("analyst", {
      "GET /api/v1/orgs/:org/forecasts/latest": () =>
        finished
          ? json(200, latestForecast())
          : apiError(404, "forecast_run_not_found", "Forecast run not found."),
      "POST /api/v1/orgs/:org/forecasts": () => json(202, job({ kind: "forecast" })),
      "GET /api/v1/orgs/:org/jobs/:job": () => {
        finished = true;
        return json(200, job({ kind: "forecast", status: "succeeded" }));
      },
    });
    renderApp(`/orgs/${ORG_A}/forecasts`);
    await userEvent.click(await screen.findByRole("button", { name: "Run forecast" }));
    expect(await screen.findByText("Forecast ready")).toBeInTheDocument();
    expect(await screen.findByRole("table", { name: "Forecasts by SKU" })).toBeInTheDocument();
    await waitFor(() =>
      expect(server.calls("GET /api/v1/orgs/:org/forecasts/latest").length).toBeGreaterThan(1),
    );
  });

  it("draws the fan chart with focusable forecast points and a data table", async () => {
    signedIn("viewer", {
      "GET /api/v1/orgs/:org/forecasts/:run/skus/:sku": () => json(200, fanChart()),
    });
    renderApp(`/orgs/${ORG_A}/forecasts/runs/${RUN_ID}/skus/MUG-BLUE`);
    const chart = await screen.findByRole("group", { name: /Weekly demand forecast for MUG-BLUE/ });
    expect(
      screen.getByText("The 50% band is interpolated between neighbouring forecast quantiles.", {
        exact: false,
      }),
    ).toBeInTheDocument();
    const legend = document.querySelector(".sw-legend");
    expect([...(legend?.querySelectorAll("li") ?? [])].map((li) => li.textContent)).toEqual([
      "Actual units sold",
      "Median forecast",
      "95% interval",
      "80% interval",
      "50% interval",
    ]);
    const points = within(chart).getAllByRole("img");
    expect(points).toHaveLength(3);
    // One tab stop for the whole chart; the arrow keys, Home and End move between weeks.
    expect(points.map((p) => p.getAttribute("tabindex"))).toEqual(["0", "-1", "-1"]);
    points[0]!.focus();
    expect(points[0]).toHaveAccessibleName(
      new RegExp(`^Week of ${formatWeek("2026-12-07")}: median 11 units, 50% interval`),
    );
    expect(await screen.findByText("Median")).toBeInTheDocument();
    await userEvent.keyboard("{End}");
    expect(points[2]).toHaveFocus();
    await userEvent.keyboard("{ArrowLeft}");
    expect(points[1]).toHaveFocus();
    await userEvent.keyboard("{Home}");
    expect(points[0]).toHaveFocus();

    await userEvent.click(screen.getByText("Show the data as a table"));
    const table = screen.getByRole("table", {
      name: "Weekly demand forecast for MUG-BLUE: forecast values",
    });
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(["Week of", "Median", "50% interval", "80% interval", "95% interval"]);
  });
});
