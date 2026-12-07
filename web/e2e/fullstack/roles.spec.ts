/**
 * Roles and organisation data against the real API, in the seeded demo organisation: an invited viewer
 * sees the data but none of the actions (and the API refuses them), and the owner requests and downloads
 * the organisation's data export.
 */
import { readFile } from "node:fs/promises";

import { expect, test, type Page } from "@playwright/test";

import { expectNoAxeViolations } from "../support";
import { demoIds } from "./demo";
import {
  apiWrite,
  linkIn,
  newPassword,
  requireOutbox,
  signInAsDemo,
  signInToApp,
  signUpAndVerify,
  uniqueEmail,
  waitForMail,
} from "./support";

test.use({ actionTimeout: 30_000 });

/** Removes the member and any pending invitation for `email`, so the demo org stays within its plan. */
async function removeFromOrg(page: Page, orgId: string, email: string): Promise<void> {
  const members = (await (await page.request.get(`/api/v1/orgs/${orgId}/members`)).json()) as {
    user_id: string;
    email: string;
  }[];
  for (const member of members.filter((m) => m.email === email)) {
    const removed = await apiWrite(page, "DELETE", `/orgs/${orgId}/members/${member.user_id}`);
    expect(removed.status).toBe(204);
  }
  const invitations = (await (
    await page.request.get(`/api/v1/orgs/${orgId}/invitations`)
  ).json()) as { id: string; email: string }[];
  for (const invitation of invitations.filter((i) => i.email === email)) {
    await apiWrite(page, "DELETE", `/orgs/${orgId}/invitations/${invitation.id}`);
  }
}

test("a viewer sees the data but not the actions", async ({ page, browser }) => {
  test.setTimeout(120_000);
  requireOutbox();
  await signInAsDemo(page);
  const ids = await demoIds(page);
  const org = `/orgs/${ids.orgId}`;
  const viewer = { name: "Vera Viewer", email: uniqueEmail("viewer"), password: newPassword() };

  await page.goto(`${org}/settings/invitations`);
  await page.getByLabel("E-mail address").fill(viewer.email);
  await page.getByLabel("Role").selectOption({ label: "Viewer" });
  await page.getByRole("button", { name: "Send invitation" }).click();
  await expect(page.getByRole("region", { name: "Pending invitations" })).toContainText(
    viewer.email,
  );

  const context = await browser.newContext();
  try {
    const second = await context.newPage();
    const invitation = await waitForMail(viewer.email, /You have been invited to/);
    await signUpAndVerify(second, viewer);
    await signInToApp(second, viewer.email, viewer.password);
    await second.goto(linkIn(invitation, "/invitations/accept"));
    await second.getByRole("button", { name: "Accept invitation" }).click();
    await expect(second).toHaveURL(new RegExp(org));

    await test.step("settings show only what a viewer may open", async () => {
      const settings = second.getByRole("list", { name: "Settings" });
      await expect(settings.getByRole("link", { name: "Members" })).toBeVisible();
      for (const hidden of ["Invitations", "API keys", "Billing", "Audit log", "Data export"]) {
        await expect(settings.getByRole("link", { name: hidden })).toHaveCount(0);
      }
    });

    const screens: { path: string; hint: string; hidden: string | RegExp; ready: string }[] = [
      {
        path: "data",
        hint: "Analysts and above can upload data.",
        hidden: "Upload",
        ready: "demo-orders.csv",
      },
      {
        path: "evidence",
        hint: "Analysts and above can run backtests.",
        hidden: "Run backtest",
        ready: "Fill rate against stock held",
      },
      {
        path: "models",
        hint: "Admins and above can promote or roll back models.",
        hidden: /Promote…|Roll back/,
        ready: "Gate decisions",
      },
      {
        path: `orders/${ids.proposalId}`,
        hint: "Admins and above can approve or reject proposals.",
        hidden: "Approve",
        ready: "Proposed order lines",
      },
      {
        path: "models/monitoring",
        hint: "Analysts and above can run the weekly cycle.",
        hidden: "Run weekly cycle",
        ready: "Breach rule",
      },
    ];
    for (const screen of screens) {
      await test.step(screen.path, async () => {
        await second.goto(`${org}/${screen.path}`);
        await expect(second.getByText(screen.ready).first()).toBeVisible();
        await expect(second.getByText(screen.hint)).toBeVisible();
        await expect(second.getByRole("button", { name: screen.hidden })).toHaveCount(0);
      });
    }
    await expectNoAxeViolations(second);

    await test.step("the API refuses what the screens hide", async () => {
      const forbidden = [403, "forbidden"];
      const backtest = await apiWrite(second, "POST", `/orgs/${ids.orgId}/backtests`, {});
      expect([backtest.status, backtest.code]).toEqual(forbidden);
      const approve = await apiWrite(
        second,
        "POST",
        `/orgs/${ids.orgId}/order-proposals/${ids.proposalId}/approve`,
      );
      expect([approve.status, approve.code]).toEqual(forbidden);
      const exported = await apiWrite(second, "POST", `/orgs/${ids.orgId}/export`);
      expect([exported.status, exported.code]).toEqual(forbidden);
    });
  } finally {
    await context.close();
    await removeFromOrg(page, ids.orgId, viewer.email);
  }
});

test("the owner requests and downloads the organisation's data export", async ({ page }) => {
  test.setTimeout(120_000);
  await signInAsDemo(page);
  const ids = await demoIds(page);
  await page.goto(`/orgs/${ids.orgId}/settings/export`);
  await expect(page.getByRole("heading", { level: 1, name: "Data export" })).toBeVisible();
  await page.getByRole("button", { name: /^Request (a new )?export$/ }).click();
  const download = page.getByRole("button", { name: "Download ZIP" });
  await expect(download).toBeVisible({ timeout: 90_000 });
  await expectNoAxeViolations(page);
  const downloading = page.waitForEvent("download");
  await download.click();
  const file = await downloading;
  expect(file.suggestedFilename()).toMatch(/\.zip$/);
  const bytes = await readFile(await file.path());
  expect(bytes.subarray(0, 2).toString("latin1")).toBe("PK");
});
