import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

/** WCAG 2.0/2.1/2.2 A and AA rules. */
export const WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

export async function expectNoAxeViolations(page: Page): Promise<void> {
  const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  const summary = results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length} nodes)`);
  expect(summary).toEqual([]);
}

/** Collects CSP violations and console errors for the lifetime of the page. */
export function watchForProblems(page: Page): { cspViolations: string[]; consoleErrors: string[] } {
  const cspViolations: string[] = [];
  const consoleErrors: string[] = [];
  page.on("console", (message) => {
    const text = message.text();
    if (/Content Security Policy/i.test(text)) cspViolations.push(text);
    else if (message.type() === "error" && !text.includes("Failed to load resource"))
      consoleErrors.push(text);
  });
  return { cspViolations, consoleErrors };
}

/** Answer /api/v1/auth/me as a signed-out visitor (no backend needed for signed-out screens). */
export async function mockSignedOut(page: Page): Promise<void> {
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      status: 401,
      contentType: "application/json",
      body: JSON.stringify({
        error: { code: "not_authenticated", message: "Sign in to continue." },
      }),
    }),
  );
}
