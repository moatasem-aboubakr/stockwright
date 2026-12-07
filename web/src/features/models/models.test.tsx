import { focusManager } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ORG_A } from "../../test/fixtures";
import { apiError, json } from "../../test/mockApi";
import { renderApp } from "../../test/render";
import {
  BACKTEST_ID,
  MODEL_CANDIDATE,
  MODEL_CHAMPION,
  MODEL_OLD,
  PROPOSAL_ID,
  gateDecision,
  gatePreview as gatePreviewView,
  job,
  model,
  monitoringView,
  page,
  signedIn,
} from "../product/testing";
import { coverageLabel, describeCoverage } from "./charts/CoverageChart";
import { gatePreview, inferAlpha, modelMetrics } from "./gate";
import { cycleOutcome } from "./MonitoringPage";
import { productKeys } from "../product/keys";

const champion = model({
  id: MODEL_CHAMPION,
  family: "moving_average",
  stage: "champion",
  parent_id: MODEL_OLD,
  promoted_at: "2026-12-01T09:00:00Z",
});
const candidate = model();
const archived = model({ id: MODEL_OLD, family: "naive", stage: "archived", parent_id: null });

describe("gate preview", () => {
  it("compares with the champion and counts earlier looks against it", () => {
    const decisions = [
      gateDecision(),
      gateDecision({
        id: "d2",
        champion_id: MODEL_CHAMPION,
        challenger_id: "x",
        outcome: "keep",
        look: 1,
        alpha_k: 0.025,
      }),
      gateDecision({
        id: "d3",
        champion_id: MODEL_CHAMPION,
        challenger_id: "y",
        outcome: "insufficient_data",
        look: 2,
      }),
    ];
    const preview = gatePreview(candidate, [champion, candidate], decisions);
    expect(preview).toMatchObject({
      reference: "champion",
      stale: false,
      alreadyDecided: null,
      look: 2,
      promotable: true,
    });
    expect(preview.alpha).toBeCloseTo(0.05);
    expect(preview.alphaK).toBeCloseTo(0.0125);
  });

  it("uses the benchmark when there is no champion yet", () => {
    const first = model({ parent_id: null });
    const preview = gatePreview(first, [first], []);
    expect(preview).toMatchObject({
      reference: "benchmark",
      champion: null,
      stale: false,
      look: 1,
      alpha: null,
      alphaK: null,
    });
  });

  it("refuses stale evidence and repeat tests", () => {
    expect(gatePreview(model({ parent_id: MODEL_OLD }), [champion], []).promotable).toBe(false);
    const decided = gateDecision({
      challenger_id: MODEL_CANDIDATE,
      champion_id: MODEL_CHAMPION,
      outcome: "keep",
    });
    const preview = gatePreview(candidate, [champion, candidate], [decided]);
    expect(preview.alreadyDecided).toBe(decided);
    expect(preview.promotable).toBe(false);
    expect(gatePreview(model({ stage: "rejected" }), [champion], []).promotable).toBe(false);
  });

  it("reads model metrics defensively", () => {
    expect(modelMetrics(candidate)).toMatchObject({
      sql: 0.58,
      sqlLow: 0.52,
      sqlHigh: 0.64,
      backtestId: BACKTEST_ID,
    });
    expect(modelMetrics(model({ metrics: null }))).toMatchObject({
      sql: null,
      sqlLow: null,
      backtestId: null,
    });
    expect(inferAlpha([])).toBeNull();
  });
});

describe("monitoring text", () => {
  it("summarises coverage and each week", () => {
    const points = monitoringView().series[0]!.points;
    expect(describeCoverage(points)).toMatch(
      /In the latest week 43.0% of SKUs fell inside the 80% interval/,
    );
    expect(describeCoverage(points)).toMatch(/1 week was flagged as a coverage breach\./);
    expect(coverageLabel(points[3]!)).toMatch(/rolling 80% coverage 62.0%, coverage breach$/);
    expect(describeCoverage([])).toBe("No weeks scored yet.");
  });

  it("explains what a weekly cycle did", () => {
    expect(
      cycleOutcome({
        demand: { rows: 10 },
        scored_points: 4,
        monitoring: { checked: true, breach: true, rolled_back: true, coverage: 0.62 },
        forecast: { forecast_run_id: "run" },
        proposal_id: PROPOSAL_ID,
      }),
    ).toEqual([
      "Scored 4 model-weeks of earlier forecasts.",
      "Coverage breach detected; the champion was rolled back and owners and admins were e-mailed.",
      "New forecast created.",
    ]);
    expect(
      cycleOutcome({
        monitoring: { checked: true, breach: true, rolled_back: false, coverage: 0.55 },
        forecast: { forecast_run_id: "run" },
      }),
    ).toEqual([
      "Coverage breach detected. There is no previous champion to roll back to, so this model still drives forecasts and order proposals.",
      "New forecast created.",
    ]);
    expect(
      cycleOutcome({
        monitoring: { checked: false, reason: "no_champion" },
        forecast: { skipped: "no_champion" },
      }),
    ).toEqual(["Coverage not checked: no champion.", "No forecast: there is no champion."]);
    expect(cycleOutcome(null)).toEqual([]);
  });
});

function registryRoutes(
  promoteOutcome: "promote" | "keep" = "promote",
  previewOutcome: "promote" | "keep" | "insufficient_data" = promoteOutcome,
) {
  return {
    "GET /api/v1/orgs/:org/models": () => json(200, page([candidate, champion, archived])),
    "GET /api/v1/orgs/:org/gate-decisions": () => json(200, page([gateDecision()])),
    "GET /api/v1/orgs/:org/models/:id/gate-preview": () =>
      json(200, gatePreviewView(previewOutcome)),
    "POST /api/v1/orgs/:org/models/:id/promote": () =>
      json(200, {
        decision: gateDecision({
          id: "new",
          champion_id: MODEL_CHAMPION,
          challenger_id: MODEL_CANDIDATE,
          outcome: promoteOutcome,
          p_value: promoteOutcome === "promote" ? 0.004 : 0.2,
          statistic: 0.05,
          ci_low: 0.01,
          ci_high: 0.09,
        }),
        model: { ...candidate, stage: promoteOutcome === "promote" ? "champion" : "rejected" },
      }),
    "POST /api/v1/orgs/:org/models/:id/rollback": () =>
      json(200, {
        restored: { ...archived, stage: "champion" },
        rolled_back: { ...champion, stage: "rejected" },
      }),
  };
}

describe("model registry", () => {
  it("shows what the gate would decide before anything is recorded, then promotes", async () => {
    const server = signedIn("admin", registryRoutes());
    renderApp(`/orgs/${ORG_A}/models`);
    expect(await screen.findByRole("heading", { name: "Champion" })).toBeInTheDocument();
    expect(await screen.findByText("Version a2000000")).toBeInTheDocument();
    const decisions = screen.getByRole("table", { name: "Gate decisions, newest first" });
    expect(within(decisions).getByText("0.001 vs 0.0250")).toBeInTheDocument();
    expect(await within(decisions).findByText("Lee Chen")).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: /Promote… Exponential smoothing \(ETS\)/ }),
    );
    const dialog = screen.getByRole("dialog", { name: /^Promote Exponential smoothing/ });
    expect(dialog).toHaveTextContent("the current champion, Moving average · a2000000");
    expect(within(dialog).getByRole("link", { name: "report" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/evidence/${BACKTEST_ID}`,
    );
    // The preview: the server's test result, before the admin confirms anything.
    const preview = await within(dialog).findByRole("region", {
      name: "What the gate would decide now",
    });
    expect(within(preview).getByText("Would promote")).toBeInTheDocument();
    expect(preview).toHaveTextContent("0.004, below the threshold 0.0250 (look 1)");
    expect(preview).toHaveTextContent("0.0100 to 0.0900");
    expect(preview).toHaveTextContent("Tested on 12 held-out origins");
    expect(preview).toHaveTextContent("This preview records nothing");
    expect(server.calls("GET /api/v1/orgs/:org/models/:id/gate-preview")[0]?.path).toBe(
      `/api/v1/orgs/${ORG_A}/models/${MODEL_CANDIDATE}/gate-preview`,
    );
    expect(server.calls("POST /api/v1/orgs/:org/models/:id/promote")).toHaveLength(0);

    await userEvent.click(within(dialog).getByRole("button", { name: "Promote to champion" }));
    const result = await screen.findByRole("dialog", {
      name: "Exponential smoothing (ETS) is now champion",
    });
    expect(result).toHaveTextContent("0.004, below the threshold 0.0250 (look 1)");
    expect(result).toHaveTextContent("0.0100 to 0.0900");
    expect(server.calls("POST /api/v1/orgs/:org/models/:id/promote")[0]?.path).toBe(
      `/api/v1/orgs/${ORG_A}/models/${MODEL_CANDIDATE}/promote`,
    );
    // Refreshing the registry after the decision doesn't re-run the preview.
    expect(server.calls("GET /api/v1/orgs/:org/models/:id/gate-preview")).toHaveLength(1);
    // The result replaces the confirmation in the same dialog: focus moves to Done rather than falling
    // to <body>, so Escape still reaches the dialog.
    expect(within(result).getByRole("button", { name: "Done" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("says plainly when the candidate's error is higher than the benchmark's", async () => {
    const losing = model({
      metrics: { ...candidate.metrics, relative_skill: -0.12, skill_vs_benchmark: -0.07 },
    });
    signedIn("admin", {
      ...registryRoutes(),
      "GET /api/v1/orgs/:org/models": () => json(200, page([losing, champion, archived])),
    });
    renderApp(`/orgs/${ORG_A}/models`);
    const row = (await screen.findByRole("button", { name: /Promote…/ })).closest("tr");
    expect(row).not.toBeNull();
    expect(row).toHaveTextContent("12.0% higher error");
    await userEvent.click(screen.getByRole("button", { name: /Promote…/ }));
    const dialog = screen.getByRole("dialog", { name: /^Promote/ });
    expect(dialog).toHaveTextContent("12.0% higher error than the benchmark.");
    expect(dialog).not.toHaveTextContent("better than the benchmark");
  });

  it("warns before recording a decision the gate would not pass", async () => {
    const server = signedIn("admin", registryRoutes("keep"));
    renderApp(`/orgs/${ORG_A}/models`);
    await userEvent.click(await screen.findByRole("button", { name: /Promote…/ }));
    const dialog = screen.getByRole("dialog", { name: /^Promote/ });
    expect(await within(dialog).findByText("Would keep the champion")).toBeInTheDocument();
    expect(dialog).toHaveTextContent("so the gate would keep the champion");
    expect(dialog).toHaveTextContent("Recording this decision rejects the candidate for good");
    expect(server.calls("POST /api/v1/orgs/:org/models/:id/promote")).toHaveLength(0);
    await userEvent.click(within(dialog).getByRole("button", { name: "Record the decision" }));
    const result = await screen.findByRole("dialog", { name: "The champion stays" });
    expect(result).toHaveTextContent("not below the threshold");
    expect(result).toHaveTextContent("The candidate is now rejected.");
  });

  it("doesn't offer to record a test there is too little data for", async () => {
    signedIn("admin", registryRoutes("promote", "insufficient_data"));
    renderApp(`/orgs/${ORG_A}/models`);
    await userEvent.click(await screen.findByRole("button", { name: /Promote…/ }));
    const dialog = screen.getByRole("dialog", { name: /^Promote/ });
    expect(await within(dialog).findByText("Not enough data to test")).toBeInTheDocument();
    expect(dialog).toHaveTextContent("There are too few scored weeks to test.");
    expect(within(dialog).getByRole("button", { name: "Promote to champion" })).toBeDisabled();
  });

  it("shows the server's refusal from the preview and blocks promotion", async () => {
    signedIn("admin", {
      ...registryRoutes(),
      "GET /api/v1/orgs/:org/models/:id/gate-preview": () =>
        apiError(
          409,
          "stale_evidence",
          "This candidate was evaluated against a different champion; run a new backtest.",
        ),
    });
    renderApp(`/orgs/${ORG_A}/models`);
    await userEvent.click(await screen.findByRole("button", { name: /Promote…/ }));
    const dialog = screen.getByRole("dialog", { name: /^Promote/ });
    expect(await within(dialog).findByText("This candidate can't be promoted")).toBeInTheDocument();
    expect(dialog).toHaveTextContent("evaluated against a different champion");
    expect(within(dialog).getByRole("button", { name: "Promote to champion" })).toBeDisabled();
  });

  it("explains a refusal that arrives after a preview was shown", async () => {
    // The preview is refetched (for example when the window regains focus); meanwhile another admin
    // promoted a different model, so the server now refuses. The dialog must say why the button is off
    // rather than keep showing the earlier "Would promote".
    let refuse = false;
    const server = signedIn("admin", {
      ...registryRoutes(),
      "GET /api/v1/orgs/:org/models/:id/gate-preview": () =>
        refuse
          ? apiError(
              409,
              "stale_evidence",
              "This candidate was evaluated against a different champion; run a new backtest.",
            )
          : json(200, gatePreviewView("promote")),
    });
    renderApp(`/orgs/${ORG_A}/models`);
    await userEvent.click(await screen.findByRole("button", { name: /Promote…/ }));
    const dialog = screen.getByRole("dialog", { name: /^Promote/ });
    expect(await within(dialog).findByText("Would promote")).toBeInTheDocument();
    refuse = true;
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    expect(await within(dialog).findByText("This candidate can't be promoted")).toBeInTheDocument();
    focusManager.setFocused(undefined);
    expect(server.calls("GET /api/v1/orgs/:org/models/:id/gate-preview")).toHaveLength(2);
    expect(within(dialog).queryByText("Would promote")).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Promote to champion" })).toBeDisabled();
  });

  it("still lets an admin run the gate when the preview fails", async () => {
    const server = signedIn("admin", {
      ...registryRoutes(),
      "GET /api/v1/orgs/:org/models/:id/gate-preview": () =>
        apiError(500, "internal_server_error", "Something went wrong."),
    });
    renderApp(`/orgs/${ORG_A}/models`);
    await userEvent.click(await screen.findByRole("button", { name: /Promote…/ }));
    const dialog = screen.getByRole("dialog", { name: /^Promote/ });
    expect(await within(dialog).findByText("The preview couldn't be loaded")).toBeInTheDocument();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Run gate and promote if it passes" }),
    );
    expect(
      await screen.findByRole("dialog", { name: "Exponential smoothing (ETS) is now champion" }),
    ).toBeInTheDocument();
    expect(server.calls("POST /api/v1/orgs/:org/models/:id/promote")).toHaveLength(1);
  });

  it("won't run the gate on stale evidence", async () => {
    signedIn("owner", {
      ...registryRoutes(),
      "GET /api/v1/orgs/:org/models": () =>
        json(200, page([model({ parent_id: MODEL_OLD }), champion])),
    });
    renderApp(`/orgs/${ORG_A}/models`);
    await userEvent.click(await screen.findByRole("button", { name: /Promote…/ }));
    expect(screen.getByText("This evidence is out of date")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Promote to champion" })).toBeDisabled();
  });

  it("rolls the champion back after confirmation", async () => {
    const server = signedIn("admin", registryRoutes());
    renderApp(`/orgs/${ORG_A}/models`);
    await userEvent.click(await screen.findByRole("button", { name: "Roll back" }));
    const dialog = screen.getByRole("alertdialog", { name: "Roll back the champion?" });
    // The API marks the rolled-back champion rejected (it can't come back), unlike a champion
    // replaced by promotion, which is archived and restorable.
    expect(dialog).toHaveTextContent(
      "Naive (last week) · a2000000 becomes champion again and the next forecast uses it. Moving average · a2000000 is marked rejected: it can't be promoted or restored afterwards.",
    );
    await userEvent.click(within(dialog).getByRole("button", { name: "Roll back" }));
    expect(await screen.findByText("Champion rolled back")).toBeInTheDocument();
    expect(server.calls("POST /api/v1/orgs/:org/models/:id/rollback")[0]?.path).toBe(
      `/api/v1/orgs/${ORG_A}/models/${MODEL_CHAMPION}/rollback`,
    );
  });

  it.each(["rollback", "promotion"] as const)(
    "marks cached monitoring stale after a %s, so it never shows the old champion",
    async (action) => {
      signedIn("admin", {
        ...registryRoutes(),
        "GET /api/v1/orgs/:org/monitoring": () => json(200, monitoringView()),
      });
      const { router, client } = renderApp(`/orgs/${ORG_A}/models/monitoring`);
      expect(await screen.findByRole("heading", { name: "Monitoring" })).toBeInTheDocument();
      await waitFor(() =>
        expect(client.getQueryState(productKeys.monitoring(ORG_A, null))?.status).toBe("success"),
      );
      await router.navigate(`/orgs/${ORG_A}/models`);
      if (action === "rollback") {
        await userEvent.click(await screen.findByRole("button", { name: "Roll back" }));
        await userEvent.click(
          within(screen.getByRole("alertdialog")).getByRole("button", { name: "Roll back" }),
        );
        expect(await screen.findByText("Champion rolled back")).toBeInTheDocument();
      } else {
        await userEvent.click(await screen.findByRole("button", { name: /Promote…/ }));
        // Confirm only once the preview is in (the button waits for it).
        await screen.findByText("Would promote");
        await userEvent.click(screen.getByRole("button", { name: "Promote to champion" }));
        await screen.findByRole("dialog", { name: /is now champion/ });
      }
      await waitFor(() =>
        expect(client.getQueryState(productKeys.monitoring(ORG_A, null))?.isInvalidated).toBe(true),
      );
    },
  );

  it("is read-only for analysts", async () => {
    signedIn("analyst", registryRoutes());
    renderApp(`/orgs/${ORG_A}/models`);
    expect(
      await screen.findByText("Admins and above can promote or roll back models."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Promote…/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Roll back" })).not.toBeInTheDocument();
  });
});

describe("monitoring", () => {
  it("shows the breach state, coverage over time with breach markers, and events", async () => {
    signedIn("viewer", { "GET /api/v1/orgs/:org/monitoring": () => json(200, monitoringView()) });
    renderApp(`/orgs/${ORG_A}/models/monitoring`);
    expect(await screen.findByText("Breach", { selector: ".sw-badge" })).toBeInTheDocument();
    expect(screen.getByText("104 of 168 SKU-weeks")).toBeInTheDocument();
    expect(screen.getByText("Breach if below 80%")).toBeInTheDocument();
    const chart = screen.getByRole("group", {
      name: /Interval coverage by week: Moving average \(Champion\)/,
    });
    const points = within(chart).getAllByRole("img");
    expect(points).toHaveLength(4);
    expect(points[3]).toHaveAccessibleName(/coverage breach$/);
    // Weekly points: one tab stop, End reaches the latest week.
    expect(points.filter((p) => p.getAttribute("tabindex") === "0")).toEqual([points[0]]);
    points[0]!.focus();
    await userEvent.keyboard("{End}");
    expect(points[3]).toHaveFocus();
    expect(chart.querySelectorAll(".sw-mark-fill--breach")).toHaveLength(1);
    expect(screen.getByText("Coverage breach")).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Coverage breaches" })).toBeInTheDocument();
    expect(screen.getByText("Champion rolled back")).toBeInTheDocument();
    expect(screen.getByText("after a coverage breach")).toBeInTheDocument();
    expect(screen.getByText("Analysts and above can run the weekly cycle.")).toBeInTheDocument();
  });

  it("reads an event's reason from its own field, with or without the deprecated details", async () => {
    const view = monitoringView();
    const event = view.events[0]!;
    signedIn("viewer", {
      "GET /api/v1/orgs/:org/monitoring": () =>
        json(200, { ...view, events: [{ ...event, details: {} }] }),
    });
    renderApp(`/orgs/${ORG_A}/models/monitoring`);
    expect(await screen.findByText("after a coverage breach")).toBeInTheDocument();
  });

  it("runs the weekly cycle and reports what it did", async () => {
    const server = signedIn("analyst", {
      "GET /api/v1/orgs/:org/monitoring": () =>
        json(200, monitoringView({ current: null, series: [], breaches: [], events: [] })),
      "POST /api/v1/orgs/:org/cycles": () => json(202, job({ kind: "weekly_cycle" })),
      "GET /api/v1/orgs/:org/jobs/:job": () =>
        json(
          200,
          job({
            kind: "weekly_cycle",
            status: "succeeded",
            finished_at: "2026-12-07T09:30:00Z",
            result: {
              scored_points: 2,
              monitoring: { checked: true, breach: false, coverage: 0.81 },
              forecast: { forecast_run_id: "run" },
              proposal_id: PROPOSAL_ID,
            },
          }),
        ),
    });
    renderApp(`/orgs/${ORG_A}/models/monitoring`);
    expect(await screen.findByText("No weeks scored yet")).toBeInTheDocument();
    expect(
      screen.getByText(/The rule needs 4 scored weeks and 30 SKU-weeks before it can fire/),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run weekly cycle" }));
    expect(await screen.findByText("What the cycle did")).toBeInTheDocument();
    expect(
      screen.getByText("Coverage check passed (81.0% of SKU-weeks inside the 80% interval)."),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the drafted proposal" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/orders/${PROPOSAL_ID}`,
    );
    expect(server.calls("POST /api/v1/orgs/:org/cycles")).toHaveLength(1);
  });
});
