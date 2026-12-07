import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ORG_A, ORG_B, USER_ID, makeMe, membership } from "../../test/fixtures";
import { apiError, json, mockApi } from "../../test/mockApi";
import { renderApp } from "../../test/render";
import {
  MEMBERS,
  OTHER_USER,
  PROPOSAL_ID,
  blobText,
  captureDownloads,
  page,
  proposalDetail,
  proposalLine,
  signedIn,
} from "../product/testing";
import type { ProposalLine } from "../product/types";
import { lineNotes, protectionQuantiles, readTotals, ruleComparison } from "./lines";
import { decisionBlock } from "./ProposalPage";

function withRounding(
  rounding: Record<string, unknown>,
  extra: Record<string, unknown> = {},
): ProposalLine {
  const base = proposalLine();
  return {
    ...base,
    ...extra,
    details: { ...base.details, rounding, ...(extra.details as object | undefined) },
  };
}

describe("line notes", () => {
  it("explain MOQ, case-pack and budget adjustments", () => {
    expect(
      lineNotes(
        withRounding({
          shortfall_units: 2.2,
          moq: 6,
          case_pack: 1,
          after_rounding: 6,
          budget_trimmed: false,
        }),
      ).map((n) => n.id),
    ).toEqual(["moq"]);
    const cases = lineNotes(
      withRounding({
        shortfall_units: 10.4,
        moq: 1,
        case_pack: 6,
        after_rounding: 12,
        budget_trimmed: false,
      }),
    );
    expect(cases.map((n) => n.text)).toEqual(["Rounded up to whole cases of 6 (2 cases)."]);
    const trimmed = lineNotes(
      withRounding(
        { shortfall_units: 10.4, moq: 1, case_pack: 1, after_rounding: 11, budget_trimmed: true },
        { quantity: 4 },
      ),
    );
    expect(trimmed.find((n) => n.id === "budget")?.text).toMatch(/Cut from 11 to 4 units/);
    expect(
      lineNotes(
        withRounding({
          shortfall_units: 0,
          moq: 6,
          case_pack: 6,
          after_rounding: 0,
          budget_trimmed: false,
        }),
      ),
    ).toEqual([]);
  });

  it("flag simulated costs, default lead times and extrapolation", () => {
    const line = proposalLine({
      details: {
        ...proposalLine().details,
        cost_source: "simulated",
        lead_time: { mean_weeks: 2, cv: 0.3, source: "default" },
        extrapolated_beyond_horizon: true,
      },
    });
    expect(lineNotes(line).map((n) => n.id)).toEqual(
      expect.arrayContaining(["simulated_cost", "default_lead_time", "extrapolated"]),
    );
  });

  it("read the rule comparison, protection quantiles and totals", () => {
    expect(ruleComparison(proposalLine())).toMatchObject({
      coverWeeks: 4,
      quantity: 26,
      fillRate: 0.98,
    });
    expect(protectionQuantiles(proposalLine())).toEqual([
      [0.5, 24],
      [0.8, 27.5],
      [0.95, 30.4],
      [0.99, 33],
    ]);
    const totals = readTotals(proposalDetail().totals);
    expect(totals).toMatchObject({ currency: "EUR", budgetCap: 100, units: 12, skippedCount: 1 });
    expect(totals.rule).toMatchObject({ coverWeeks: 4, units: 26 });
    expect(readTotals(null)).toMatchObject({
      currency: null,
      skippedCount: 0,
      budgetBinding: false,
    });
  });
});

describe("four-eyes rule", () => {
  it("blocks deciding your own proposal only while another admin or owner could decide", () => {
    const own = { status: "draft" as const, created_by: USER_ID };
    expect(decisionBlock(own, { canApprove: true, userId: USER_ID, otherDeciders: 1 })).toBe(
      "own_proposal",
    );
    // The only admin/owner (other members are analysts or viewers) may decide their own proposal.
    expect(decisionBlock(own, { canApprove: true, userId: USER_ID, otherDeciders: 0 })).toBeNull();
    // Until the member list has loaded, assume someone else could decide (the API has the last word).
    expect(decisionBlock(own, { canApprove: true, userId: USER_ID, otherDeciders: null })).toBe(
      "own_proposal",
    );
    expect(
      decisionBlock(
        { ...own, created_by: null },
        { canApprove: true, userId: USER_ID, otherDeciders: 1 },
      ),
    ).toBeNull();
    expect(decisionBlock(own, { canApprove: false, userId: USER_ID, otherDeciders: 1 })).toBe(
      "role",
    );
    expect(
      decisionBlock(
        { ...own, status: "approved" },
        { canApprove: true, userId: USER_ID, otherDeciders: 1 },
      ),
    ).toBe("not_draft");
  });
});

describe("orders screens", () => {
  it("drafts a proposal and opens it", async () => {
    const server = signedIn("analyst", {
      "GET /api/v1/orgs/:org/order-proposals": () => json(200, page([])),
      "POST /api/v1/orgs/:org/order-proposals": () =>
        json(201, proposalDetail({ created_by: USER_ID })),
      "GET /api/v1/orgs/:org/order-proposals/:id": () =>
        json(200, proposalDetail({ created_by: USER_ID })),
    });
    const { router } = renderApp(`/orgs/${ORG_A}/orders`);
    expect(await screen.findByText("No proposals yet.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Draft proposal" }));
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/orgs/${ORG_A}/orders/${PROPOSAL_ID}`),
    );
    expect(server.calls("POST /api/v1/orgs/:org/order-proposals")[0]?.body).toEqual({});
    expect(
      await screen.findByRole("heading", { level: 1, name: /Order for the week of/ }),
    ).toBeInTheDocument();
    // Analysts can't decide; the page says who can.
    expect(
      screen.getByText("Admins and above can approve or reject proposals."),
    ).toBeInTheDocument();
  });

  it("leaves a user who switched organisation where they are when a draft finishes", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const server = mockApi({
      "GET /api/v1/auth/me": () =>
        json(200, makeMe([membership(ORG_A, "owner"), membership(ORG_B, "owner")])),
      "GET /api/v1/orgs/:org/members": () => json(200, MEMBERS),
      "GET /api/v1/orgs/:org/order-proposals": () => json(200, page([])),
      "POST /api/v1/orgs/:org/order-proposals": async () => {
        await held;
        return json(201, proposalDetail({ created_by: USER_ID }));
      },
    });
    const { router } = renderApp(`/orgs/${ORG_A}/orders`);
    await userEvent.click(await screen.findByRole("button", { name: "Draft proposal" }));
    await userEvent.click(screen.getByRole("button", { name: /Organisation:/ }));
    await userEvent.click(screen.getByRole("link", { name: /Birch Books/ }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/orgs/${ORG_B}/orders`));
    await act(async () => {
      release();
      await held;
    });
    expect(await screen.findByText("Draft proposal created in Acme Hardware")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/orgs/${ORG_B}/orders`);
    expect(server.calls("POST /api/v1/orgs/:org/order-proposals")[0]?.path).toBe(
      `/api/v1/orgs/${ORG_A}/order-proposals`,
    );
  });

  it("asks for a forecast first", async () => {
    signedIn("analyst", {
      "GET /api/v1/orgs/:org/order-proposals": () => json(200, page([])),
      "POST /api/v1/orgs/:org/order-proposals": () =>
        apiError(409, "no_forecast", "Run a forecast before creating an order proposal."),
    });
    renderApp(`/orgs/${ORG_A}/orders`);
    await userEvent.click(await screen.findByRole("button", { name: "Draft proposal" }));
    expect(await screen.findByRole("link", { name: "Go to forecasts" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/forecasts`,
    );
  });

  it("lists proposals with their totals and filters by status", async () => {
    const server = signedIn("viewer", {
      "GET /api/v1/orgs/:org/order-proposals": () => json(200, page([proposalDetail()])),
    });
    renderApp(`/orgs/${ORG_A}/orders`);
    const table = await screen.findByRole("table", { name: "Order proposals, newest first" });
    expect(within(table).getByText("Lee Chen")).toBeInTheDocument();
    expect(within(table).getByText("€38.40")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Status"), "approved");
    await waitFor(() =>
      expect(server.calls("GET /api/v1/orgs/:org/order-proposals").at(-1)?.search).toContain(
        "status=approved",
      ),
    );
  });

  it("shows lines, budget use and a per-line explanation", async () => {
    signedIn("viewer", {
      "GET /api/v1/orgs/:org/order-proposals/:id": () => json(200, proposalDetail()),
    });
    renderApp(`/orgs/${ORG_A}/orders/${PROPOSAL_ID}`);
    expect(await screen.findByRole("meter", { name: "Budget used (EUR)" })).toHaveAttribute(
      "aria-valuetext",
      "38 of 100",
    );
    expect(screen.getByText("12 proposed, 26 by your rule")).toBeInTheDocument();
    // Fill rate is measured over the review cycle the order covers (L to L+R), not until the next delivery,
    // and the summary says how it differs from the service target.
    expect(
      screen.getByText(
        "Share of the demand in the review cycle this order covers that it is expected to meet",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/until the next delivery/)).not.toBeInTheDocument();
    expect(
      screen.getByText(
        /service target is the chance of not running out over the lead time plus one review period; the fill rate is the share of units demanded/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("No inventory snapshot: 1")).toBeInTheDocument();
    expect(await screen.findByText("Lee Chen")).toBeInTheDocument();

    const lines = screen.getByRole("table", { name: "Proposed order lines" });
    expect(
      within(lines)
        .getAllByRole("rowheader")
        .map((c) => c.textContent),
    ).toEqual(["MUG-BLUE"]);
    expect(within(lines).getByText("Cases of 6")).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Include SKUs with nothing to order" }),
    );
    expect(
      within(lines)
        .getAllByRole("rowheader")
        .map((c) => c.textContent),
    ).toEqual(["MUG-BLUE", "JUG-RED"]);

    await userEvent.click(
      within(lines).getByRole("button", { name: "Why? Explain the order for MUG-BLUE" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Why order 12 of MUG-BLUE?" });
    expect(dialog).toHaveTextContent("14 on hand plus 6 on order");
    expect(dialog).toHaveTextContent("an inventory position of 20");
    // Over lead time plus review period: 22 expected in the lead time + 11 in the review cycle (not 11).
    expect(dialog).toHaveTextContent("Expected demand over that time: 33 units.");
    expect(within(dialog).getByText("95% chance of selling at most")).toBeInTheDocument();
    expect(dialog).toHaveTextContent("an order-up-to level of 30.4 units");
    expect(dialog).toHaveTextContent("Rounded up to whole cases of 6 (2 cases).");
    expect(dialog).toHaveTextContent("orders 26, with an expected fill rate of 98.0%");
    await userEvent.click(within(dialog).getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("stops an admin approving their own proposal", async () => {
    signedIn("admin", {
      "GET /api/v1/orgs/:org/order-proposals/:id": () =>
        json(200, proposalDetail({ created_by: USER_ID })),
    });
    renderApp(`/orgs/${ORG_A}/orders/${PROPOSAL_ID}`);
    expect(await screen.findByText("Another admin needs to decide")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.getByText("You")).toBeInTheDocument();
  });

  it("lets the only admin decide their own proposal when the other members can't", async () => {
    signedIn("owner", {
      "GET /api/v1/orgs/:org/members": () =>
        json(
          200,
          MEMBERS.map((m) => (m.user_id === USER_ID ? m : { ...m, role: "analyst" })),
        ),
      "GET /api/v1/orgs/:org/order-proposals/:id": () =>
        json(200, proposalDetail({ created_by: USER_ID })),
    });
    renderApp(`/orgs/${ORG_A}/orders/${PROPOSAL_ID}`);
    expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reject" })).toBeInTheDocument();
    expect(screen.queryByText("Another admin needs to decide")).not.toBeInTheDocument();
  });

  it("approves after confirmation, then exports the CSV", async () => {
    let status: "draft" | "approved" = "draft";
    const server = signedIn("admin", {
      "GET /api/v1/orgs/:org/order-proposals/:id": () =>
        json(
          200,
          proposalDetail({
            status,
            ...(status === "approved"
              ? { decided_by: USER_ID, decided_at: "2026-12-07T10:00:00Z" }
              : {}),
          }),
        ),
      "POST /api/v1/orgs/:org/order-proposals/:id/approve": () => {
        status = "approved";
        return json(200, { ...proposalDetail({ status }), lines: undefined });
      },
      "GET /api/v1/orgs/:org/order-proposals/:id/export.csv": () =>
        new Response("sku,quantity\r\nMUG-BLUE,12\r\n", {
          status: 200,
          headers: {
            "Content-Type": "text/csv; charset=utf-8",
            "Content-Disposition": 'attachment; filename="stockwright-po-2026-12-07.csv"',
          },
        }),
    });
    renderApp(`/orgs/${ORG_A}/orders/${PROPOSAL_ID}`);
    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
    const dialog = screen.getByRole("alertdialog", { name: "Approve this proposal?" });
    expect(dialog).toHaveTextContent("12 units across 1 SKUs, costing €38.40");
    await userEvent.click(within(dialog).getByRole("button", { name: "Approve" }));
    expect(await screen.findByText("Proposal approved")).toBeInTheDocument();
    expect(await screen.findByText("Approved by")).toBeInTheDocument();
    expect(
      server
        .calls("POST /api/v1/orgs/:org/order-proposals/:id/approve")[0]
        ?.headers.get("X-CSRF-Token"),
    ).toBe("csrf-from-me");

    const downloads = captureDownloads();
    await userEvent.click(screen.getByRole("button", { name: "Download purchase order CSV" }));
    expect(await screen.findByText("Export downloaded")).toBeInTheDocument();
    expect(downloads.names).toEqual(["stockwright-po-2026-12-07.csv"]);
    expect(await blobText(downloads.blobs[0]!)).toBe("sku,quantity\r\nMUG-BLUE,12\r\n");
    downloads.restore();
  });

  it("shows the server's refusal inside the dialog", async () => {
    signedIn("admin", {
      "GET /api/v1/orgs/:org/order-proposals/:id": () =>
        json(200, proposalDetail({ created_by: OTHER_USER })),
      "POST /api/v1/orgs/:org/order-proposals/:id/reject": () =>
        apiError(409, "proposal_not_draft", "Only draft proposals can be approved or rejected."),
    });
    renderApp(`/orgs/${ORG_A}/orders/${PROPOSAL_ID}`);
    await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = screen.getByRole("alertdialog", { name: "Reject this proposal?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Reject" }));
    expect(
      await within(dialog).findByText("Only draft proposals can be approved or rejected."),
    ).toBeInTheDocument();
  });
});
