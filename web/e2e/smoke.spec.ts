import { expect, test } from "@playwright/test";

import { expectNoAxeViolations, mockSignedOut, watchForProblems } from "./support";

test.describe("signed-out screens (production build under the production CSP)", () => {
  test("the sign-in page renders, is accessible and needs nothing the CSP blocks", async ({
    page,
  }) => {
    const problems = watchForProblems(page);
    await mockSignedOut(page);
    const response = await page.goto("/sign-in");
    expect(response?.headers()["content-security-policy"]).toContain("default-src 'self'");

    await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
    await expect(page.getByLabel("E-mail address")).toBeVisible();
    await expect(page.getByLabel("Password", { exact: true })).toBeVisible();
    await expect(page).toHaveTitle("Sign in · Stockwright");
    await expectNoAxeViolations(page);

    expect(problems.cspViolations).toEqual([]);
    expect(problems.consoleErrors).toEqual([]);
  });

  test("validation errors are announced and keyboard-reachable", async ({ page }) => {
    await mockSignedOut(page);
    await page.goto("/sign-in");
    await page.getByRole("button", { name: "Sign in" }).click();
    // Two problems: the summary at the top of the form takes focus and links to each field.
    const summary = page.getByRole("group", { name: "There are 2 problems" });
    await expect(summary).toBeFocused();
    await expect(page.getByText("Enter your e-mail address.").first()).toBeVisible();
    await expectNoAxeViolations(page);
    await summary.getByRole("link", { name: /^E-mail address:/ }).click();
    await expect(page.getByLabel("E-mail address")).toBeFocused();
    await expect(page).toHaveURL(/\/sign-in$/);
  });

  test("a protected page sends a signed-out visitor to sign-in", async ({ page }) => {
    await mockSignedOut(page);
    await page.goto("/orgs/11111111-1111-4111-8111-111111111111/settings/members");
    await expect(page).toHaveURL(/\/sign-in\?next=%2Forgs%2F/);
  });

  test("sign-up works at 360px wide in the dark theme", async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await page.emulateMedia({ colorScheme: "dark" });
    const problems = watchForProblems(page);
    await mockSignedOut(page);
    await page.goto("/sign-up");
    await expect(page.getByRole("heading", { level: 1, name: "Create an account" })).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
    await expectNoAxeViolations(page);
    expect(problems.cspViolations).toEqual([]);
  });
});
