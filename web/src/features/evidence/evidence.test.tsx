import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ORG_A } from "../../test/fixtures";
import { apiError, json } from "../../test/mockApi";
import { renderApp } from "../../test/render";
import {
  BACKTEST_ID,
  JOB_ID,
  backtestSummary,
  backtestView,
  catalogItem,
  job,
  page,
  quantiles,
  signedIn,
} from "../product/testing";
import type { BacktestSummary, DecisionSummary } from "../product/types";
import { frontierPoints, pointLabel } from "./charts/FrontierChart";
import { buildCaveats, fillStatement, inventoryStatement } from "./statements";

function decision(): DecisionSummary {
  const d = backtestSummary().decision;
  if (!d) throw new Error("fixture has a decision");
  return d;
}

function withDecision(change: (d: DecisionSummary) => DecisionSummary): BacktestSummary {
  return backtestSummary({ decision: change(decision()) });
}

describe("headline statements", () => {
  it("compares fill rate at matched stock, with the interval in plain language", () => {
    const fill = fillStatement(decision());
    expect(fill?.text).toBe(
      "At the same average stock as your 4-week rule (12.5 units on hand per SKU on average), Stockwright's policy would have filled 96.1% of demand, against 92.3% for the rule: +3.8 points.",
    );
    expect(fill?.confidence).toBe(
      "With 95% confidence the difference in fill rate is between +1.2 points and +6.0 points, so the improvement is unlikely to be chance.",
    );
  });

  it("states the stock needed for the rule's fill rate", () => {
    const stock = inventoryStatement(decision());
    expect(stock?.text).toBe(
      "To fill as much demand as your 4-week rule (92.3%), the policy needed 10.2 units on hand per SKU on average instead of 12.5 (−18%).",
    );
    expect(stock?.confidence).toMatch(
      /between −3.4 units and −1.1 units, so the improvement is unlikely to be chance/,
    );
  });

  it("says nothing when the rule is outside the policy's range", () => {
    const d = decision();
    expect(
      fillStatement({
        ...d,
        fill_rate_at_matched_inventory: { ...d.fill_rate_at_matched_inventory, policy: null },
      }),
    ).toBeNull();
  });
});

describe("caveats", () => {
  it("are generated from the summary, without repeating server notes", () => {
    const ids = buildCaveats(backtestSummary()).map((c) => c.id);
    expect(ids).toEqual([
      "selection",
      "simulated",
      "excluded",
      "simulated_costs",
      "default_lead_times",
      "unavailable_chronos2",
    ]);
    const text = buildCaveats(backtestSummary()).map((c) => c.text);
    expect(text).toContain(
      "3 SKUs were left out of the backtest (2 too little history, 1 too few weeks with sales).",
    );
    expect(text).toContain("Chronos-2 didn't run: no model weights are configured.");
  });

  it("flag small samples, wide or inconclusive intervals and miscalibration", () => {
    const summary = withDecision((d) => ({
      ...d,
      fill_rate_at_matched_inventory: {
        ...d.fill_rate_at_matched_inventory,
        difference: { estimate: 0.02, ci_low: -0.05, ci_high: 0.09, confidence: 0.95 },
      },
    }));
    const caveats = buildCaveats({
      ...summary,
      data: { ...summary.data, skus: 12 },
      headline: {
        ...summary.headline,
        coverage_80: { estimate: 0.7, ci_low: 0.66, ci_high: 0.74, confidence: 0.95 },
        relative_skill: -0.02,
      },
    });
    const ids = caveats.map((c) => c.id);
    expect(ids).toEqual(
      expect.arrayContaining([
        "small_sample",
        "wide_fill",
        "no_clear_gain",
        "coverage_80",
        "no_skill",
      ]),
    );
    expect(caveats.find((c) => c.id === "coverage_80")?.text).toMatch(
      /covered 70.0% of actual weeks, less than they should/,
    );
    expect(caveats.find((c) => c.id === "wide_fill")?.text).toMatch(/spans 14.0 points/);
  });

  it("explain a skipped replay and a rule outside the policy's range", () => {
    expect(buildCaveats(backtestSummary({ decision: null })).map((c) => c.id)).toContain(
      "no_decision",
    );
    const outside = withDecision((d) => ({
      ...d,
      fill_rate_at_matched_inventory: {
        policy: null,
        rule: null,
        difference: { estimate: null, ci_low: null, ci_high: null, confidence: 0.95 },
      },
    }));
    expect(buildCaveats(outside).find((c) => c.id === "no_match")?.text).toMatch(
      /^Your 4-week rule keeps stock outside the range/,
    );
  });
});

describe("frontier points", () => {
  it("marks the current settings and sorts each series by stock", () => {
    const points = frontierPoints(decision());
    expect(points.filter((p) => p.current).map((p) => [p.series, p.parameter])).toEqual([
      ["policy", 0.95],
      ["rule", 4],
    ]);
    expect(points.filter((p) => p.series === "rule").map((p) => p.onHand)).toEqual([7, 12.5, 18]);
    expect(pointLabel(points[1]!)).toBe(
      "Stockwright policy, 95% service target (current setting): 95.0% fill rate with 10.2 units on hand per SKU",
    );
  });

  it("drops points without both coordinates", () => {
    const d = decision();
    const points = frontierPoints({
      ...d,
      policy_frontier: [
        ...d.policy_frontier,
        { parameter: 0.5, average_on_hand: null, fill_rate: 0.5, efficient: false },
      ],
    });
    expect(points).toHaveLength(6);
  });
});

describe("evidence page", () => {
  it("runs a backtest, follows its job and opens the report", async () => {
    let done = false;
    const server = signedIn("analyst", {
      "GET /api/v1/orgs/:org/backtests": () => json(200, page(done ? [backtestView()] : [])),
      "POST /api/v1/orgs/:org/backtests": () =>
        json(
          202,
          backtestView({ status: "queued", summary: null, headline: null, finished_at: null }),
        ),
      "GET /api/v1/orgs/:org/jobs/:job": () => {
        done = true;
        return json(200, job({ status: "succeeded", finished_at: "2026-12-07T09:04:00Z" }));
      },
      "GET /api/v1/orgs/:org/backtests/:id": () => json(200, backtestView()),
      "GET /api/v1/orgs/:org/catalog": () => json(200, page([catalogItem()])),
    });
    const { router } = renderApp(`/orgs/${ORG_A}/evidence`);
    expect(await screen.findByText("No report yet")).toBeInTheDocument();
    await userEvent.click(screen.getByText(/Choose models/));
    await userEvent.click(screen.getByRole("checkbox", { name: "LightGBM quantile" }));
    await userEvent.click(screen.getByRole("button", { name: "Run backtest" }));

    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/orgs/${ORG_A}/evidence/${BACKTEST_ID}`),
    );
    expect(server.calls("POST /api/v1/orgs/:org/backtests")[0]?.body).toEqual({
      families: ["naive", "seasonal_naive", "moving_average", "croston_sba", "tsb", "ets"],
    });
    expect(server.calls("GET /api/v1/orgs/:org/jobs/:job")[0]?.path).toBe(
      `/api/v1/orgs/${ORG_A}/jobs/${JOB_ID}`,
    );
    expect(
      await screen.findByRole("heading", { level: 1, name: "Backtest report" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Stockwright against your 4-week rule" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Stockwright's policy would have filled 96.1% of demand, against 92.3%/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/With 95% confidence the difference in fill rate is between/),
    ).toBeInTheDocument();
    expect(screen.getByText("Backtest finished")).toBeInTheDocument();
  });

  it("explains when there isn't enough history", async () => {
    signedIn("analyst", {
      "GET /api/v1/orgs/:org/backtests": () => json(200, page([])),
      "POST /api/v1/orgs/:org/backtests": () =>
        apiError(
          409,
          "insufficient_history",
          "A backtest needs at least 37 weeks of order history.",
          {
            required_weeks: 37,
            available_weeks: 20,
          },
        ),
    });
    renderApp(`/orgs/${ORG_A}/evidence`);
    await userEvent.click(await screen.findByRole("button", { name: "Run backtest" }));
    expect(await screen.findByText("Not enough history yet")).toBeInTheDocument();
    expect(
      screen.getByText(/needs at least 37 weeks of order history; you have/),
    ).toHaveTextContent("you have 20");
    expect(screen.getByRole("link", { name: "Upload more orders" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/data`,
    );
  });

  it("explains plan limits", async () => {
    signedIn("analyst", {
      "GET /api/v1/orgs/:org/backtests": () => json(200, page([])),
      "POST /api/v1/orgs/:org/backtests": () =>
        apiError(403, "plan_limit_exceeded", "Your plan allows 10 backtests per month.", {
          entitlement: "backtests_per_month",
          limit: 10,
          current: 10,
          requested: 1,
        }),
    });
    renderApp(`/orgs/${ORG_A}/evidence`);
    await userEvent.click(await screen.findByRole("button", { name: "Run backtest" }));
    expect(await screen.findByText("Plan limit reached")).toBeInTheDocument();
  });

  it("shows viewers the latest report with every section and no run controls", async () => {
    signedIn("viewer", {
      "GET /api/v1/orgs/:org/backtests": () =>
        json(
          200,
          page([
            backtestView({
              id: "older",
              status: "failed",
              summary: null,
              headline: null,
              error: "worker crashed",
            }),
            backtestView(),
          ]),
        ),
      "GET /api/v1/orgs/:org/backtests/:id": () => json(200, backtestView()),
      "GET /api/v1/orgs/:org/catalog": () => json(200, page([catalogItem()])),
    });
    renderApp(`/orgs/${ORG_A}/evidence`);
    expect(await screen.findByText("Analysts and above can run backtests.")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Latest report" })).toBeInTheDocument();
    for (const heading of [
      "Before you rely on this",
      "Forecast accuracy",
      "Service-level frontier",
      "Models compared",
      "By demand class",
      "Look at one SKU",
      "How this was tested",
    ]) {
      expect(await screen.findByRole("heading", { name: heading })).toBeInTheDocument();
    }
    const models = screen.getByRole("table", { name: "Accuracy and calibration by model" });
    expect(within(models).getAllByRole("row")).toHaveLength(3);
    expect(within(models).getByText("Best")).toBeInTheDocument();
    expect(within(models).getByText("CI 0.550 to 0.680")).toBeInTheDocument();
    expect(screen.getByText("worker crashed")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "MUG-BLUE" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/evidence/${BACKTEST_ID}/skus/MUG-BLUE`,
    );

    // The frontier is keyboard-explorable: each point is focusable and shows its values.
    const chart = screen.getByRole("group", { name: /Fill rate against stock held/ });
    const points = within(chart).getAllByRole("img");
    expect(points).toHaveLength(6);
    points[4]!.focus();
    expect(points[4]).toHaveAccessibleName(
      "Your N-weeks rule, N = 4 weeks (current setting): 92.3% fill rate with 12.5 units on hand per SKU",
    );
    expect(await screen.findByText("N = 4 weeks")).toBeInTheDocument();
  });

  it("drills into one SKU", async () => {
    const forecasts = ["2026-06-15", "2026-06-22"].map((week, i) => ({
      origin: week,
      h: 1,
      week,
      y: [9, 14][i] ?? null,
      quantiles: quantiles(10, 2, [0.025, 0.1, 0.5, 0.9, 0.975]),
    }));
    signedIn("viewer", {
      "GET /api/v1/orgs/:org/backtests/:id": () => json(200, backtestView()),
      "GET /api/v1/orgs/:org/backtests/:id/skus/:sku": () =>
        json(200, {
          backtest_id: BACKTEST_ID,
          sku: "MUG-BLUE",
          cls: "smooth",
          metrics: [
            { model: "moving_average", sql: 0.5, coverage_80: 0.82, coverage_95: 0.95, n: 16 },
            { model: "seasonal_naive", sql: 0.7, coverage_80: 0.75, coverage_95: 0.9, n: 16 },
          ],
          forecasts: { moving_average: forecasts, seasonal_naive: forecasts },
          decision: {
            policy_fill_rate: 0.97,
            policy_average_on_hand: 9,
            policy_stockout_weeks: 1,
            policy_service_level: 0.95,
            rule_cover_weeks: 4,
            rule_fill_rate: 0.9,
            rule_average_on_hand: 12,
            rule_stockout_weeks: 3,
            lead_time_mean_weeks: 2,
            cost_source: "simulated",
          },
        }),
    });
    renderApp(`/orgs/${ORG_A}/evidence/${BACKTEST_ID}/skus/MUG-BLUE`);
    expect(await screen.findByRole("heading", { level: 1, name: "MUG-BLUE" })).toBeInTheDocument();
    expect(screen.getByLabelText("Model")).toHaveValue("moving_average");
    expect(screen.getByRole("group", { name: /Moving average, 1 week ahead/ })).toBeInTheDocument();
    expect(screen.getByText("97.0% with Stockwright, 90.0% with your rule")).toBeInTheDocument();
    expect(screen.getByText("Simulated (60% of recent price)")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Model"), "seasonal_naive");
    expect(
      screen.getByRole("group", { name: /Seasonal naive \(same week last year\), 1 week ahead/ }),
    ).toBeInTheDocument();
  });

  it("shows a missing SKU as an error", async () => {
    signedIn("viewer", {
      "GET /api/v1/orgs/:org/backtests/:id": () => json(200, backtestView()),
      "GET /api/v1/orgs/:org/backtests/:id/skus/:sku": () =>
        apiError(404, "sku_not_found", "Sku not found."),
    });
    renderApp(`/orgs/${ORG_A}/evidence/${BACKTEST_ID}/skus/NOPE`);
    expect(await screen.findByText("NOPE isn't in this backtest")).toBeInTheDocument();
  });
});
