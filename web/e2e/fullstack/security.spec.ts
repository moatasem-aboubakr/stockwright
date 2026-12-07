/**
 * Account security against the real API: two-factor enrolment with codes computed here (RFC 6238), sign-in
 * with a TOTP code and with a recovery code, and refusal of a wrong or replayed code.
 */
import { expect, test, type Page } from "@playwright/test";

import { expectNoAxeViolations } from "../support";
import {
  newPassword,
  requireOutbox,
  signIn,
  signInToApp,
  signOut,
  signUpAndVerify,
  totp,
  totpStep,
  uniqueEmail,
} from "./support";

test.use({ actionTimeout: 30_000 });

async function enterCode(page: Page, code: string): Promise<void> {
  await page.getByLabel("Authentication code").fill(code);
  await page.getByRole("button", { name: "Verify" }).click();
}

test("two-factor enrolment, then sign-in with a TOTP code and with a recovery code", async ({
  page,
}) => {
  test.setTimeout(120_000);
  requireOutbox();
  const user = { name: "Mia Factor", email: uniqueEmail("mfa"), password: newPassword() };
  await signUpAndVerify(page, user);
  await signInToApp(page, user.email, user.password);

  let secret = "";
  let enabledStep = 0;
  let recoveryCode = "";
  await test.step("enrol with a code from the shared secret", async () => {
    await page.goto("/settings/security");
    await page.getByRole("button", { name: "Set up two-factor authentication" }).click();
    const dialog = page.getByRole("dialog", { name: "Set up two-factor authentication" });
    await dialog.getByRole("button", { name: "Continue" }).click();
    await expect(
      dialog.getByRole("img", { name: "QR code for adding Stockwright to an authenticator app" }),
    ).toBeVisible();
    secret = (await dialog.getByLabel("Or enter this key by hand").inputValue()).replace(/\s/g, "");
    expect(secret).toMatch(/^[A-Z2-7]{16,}$/);
    await expectNoAxeViolations(page);
    // Enabling asks for the password (a stolen session alone cannot enrol an authenticator).
    await dialog.getByLabel("Confirm with your password").fill(user.password);
    // A wrong code is refused and nothing is enabled.
    await dialog.getByLabel("Enter the 6-digit code the app shows").fill("000000");
    await dialog.getByRole("button", { name: "Turn on" }).click();
    await expect(dialog.getByText("The authentication code is not valid.").first()).toBeVisible();
    enabledStep = totpStep();
    await dialog.getByLabel("Enter the 6-digit code the app shows").fill(totp(secret, enabledStep));
    await dialog.getByRole("button", { name: "Turn on" }).click();
    const done = page.getByRole("dialog", { name: "Two-factor authentication is on" });
    const codes = done.getByRole("list", { name: "Recovery codes" }).getByRole("listitem");
    await expect(codes.first()).toBeVisible();
    recoveryCode = (await codes.first().innerText()).trim();
    await done.getByRole("button", { name: "I've saved my codes" }).click();
    await expect(page.getByText("On", { exact: true })).toBeVisible();
  });

  await test.step("sign-in asks for the second factor; a wrong code is refused", async () => {
    await signOut(page);
    await signIn(page, user.email, user.password);
    await expect(
      page.getByRole("heading", { level: 1, name: "Two-factor authentication" }),
    ).toBeVisible();
    await expectNoAxeViolations(page);
    await enterCode(page, totp(secret, enabledStep - 5));
    await expect(page.getByText("The authentication code is not valid.").first()).toBeVisible();
    await expect(page.getByLabel("Authentication code")).toHaveValue("");
    // The enrolment code was used for its time step; replaying it is refused too.
    const refused = page.waitForResponse((r) => r.url().endsWith("/api/v1/auth/login/mfa"));
    await enterCode(page, totp(secret, enabledStep));
    expect((await refused).status()).toBe(401);
    // Only a replay refusal if the code was still inside the accepted drift window (one step either side);
    // otherwise the 401 above would come from the clock and prove nothing about replays.
    expect(
      totpStep() - enabledStep,
      "enrolment code still within the drift window",
    ).toBeLessThanOrEqual(1);
    await expect(page.getByRole("button", { name: /^Account:/ })).toHaveCount(0);
  });

  await test.step("a fresh TOTP code completes the sign-in", async () => {
    // The next time step: valid now (one step of clock drift is accepted) and never used before.
    await enterCode(page, totp(secret, enabledStep + 1));
    await expect(page.getByRole("button", { name: /^Account:/ })).toBeVisible();
  });

  await test.step("a recovery code also works, once", async () => {
    await signOut(page);
    await signIn(page, user.email, user.password);
    await page.getByRole("button", { name: "Use a recovery code instead" }).click();
    await page.getByLabel("Recovery code").fill(recoveryCode);
    await page.getByRole("button", { name: "Verify" }).click();
    await expect(page.getByRole("button", { name: /^Account:/ })).toBeVisible();
  });
});
