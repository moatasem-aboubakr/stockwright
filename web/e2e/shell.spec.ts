import { expect, test, type Page } from "@playwright/test";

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
const MEMBERS = [
  {
    user_id: ME.user.id,
    email: ME.user.email,
    display_name: "Sam Rivera",
    role: "owner",
    joined_at: "2026-11-01T09:00:00Z",
  },
  {
    user_id: "u-2",
    email: "lee@example.test",
    display_name: "Lee Chen",
    role: "analyst",
    joined_at: "2026-11-05T09:00:00Z",
  },
];
const BILLING = {
  plan: "free",
  status: "active",
  current_period_end: null,
  cancel_at_period_end: false,
  billing_available: false,
  has_billing_account: false,
  entitlements: { skus: 500, members: 2, backtests_per_month: 10, api_keys: 1 },
  usage: { skus: 420, members: 2, backtests_per_month: 3, api_keys: 0 },
  metered: { backtest_runs: 3, forecast_runs: 5, rows_ingested: 12000 },
  period: "2026-12-01",
};

/** A signed-in owner with fixed data; every API call is answered locally. */
async function mockSignedIn(page: Page): Promise<void> {
  const routes: Record<string, unknown> = {
    "/api/v1/auth/me": ME,
    [`/api/v1/orgs/${ORG}`]: { ...ME.orgs[0], created_at: "2026-11-01T09:00:00Z" },
    [`/api/v1/orgs/${ORG}/members`]: MEMBERS,
    [`/api/v1/orgs/${ORG}/billing`]: BILLING,
    "/api/v1/auth/sessions": [],
  };
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const body = routes[path];
    return body === undefined
      ? route.fulfill({
          status: 404,
          contentType: "application/json",
          body: '{"error":{"code":"not_found","message":"Not found."}}',
        })
      : route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });
}

for (const scheme of ["light", "dark"] as const) {
  test(`members, billing and security screens pass axe in the ${scheme} theme`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme: scheme });
    const problems = watchForProblems(page);
    await mockSignedIn(page);

    await page.goto(`/orgs/${ORG}/settings/members`);
    await expect(page.getByRole("heading", { level: 1, name: "Members" })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "Role of Lee Chen" })).toBeVisible();
    await expectNoAxeViolations(page);

    await page.getByRole("link", { name: "Billing" }).click();
    await expect(page.getByRole("meter", { name: "SKUs" })).toBeVisible();
    await expectNoAxeViolations(page);

    await page.goto("/settings/security");
    await expect(page.getByRole("heading", { level: 1, name: "Security" })).toBeVisible();
    await expectNoAxeViolations(page);

    expect(problems.cspViolations).toEqual([]);
    expect(problems.consoleErrors).toEqual([]);
  });
}

test("the shell collapses its navigation at 360px without horizontal scrolling", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await mockSignedIn(page);
  await page.goto(`/orgs/${ORG}/settings/members`);
  await expect(page.getByRole("heading", { level: 1, name: "Members" })).toBeVisible();
  const nav = page.getByRole("navigation", { name: "Organisation" });
  await expect(nav).toBeHidden();
  const menu = page.getByRole("button", { name: "Menu" });
  await menu.click();
  await expect(nav).toBeVisible();
  await nav.getByRole("link", { name: "Billing" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Billing" })).toBeVisible();
  await expect(nav).toBeHidden();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await expectNoAxeViolations(page);
});

test("keyboard users can skip to the main content", async ({ page }) => {
  await mockSignedIn(page);
  await page.goto(`/orgs/${ORG}/settings/members`);
  await expect(page.getByRole("heading", { level: 1, name: "Members" })).toBeVisible();
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to main content" });
  await expect(skip).toBeFocused();
  await expect(skip).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(page.locator("#main")).toBeFocused();
});
