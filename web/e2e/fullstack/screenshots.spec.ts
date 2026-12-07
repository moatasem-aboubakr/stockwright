/**
 * Product screenshots for the README and the report, taken from the seeded demo organisation (real
 * backtest, gate, forecasts and proposals computed by the stack; nothing mocked). Runs only when
 * STOCKWRIGHT_SCREENSHOT_DIR is set, e.g.
 *
 *     STOCKWRIGHT_SCREENSHOT_DIR=$PWD/docs/screenshots \
 *       python scripts/e2e_stack.py -- npm --prefix web run e2e -- --project=fullstack screenshots
 *     python scripts/e2e_stack.py shrink-png docs/screenshots/*.png
 *
 * Before shooting, six weekly cycles replay six held-back weeks of the demo sample, so monitoring has
 * scored weeks and the newest proposal starts from rolled-forward stock.
 */
import { mkdir } from "node:fs/promises";
import { join } from "node:path";

import { expect, test, type Locator, type Page } from "@playwright/test";

import { demoIds, type DemoIds } from "./demo";
import { apiWrite, signInAsDemo } from "./support";

const DIR = process.env.STOCKWRIGHT_SCREENSHOT_DIR?.trim() ?? "";
const CYCLES = 6;

test.use({ actionTimeout: 30_000, viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial" });
test.skip(DIR === "", "set STOCKWRIGHT_SCREENSHOT_DIR to write screenshots");

async function shoot(page: Page, name: string): Promise<void> {
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
  await page.screenshot({
    path: join(DIR, `${name}.png`),
    animations: "disabled",
    caret: "hide",
  });
}

async function open(page: Page, ids: DemoIds, path: string, ready: string | RegExp): Promise<void> {
  await page.goto(`/orgs/${ids.orgId}/${path}`);
  await expect(page.getByText(ready).first()).toBeVisible({ timeout: 30_000 });
}

/** Scrolls so that `target` starts just below the top of the window. */
async function scrollTo(target: Locator): Promise<void> {
  await target.evaluate((element) => {
    // Below the sticky top bar, with a little air.
    const bar = document.querySelector("header")?.getBoundingClientRect().height ?? 0;
    const top = element.getBoundingClientRect().top + window.scrollY - bar - 24;
    window.scrollTo({ top, behavior: "instant" });
  });
}

interface Proposal {
  id: string;
  created_at: string;
}

async function latestProposal(page: Page, orgId: string): Promise<string> {
  const response = await page.request.get(`/api/v1/orgs/${orgId}/order-proposals?limit=50`);
  const items = ((await response.json()) as { items: Proposal[] }).items;
  const newest = [...items].sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
  if (!newest) throw new Error("no proposal");
  return newest.id;
}

async function runCycles(page: Page, orgId: string, count: number): Promise<void> {
  for (let i = 0; i < count; i += 1) {
    const created = await apiWrite(page, "POST", `/orgs/${orgId}/cycles`);
    expect(created.status).toBe(202);
    const job = created.body as { id: string };
    await expect
      .poll(
        async () => {
          const r = await page.request.get(`/api/v1/orgs/${orgId}/jobs/${job.id}`);
          return ((await r.json()) as { status: string }).status;
        },
        { timeout: 120_000, intervals: [1_000] },
      )
      .toBe("succeeded");
  }
}

let ids: DemoIds;
let proposalId = "";

test.beforeAll(async ({ browser }) => {
  test.setTimeout(900_000);
  await mkdir(DIR, { recursive: true });
  const page = await browser.newPage();
  await signInAsDemo(page);
  ids = await demoIds(page);
  const monitoring = await page.request.get(`/api/v1/orgs/${ids.orgId}/monitoring`);
  const series = ((await monitoring.json()) as { series: { points: unknown[] }[] }).series;
  const scored = Math.max(0, ...series.map((s) => s.points.length));
  if (scored < 4) {
    await runCycles(page, ids.orgId, CYCLES);
    ids = await demoIds(page); // the cycles made a newer forecast run
  }
  proposalId = await latestProposal(page, ids.orgId);
  await page.close();
});

test("signed-out sign-in screen", async ({ page }) => {
  await page.goto("/sign-in");
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await shoot(page, "01-sign-in");
});

test("light theme, desktop", async ({ page }) => {
  test.setTimeout(180_000);
  await page.emulateMedia({ colorScheme: "light" });
  await signInAsDemo(page);

  await open(page, ids, "onboarding", "Your progress");
  await shoot(page, "02-onboarding");

  await open(page, ids, `data/uploads/${ids.ordersUploadId}`, "Rows by reason");
  await scrollTo(page.getByRole("heading", { name: "Validation report" }));
  await shoot(page, "03-upload-report");

  await open(page, ids, "data/catalog", "No issues");
  // Sparklines load as rows come into view; the first screenful has at least six.
  await expect(
    page.getByRole("img", { name: /Units per week over the last 52 weeks/ }).nth(5),
  ).toBeVisible({ timeout: 15_000 });
  await shoot(page, "04-catalogue");

  await open(page, ids, `data/catalog/${encodeURIComponent(ids.sku)}`, "Weekly units sold");
  await shoot(page, "05-sku-detail");

  await open(page, ids, "evidence", "Fill rate against stock held");
  await scrollTo(page.getByText("Latest report").first());
  await shoot(page, "06-evidence-headline");
  await scrollTo(page.getByRole("heading", { name: "Service-level frontier" }));
  await shoot(page, "07-evidence-frontier");

  await open(
    page,
    ids,
    `forecasts/runs/${ids.runId}/skus/${encodeURIComponent(ids.sku)}`,
    /Weekly demand forecast for/,
  );
  await shoot(page, "08-forecast-fan-chart");

  await open(page, ids, `orders/${proposalId}`, "Proposed order lines");
  await shoot(page, "09-order-proposal");
  await page
    .getByRole("button", { name: /^Why\? Explain the order for / })
    .first()
    .click();
  await expect(page.getByRole("dialog", { name: /^Why order / })).toBeVisible();
  await shoot(page, "10-order-explanation");
  await page.keyboard.press("Escape");

  await open(page, ids, "models", "Gate decisions");
  await shoot(page, "11-models-gate");

  await open(page, ids, "models/monitoring", "Interval coverage by week");
  await scrollTo(page.getByRole("heading", { name: "Breach rule" }));
  await shoot(page, "12-monitoring");

  await page.goto("/settings/security");
  await page.getByRole("button", { name: "Set up two-factor authentication" }).click();
  const dialog = page.getByRole("dialog", { name: "Set up two-factor authentication" });
  await dialog.getByRole("button", { name: "Continue" }).click();
  await expect(dialog.getByRole("img", { name: /QR code/ })).toBeVisible();
  await shoot(page, "13-security-mfa");
  await dialog.getByRole("button", { name: "Cancel" }).click();
});

test("dark theme, desktop", async ({ page }) => {
  test.setTimeout(120_000);
  await page.emulateMedia({ colorScheme: "dark" });
  await signInAsDemo(page);
  await open(page, ids, "evidence", "Fill rate against stock held");
  await scrollTo(page.getByText("Latest report").first());
  await shoot(page, "14-dark-evidence");
  await open(
    page,
    ids,
    `forecasts/runs/${ids.runId}/skus/${encodeURIComponent(ids.sku)}`,
    /Weekly demand forecast for/,
  );
  await shoot(page, "15-dark-forecast");
  await open(page, ids, "models/monitoring", "Interval coverage by week");
  await scrollTo(page.getByRole("heading", { name: "Coverage over time" }));
  await shoot(page, "16-dark-monitoring");
});

test("mobile", async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ colorScheme: "light" });
  await signInAsDemo(page);
  await open(page, ids, `orders/${proposalId}`, "Proposed order lines");
  await shoot(page, "17-mobile-proposal");
});
