import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ORG_A } from "../../test/fixtures";
import { apiError, json, type Handler } from "../../test/mockApi";
import { renderApp } from "../../test/render";
import {
  backtestView,
  blobText,
  captureDownloads,
  page,
  signedIn,
  supply,
  upload,
} from "../product/testing";
import { checklist, completed } from "./progress";
import { TEMPLATES, templateCsv } from "./templates";

describe("onboarding checklist state", () => {
  it("derives every step from uploads, settings and backtests", () => {
    const steps = checklist(
      [
        upload({ kind: "orders", status: "rejected" }),
        upload({ kind: "orders", status: "accepted" }),
        upload({ kind: "products", status: "processing" }),
        upload({ kind: "inventory", status: "rejected" }),
      ],
      supply({ updated_at: "2026-12-06T10:00:00Z" }),
      [backtestView({ status: "running", summary: null })],
    );
    expect(steps.map((s) => [s.id, s.state])).toEqual([
      ["orders", "done"],
      ["products", "in_progress"],
      ["inventory", "failed"],
      ["supply", "done"],
      ["backtest", "in_progress"],
    ]);
    expect(completed(steps)).toBe(2);
    expect(checklist([], undefined, []).every((s) => s.state === "todo")).toBe(true);
  });
});

describe("CSV templates", () => {
  it("match the ingest contract's columns exactly, with no byte-order mark", () => {
    expect(templateCsv("orders")).toBe(
      "order_id,sku,ordered_at,quantity,unit_price,customer_id\r\n",
    );
    expect(templateCsv("products")).toBe(
      "sku,description,unit_cost,unit_price,moq,case_pack,lead_time_mean_weeks,lead_time_cv\r\n",
    );
    expect(templateCsv("inventory")).toBe("sku,as_of,on_hand,on_order\r\n");
    expect(templateCsv("orders").charCodeAt(0)).not.toBe(0xfeff);
    expect(TEMPLATES.orders.columns.filter((c) => c.required).map((c) => c.name)).toEqual([
      "order_id",
      "sku",
      "ordered_at",
      "quantity",
      "unit_price",
    ]);
  });
});

function routes(overrides: Record<string, Handler> = {}) {
  return {
    "GET /api/v1/orgs/:org/uploads": () =>
      json(200, page([upload({ kind: "orders", status: "accepted", rows_accepted: 6056 })])),
    "GET /api/v1/orgs/:org/settings/supply": () => json(200, supply({ updated_at: null })),
    "GET /api/v1/orgs/:org/backtests": () => json(200, page([])),
    ...overrides,
  };
}

describe("onboarding page", () => {
  it("shows progress from the API and the next actions for an analyst", async () => {
    signedIn("analyst", routes());
    renderApp(`/orgs/${ORG_A}/onboarding`);
    expect(
      await screen.findByRole("heading", { level: 1, name: "Get started" }),
    ).toBeInTheDocument();
    const progress = await screen.findByRole("progressbar", { name: "Steps completed" });
    expect(progress).toHaveAttribute("aria-valuetext", "1 of 5");
    const steps = screen.getByRole("list", { name: "Onboarding steps" });
    const items = within(steps).getAllByRole("listitem");
    expect(items).toHaveLength(5);
    expect(within(items[0]!).getByRole("heading")).toHaveTextContent(
      "Upload your order history (Done)",
    );
    expect(within(items[0]!).getByText("6,056 order lines accepted so far.")).toBeInTheDocument();
    expect(within(items[1]!).getByRole("link", { name: "Upload products" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/data?kind=products`,
    );
    expect(
      within(items[3]!).getByText(/order up to 4 weeks of average sales over the last 8 weeks/),
    ).toBeInTheDocument();
    // Analysts can't change supply settings, so they are offered a read-only view.
    expect(within(items[3]!).getByRole("link", { name: "View settings" })).toBeInTheDocument();
    expect(within(items[4]!).getByRole("link", { name: "Go to evidence" })).toBeInTheDocument();
  });

  it("tells viewers which role can act instead of offering actions", async () => {
    signedIn("viewer", routes());
    renderApp(`/orgs/${ORG_A}/onboarding`);
    const steps = await screen.findByRole("list", { name: "Onboarding steps" });
    expect(within(steps).queryByRole("link", { name: /Upload/ })).not.toBeInTheDocument();
    expect(within(steps).getAllByText("Analysts and above can upload data.")).toHaveLength(3);
    expect(within(steps).getByText("Analysts and above can run backtests.")).toBeInTheDocument();
  });

  it("congratulates once every step is done", async () => {
    signedIn("admin", {
      ...routes(),
      "GET /api/v1/orgs/:org/uploads": () =>
        json(
          200,
          page(
            ["orders", "products", "inventory"].map((kind) => upload({ kind: kind as "orders" })),
          ),
        ),
      "GET /api/v1/orgs/:org/settings/supply": () =>
        json(200, supply({ updated_at: "2026-12-06T10:00:00Z" })),
      "GET /api/v1/orgs/:org/backtests": () => json(200, page([backtestView()])),
    });
    renderApp(`/orgs/${ORG_A}/onboarding`);
    expect(await screen.findByText("You're set up")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Steps completed" })).toHaveAttribute(
      "aria-valuetext",
      "5 of 5",
    );
    expect(screen.getByRole("link", { name: "Review settings" })).toBeInTheDocument();
  });

  it("downloads a template generated in the browser", async () => {
    signedIn("analyst", routes());
    const downloads = captureDownloads();
    renderApp(`/orgs/${ORG_A}/onboarding`);
    await userEvent.click(await screen.findByRole("tab", { name: "Inventory snapshot" }));
    expect(screen.getByRole("table", { name: "Inventory snapshot columns" })).toHaveTextContent(
      "on_order",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Download inventory snapshot template" }),
    );
    expect(downloads.names).toEqual(["stockwright-inventory-template.csv"]);
    expect(await blobText(downloads.blobs[0]!)).toBe("sku,as_of,on_hand,on_order\r\n");
    downloads.restore();
  });

  it("shows an error with a retry when progress can't be loaded", async () => {
    signedIn(
      "analyst",
      routes({ "GET /api/v1/orgs/:org/backtests": () => apiError(500, "internal_error") }),
    );
    renderApp(`/orgs/${ORG_A}/onboarding`);
    expect(await screen.findByText("This couldn't be loaded")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    // The templates stay available.
    expect(screen.getByRole("heading", { name: "CSV templates" })).toBeInTheDocument();
  });
});
