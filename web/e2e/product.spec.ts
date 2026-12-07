/**
 * The product screens against the production build and CSP, with the API mocked: every screen renders,
 * passes axe (WCAG 2.0–2.2 A/AA) in both themes, causes no CSP violation or console error, and its
 * charts can be explored from the keyboard.
 */
import { expect, test, type Page } from "@playwright/test";

import {
  BACKTEST_ID,
  MEMBERS,
  PROPOSAL_ID,
  RUN_ID,
  UPLOAD_ID,
  backtestView,
  catalogItem,
  catalogSku,
  fanChart,
  gateDecision,
  gatePreview,
  latestForecast,
  model,
  monitoringView,
  page as pageOf,
  proposalDetail,
  supply,
  upload,
} from "../src/features/product/fixtures";
import { expectNoAxeViolations, watchForProblems } from "./support";

const ORG = "11111111-1111-4111-8111-111111111111";
const ME = {
  csrf_token: "csrf",
  user: {
    id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    email: "sam@example.test",
    display_name: "Sam Rivera",
    email_verified: true,
    mfa_enabled: false,
    created_at: "2026-11-01T09:00:00Z",
  },
  orgs: [{ id: ORG, name: "Acme Hardware", slug: "acme-hardware", plan: "free", role: "owner" }],
};

const champion = model({
  id: "a2000000-0000-4000-8000-000000000001",
  family: "moving_average",
  stage: "champion",
  parent_id: null,
  promoted_at: "2026-12-01T09:00:00Z",
});

/** Exact API paths (under /api/v1/orgs/ORG) and their JSON answers. */
const ORG_ROUTES: Record<string, unknown> = {
  "": { ...ME.orgs[0], created_at: "2026-11-01T09:00:00Z" },
  "/members": MEMBERS,
  "/uploads": pageOf([upload()]),
  [`/uploads/${UPLOAD_ID}`]: upload(),
  [`/uploads/${UPLOAD_ID}/quarantine`]: pageOf([
    {
      row_number: 17,
      reason_code: "duplicate_line",
      raw: { order_id: "A-17", sku: "MUG-BLUE", quantity: "3" },
    },
  ]),
  "/settings/supply": supply({ updated_at: "2026-12-06T10:00:00Z" }),
  "/catalog": pageOf([
    catalogItem(),
    catalogItem({ sku: "TEA-TIN", cls: "lumpy", quality_flags: ["missing_unit_cost"] }),
  ]),
  "/catalog/MUG-BLUE": catalogSku(),
  "/catalog/TEA-TIN": catalogSku({ sku: "TEA-TIN" }),
  "/backtests": pageOf([backtestView()]),
  [`/backtests/${BACKTEST_ID}`]: backtestView(),
  "/forecasts/latest": latestForecast(),
  [`/forecasts/${RUN_ID}/skus/MUG-BLUE`]: fanChart(),
  "/order-proposals": pageOf([proposalDetail()]),
  [`/order-proposals/${PROPOSAL_ID}`]: proposalDetail(),
  "/models": pageOf([model({ parent_id: champion.id }), champion]),
  [`/models/${model().id}/gate-preview`]: gatePreview("promote", { champion_id: champion.id }),
  "/gate-decisions": pageOf([gateDecision({ challenger_id: champion.id })]),
  "/monitoring": monitoringView({ champion_id: champion.id }),
};

async function mockApi(page: Page): Promise<void> {
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const body =
      path === "/api/v1/auth/me"
        ? ME
        : path.startsWith(`/api/v1/orgs/${ORG}`)
          ? ORG_ROUTES[decodeURIComponent(path.slice(`/api/v1/orgs/${ORG}`.length))]
          : undefined;
    return body === undefined
      ? route.fulfill({
          status: 404,
          contentType: "application/json",
          body: '{"error":{"code":"not_found","message":"Not found."}}',
        })
      : route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });
}

const SCREENS: { path: string; heading: string | RegExp; ready?: string }[] = [
  { path: "onboarding", heading: "Get started" },
  { path: "data", heading: "Uploads" },
  { path: `data/uploads/${UPLOAD_ID}`, heading: "orders-2026.csv", ready: "Rows held back" },
  { path: "data/catalog", heading: "Catalogue" },
  { path: "data/catalog/MUG-BLUE", heading: "MUG-BLUE", ready: "Weekly units sold" },
  { path: "data/supply", heading: "Supply settings" },
  { path: "evidence", heading: "Evidence", ready: "Fill rate against stock held" },
  { path: "forecasts", heading: "Forecasts" },
  {
    path: `forecasts/runs/${RUN_ID}/skus/MUG-BLUE`,
    heading: "MUG-BLUE",
    ready: "Weekly demand forecast for MUG-BLUE",
  },
  { path: "orders", heading: "Orders" },
  {
    path: `orders/${PROPOSAL_ID}`,
    heading: /Order for the week of/,
    ready: "Proposed order lines",
  },
  { path: "models", heading: "Models", ready: "Gate decisions" },
  { path: "models/monitoring", heading: "Monitoring", ready: "Interval coverage by week" },
];

for (const scheme of ["light", "dark"] as const) {
  test(`product screens pass axe in the ${scheme} theme`, async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: scheme });
    const problems = watchForProblems(page);
    await mockApi(page);
    for (const screen of SCREENS) {
      await page.goto(`/orgs/${ORG}/${screen.path}`);
      await expect(page.getByRole("heading", { level: 1, name: screen.heading })).toBeVisible();
      if (screen.ready) await expect(page.getByText(screen.ready).first()).toBeVisible();
      await expectNoAxeViolations(page);
      await page.screenshot({
        path: testInfo.outputPath(`${scheme}-${screen.path.replace(/[^a-z0-9]+/gi, "-")}.png`),
        fullPage: true,
      });
    }
    expect(problems.cspViolations).toEqual([]);
    expect(problems.consoleErrors).toEqual([]);
  });
}

test("chart points and the explanation dialog work from the keyboard", async ({ page }) => {
  await mockApi(page);
  await page.goto(`/orgs/${ORG}/evidence`);
  const frontier = page.getByRole("group", { name: /Fill rate against stock held/ });
  await expect(frontier).toBeVisible();
  // One tab stop per chart: Tab reaches the first point; the arrow keys move between points.
  const points = frontier.getByRole("img");
  await expect(frontier.locator('[tabindex="0"]')).toHaveCount(1);
  await points.first().focus();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowRight");
  const point = frontier.getByRole("img", { name: /Your N-weeks rule, N = 4 weeks/ });
  await expect(point).toBeFocused();
  await expect(page.locator(".sw-chart-tooltip")).toContainText("N = 4 weeks");
  await page.keyboard.press("Tab");
  await expect(frontier.locator(":focus")).toHaveCount(0);

  await page.goto(`/orgs/${ORG}/orders/${PROPOSAL_ID}`);
  await page.getByRole("button", { name: "Why? Explain the order for MUG-BLUE" }).click();
  const dialog = page.getByRole("dialog", { name: "Why order 12 of MUG-BLUE?" });
  await expect(dialog).toBeVisible();
  await expectNoAxeViolations(page);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
});

test("the promote dialog shows the gate preview before anything is recorded", async ({ page }) => {
  const problems = watchForProblems(page);
  const posts: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST") posts.push(new URL(request.url()).pathname);
  });
  await mockApi(page);
  await page.goto(`/orgs/${ORG}/models`);
  await page.getByRole("button", { name: /Promote…/ }).click();
  const dialog = page.getByRole("dialog", { name: /^Promote / });
  const preview = dialog.getByRole("region", { name: "What the gate would decide now" });
  await expect(preview).toContainText("Would promote");
  await expect(preview).toContainText("Tested on 12 held-out origins");
  await expect(dialog.getByRole("button", { name: "Promote to champion" })).toBeEnabled();
  await expectNoAxeViolations(page);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  expect(posts).toEqual([]);
  expect(problems.cspViolations).toEqual([]);
  expect(problems.consoleErrors).toEqual([]);
});

test("the product screens fit a 360px screen without horizontal scrolling", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await mockApi(page);
  for (const path of ["evidence", `forecasts/runs/${RUN_ID}/skus/MUG-BLUE`, "models/monitoring"]) {
    await page.goto(`/orgs/${ORG}/${path}`);
    await expect(page.locator(".sw-chart").first()).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(overflow, path).toBeLessThanOrEqual(0);
  }
});
