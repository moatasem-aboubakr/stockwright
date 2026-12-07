/**
 * Every main screen of the seeded demo organisation (real computed backtest, forecast and proposal), against
 * the real API: it renders its data, passes axe (WCAG 2.0–2.2 A/AA) in the light and dark themes, causes no
 * CSP violation or console error, and fits a 360px-wide screen without horizontal scrolling.
 */
import { expect, test, type Page } from "@playwright/test";

import { expectNoAxeViolations, watchForProblems } from "../support";
import { demoIds, type DemoIds } from "./demo";
import { brokenLines, horizontalOverflow, signInAsDemo } from "./support";

interface Screen {
  name: string;
  path: (ids: DemoIds) => string;
  heading: string | RegExp;
  /** Text that only appears once the screen's data has loaded. */
  ready: string | RegExp | ((ids: DemoIds) => string);
}

export const SCREENS: Screen[] = [
  { name: "onboarding", path: () => "onboarding", heading: "Get started", ready: "Your progress" },
  { name: "uploads", path: () => "data", heading: "Uploads", ready: "demo-orders.csv" },
  {
    name: "upload-report",
    path: (ids) => `data/uploads/${ids.ordersUploadId}`,
    heading: "demo-orders.csv",
    ready: "Validation report",
  },
  { name: "catalogue", path: () => "data/catalog", heading: "Catalogue", ready: "No issues" },
  {
    name: "sku",
    path: (ids) => `data/catalog/${encodeURIComponent(ids.sku)}`,
    heading: /.+/,
    ready: "Weekly units sold",
  },
  { name: "supply", path: () => "data/supply", heading: "Supply settings", ready: "N-weeks" },
  {
    name: "evidence",
    path: () => "evidence",
    heading: "Evidence",
    ready: "Fill rate against stock held",
  },
  {
    name: "forecasts",
    path: () => "forecasts",
    heading: "Forecasts",
    ready: "Latest forecast run",
  },
  {
    name: "fan-chart",
    path: (ids) => `forecasts/runs/${ids.runId}/skus/${encodeURIComponent(ids.sku)}`,
    heading: /.+/,
    ready: /Weekly demand forecast for/,
  },
  { name: "proposals", path: () => "orders", heading: "Orders", ready: "Proposals" },
  {
    name: "proposal",
    path: (ids) => `orders/${ids.proposalId}`,
    heading: /Order for the week of/,
    ready: "Proposed order lines",
  },
  { name: "models", path: () => "models", heading: "Models", ready: "Gate decisions" },
  {
    name: "monitoring",
    path: () => "models/monitoring",
    heading: "Monitoring",
    ready: "Breach rule",
  },
  { name: "members", path: () => "settings/members", heading: "Members", ready: "Demo user" },
];

async function openScreen(page: Page, ids: DemoIds, screen: Screen): Promise<void> {
  await page.goto(`/orgs/${ids.orgId}/${screen.path(ids)}`);
  await expect(page.getByRole("heading", { level: 1, name: screen.heading })).toBeVisible();
  const ready = typeof screen.ready === "function" ? screen.ready(ids) : screen.ready;
  await expect(page.getByText(ready).first()).toBeVisible();
  // Nothing still loading (skeletons) when the checks run.
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
}

test.describe("demo organisation screens", () => {
  let ids: DemoIds;

  test.beforeEach(async ({ page }) => {
    await signInAsDemo(page);
    ids = await demoIds(page);
  });

  for (const scheme of ["light", "dark"] as const) {
    test(`main screens show real data and pass axe in the ${scheme} theme`, async ({ page }) => {
      test.setTimeout(120_000);
      await page.emulateMedia({ colorScheme: scheme });
      const problems = watchForProblems(page);
      for (const screen of SCREENS) {
        await test.step(screen.name, async () => {
          await openScreen(page, ids, screen);
          await expectNoAxeViolations(page);
          expect(await brokenLines(page), screen.name).toEqual([]);
        });
      }
      await test.step("account security", async () => {
        await page.goto("/settings/security");
        await expect(page.getByRole("heading", { level: 1, name: "Security" })).toBeVisible();
        await expectNoAxeViolations(page);
      });
      expect(problems.cspViolations).toEqual([]);
      expect(problems.consoleErrors).toEqual([]);
    });
  }

  test("main screens fit a 360px-wide screen", async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width: 360, height: 740 });
    for (const screen of SCREENS) {
      await test.step(screen.name, async () => {
        await openScreen(page, ids, screen);
        expect(await horizontalOverflow(page), screen.name).toBeLessThanOrEqual(0);
      });
    }
  });
});
