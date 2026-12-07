/**
 * The whole product journey against the real API and worker, from an empty account to an exported purchase
 * order: sign up and confirm the address from the e-mail outbox, create an organisation, upload synthetic
 * order, product and inventory files (one with broken rows), read the validation report and the held-back
 * rows, browse the catalogue, run a backtest and read the evidence, promote the candidate through the gate
 * (with its preview), forecast, draft a proposal, have a second admin approve it (four-eyes), download the
 * CSV, then look at monitoring and run a weekly cycle.
 */
import { readFile } from "node:fs/promises";

import { expect, test, type Page } from "@playwright/test";

import { expectNoAxeViolations, watchForProblems } from "../support";
import { syntheticFiles } from "./fixtures/synthetic";
import {
  apiWrite,
  linkIn,
  newPassword,
  requireOutbox,
  signInToApp,
  signUpAndVerify,
  uniqueEmail,
  waitForMail,
} from "./support";

const JOB_TIMEOUT = 120_000;

test.use({ actionTimeout: 30_000 });

async function upload(
  page: Page,
  kind: "Order lines" | "Products" | "Inventory snapshot",
  name: string,
  body: string,
): Promise<void> {
  const form = page.getByRole("form", { name: "Upload a file" });
  await form.getByLabel("What's in the file").selectOption({ label: kind });
  await form
    .getByLabel("File", { exact: true })
    .setInputFiles({ name, mimeType: "text/csv", buffer: Buffer.from(body) });
  await form.getByRole("button", { name: "Upload" }).click();
  await expect(page.getByRole("heading", { name: `${name}: Accepted` })).toBeVisible({
    timeout: 60_000,
  });
}

test("from sign-up to an approved, exported order and a weekly cycle", async ({
  page,
  browser,
}) => {
  test.setTimeout(420_000);
  requireOutbox();
  const problems = watchForProblems(page);
  const owner = { name: "Olive Owner", email: uniqueEmail("owner"), password: newPassword() };
  const admin = { name: "Adam Approver", email: uniqueEmail("approver"), password: newPassword() };
  const files = syntheticFiles();
  let orgPath = "";
  let proposalUrl = "";

  await test.step("sign up, confirm the e-mail address and sign in", async () => {
    await signUpAndVerify(page, owner);
    await signInToApp(page, owner.email, owner.password);
  });

  await test.step("create an organisation", async () => {
    await page.goto("/orgs/new");
    await page.getByLabel("Organisation name").fill("Synthetic Hardware");
    await page.getByRole("button", { name: "Create organisation" }).click();
    await expect(page).toHaveURL(/\/orgs\/[0-9a-f-]{36}/);
    orgPath = new URL(page.url()).pathname.split("/").slice(0, 3).join("/");
    await expect(page.getByRole("heading", { level: 1, name: "Get started" })).toBeVisible();
  });

  await test.step("upload orders, products and inventory", async () => {
    await page.goto(`${orgPath}/data`);
    await upload(page, "Order lines", "orders.csv", files.orders);
    const report = page.getByRole("region", { name: "orders.csv: Accepted" });
    await expect(report).toContainText(new RegExp(`Held back\\s*${files.brokenRows}(?!\\d)`));
    await expect(report.getByRole("table", { name: "Rows by reason" })).toContainText(
      "Unreadable date",
    );
    await upload(page, "Products", "products.csv", files.products);
    await upload(page, "Inventory snapshot", "inventory.csv", files.inventory);
  });

  await test.step("validation report and held-back rows", async () => {
    await page.goto(`${orgPath}/data`);
    await page.getByRole("link", { name: "orders.csv" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "orders.csv" })).toBeVisible();
    const held = page.getByRole("table", { name: "Rows held back" });
    await expect(held.getByRole("row")).toHaveCount(files.brokenRows + 1);
    await expect(held).toContainText("not-a-date");
    await expectNoAxeViolations(page);
  });

  await test.step("catalogue and a SKU", async () => {
    await page.goto(`${orgPath}/data/catalog`);
    for (const sku of files.skus.slice(0, 3)) {
      await expect(page.getByRole("link", { name: sku, exact: true })).toBeVisible();
    }
    await page.getByRole("link", { name: "SYN-001", exact: true }).click();
    await expect(page.getByRole("heading", { level: 1, name: "SYN-001" })).toBeVisible();
    await expect(page.getByText("Weekly units sold").first()).toBeVisible();
  });

  await test.step("run a backtest and read the evidence", async () => {
    await page.goto(`${orgPath}/evidence`);
    await page.getByRole("button", { name: "Run backtest" }).click();
    await expect(page.getByText("Fill rate against stock held").first()).toBeVisible({
      timeout: JOB_TIMEOUT,
    });
    await expect(page.getByText(/Before you rely on this/).first()).toBeVisible();
    await expectNoAxeViolations(page);
  });

  await test.step("promote the candidate through the gate", async () => {
    await page.goto(`${orgPath}/models`);
    await page.getByRole("button", { name: /Promote…/ }).click();
    const dialog = page.getByRole("dialog", { name: /^Promote / });
    const preview = dialog.getByRole("region", { name: "What the gate would decide now" });
    await expect(preview).toContainText("Would promote", { timeout: 30_000 });
    await dialog.getByRole("button", { name: "Promote to champion" }).click();
    await expect(page.getByRole("dialog", { name: /is now champion$/ })).toBeVisible();
    await page.getByRole("button", { name: "Done" }).click();
    await expect(page.getByText("Champion since")).toBeVisible();
  });

  await test.step("forecast", async () => {
    await page.goto(`${orgPath}/forecasts`);
    await page.getByRole("button", { name: "Run forecast" }).click();
    await expect(page.getByText("Latest forecast run")).toBeVisible({ timeout: JOB_TIMEOUT });
    await page.getByRole("link", { name: "SYN-001", exact: true }).click();
    await expect(page.getByText(/Weekly demand forecast for SYN-001/).first()).toBeVisible();
  });

  await test.step("invite a second admin", async () => {
    await page.goto(`${orgPath}/settings/invitations`);
    await page.getByLabel("E-mail address").fill(admin.email);
    await page.getByLabel("Role").selectOption({ label: "Admin" });
    await page.getByRole("button", { name: "Send invitation" }).click();
    await expect(page.getByRole("region", { name: "Pending invitations" })).toContainText(
      admin.email,
    );
  });

  const adminContext = await browser.newContext();
  try {
    const second = await adminContext.newPage();
    await test.step("the invited admin signs up and joins", async () => {
      const invitation = await waitForMail(admin.email, /You have been invited to/);
      await signUpAndVerify(second, admin);
      await signInToApp(second, admin.email, admin.password);
      await second.goto(linkIn(invitation, "/invitations/accept"));
      await second.getByRole("button", { name: "Accept invitation" }).click();
      await expect(second).toHaveURL(new RegExp(orgPath));
    });

    await test.step("draft a proposal; with another admin present the drafter cannot decide it", async () => {
      await page.goto(`${orgPath}/orders`);
      await page.getByRole("button", { name: "Draft proposal" }).click();
      await expect(
        page.getByRole("heading", { level: 1, name: /Order for the week of/ }),
      ).toBeVisible();
      proposalUrl = new URL(page.url()).pathname;
      await expect(page.getByText("Another admin needs to decide")).toBeVisible();
      await expect(page.getByRole("button", { name: "Approve" })).toHaveCount(0);
      // The API enforces the rule too, not only the screen.
      const id = proposalUrl.split("/").pop() ?? "";
      const orgId = orgPath.split("/").pop() ?? "";
      const refused = await apiWrite(page, "POST", `/orgs/${orgId}/order-proposals/${id}/approve`);
      expect([refused.status, refused.code]).toEqual([403, "self_approval_forbidden"]);
    });

    await test.step("the second admin approves (four-eyes)", async () => {
      await second.goto(proposalUrl);
      await second.getByRole("button", { name: "Approve", exact: true }).click();
      await second
        .getByRole("alertdialog", { name: "Approve this proposal?" })
        .getByRole("button", { name: "Approve" })
        .click();
      await expect(second.getByText("Approved by")).toBeVisible();
      await expect(second.getByText(admin.name).first()).toBeVisible();
    });

    await test.step("export the approved proposal as CSV", async () => {
      const downloading = second.waitForEvent("download");
      await second.getByRole("button", { name: "Download purchase order CSV" }).click();
      const download = await downloading;
      expect(download.suggestedFilename()).toMatch(/\.csv$/);
      const csv = await readFile(await download.path(), "utf8");
      const [header, ...rows] = csv.trim().split(/\r?\n/);
      expect(header).toContain("sku");
      expect(rows.length).toBeGreaterThan(0);
      expect(rows.join("\n")).toContain("SYN-");
    });
  } finally {
    await adminContext.close();
  }

  await test.step("monitoring and a weekly cycle", async () => {
    await page.goto(`${orgPath}/models/monitoring`);
    await expect(page.getByRole("heading", { level: 1, name: "Monitoring" })).toBeVisible();
    await expect(page.getByText("Breach rule").first()).toBeVisible();
    await page.getByRole("button", { name: "Run weekly cycle" }).click();
    await expect(page.getByText("What the cycle did")).toBeVisible({ timeout: JOB_TIMEOUT });
    await expectNoAxeViolations(page);
  });

  expect(problems.cspViolations).toEqual([]);
  expect(problems.consoleErrors).toEqual([]);
});
