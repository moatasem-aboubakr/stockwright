import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { getCsrfToken } from "../../api/csrf";
import { ORG_A, makeMe, membership } from "../../test/fixtures";
import { apiError, json, mockApi } from "../../test/mockApi";
import { renderApp } from "../../test/render";

describe("security settings", () => {
  it("sets up MFA with a locally drawn QR code and shows recovery codes once", async () => {
    let enabled = false;
    let sessionsListed = 0;
    const server = mockApi({
      "GET /api/v1/auth/me": () => json(200, makeMe(undefined, { mfa_enabled: enabled })),
      "GET /api/v1/auth/sessions": () => {
        sessionsListed += 1;
        return json(200, []);
      },
      "POST /api/v1/auth/mfa/setup": () =>
        json(200, {
          secret: "JBSWY3DPEHPK3PXP",
          otpauth_uri:
            "otpauth://totp/Stockwright:sam%40example.test?secret=JBSWY3DPEHPK3PXP&issuer=Stockwright",
        }),
      "POST /api/v1/auth/mfa/enable": (request) => {
        const body = request.body as { code: string; password: string };
        if (body.password !== "my password")
          return apiError(400, "invalid_password", "The password is incorrect.");
        if (body.code !== "123456")
          return apiError(400, "invalid_mfa_code", "That code is not valid.");
        enabled = true;
        return json(200, {
          recovery_codes: ["aaaa-bbbb-cc", "dddd-eeee-ff"],
          csrf_token: "rotated-on-enable",
        });
      },
    });
    renderApp("/settings/security");
    await userEvent.click(
      await screen.findByRole("button", { name: "Set up two-factor authentication" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Set up two-factor authentication" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Continue" }));
    const qr = await within(dialog).findByRole("img", { name: /QR code/ });
    expect(qr.tagName.toLowerCase()).toBe("svg");
    expect(document.querySelector("img[src]")).toBeNull();
    expect(within(dialog).getByLabelText("Or enter this key by hand")).toHaveValue(
      "JBSW Y3DP EHPK 3PXP",
    );

    const code = within(dialog).getByLabelText("Enter the 6-digit code the app shows");
    // Continue is replaced by the setup steps: focus moves to the code field, not to <body>.
    expect(code).toHaveFocus();
    await userEvent.type(code, "12");
    await userEvent.click(within(dialog).getByRole("button", { name: "Turn on" }));
    expect(within(dialog).getByText("Enter the 6-digit code from your app.")).toBeInTheDocument();
    // Turning MFA on asks for the password, so a stolen session cannot enrol its own authenticator.
    expect(within(dialog).getByText("Enter your password.")).toBeInTheDocument();
    expect(server.calls("POST /api/v1/auth/mfa/enable")).toHaveLength(0);
    const password = within(dialog).getByLabelText("Confirm with your password");
    await userEvent.type(password, "wrong password");
    await userEvent.clear(code);
    await userEvent.type(code, "123456");
    await userEvent.click(within(dialog).getByRole("button", { name: "Turn on" }));
    expect(await within(dialog).findByText("The password is incorrect.")).toBeInTheDocument();
    await userEvent.clear(password);
    await userEvent.type(password, "my password");
    await userEvent.type(code, "654321");
    await userEvent.click(within(dialog).getByRole("button", { name: "Turn on" }));
    expect(await within(dialog).findByText("That code is not valid.")).toBeInTheDocument();
    await userEvent.type(
      within(dialog).getByLabelText("Enter the 6-digit code the app shows"),
      "123456",
    );
    const listedBeforeEnable = sessionsListed;
    await userEvent.click(within(dialog).getByRole("button", { name: "Turn on" }));

    const done = await screen.findByRole("dialog", { name: "Two-factor authentication is on" });
    // The server rotated the session and ended the others: the new CSRF token is kept and the list reloads.
    expect(getCsrfToken()).toBe("rotated-on-enable");
    await waitFor(() => expect(sessionsListed).toBeGreaterThan(listedBeforeEnable));
    expect(within(done).getByRole("list", { name: "Recovery codes" })).toHaveTextContent(
      "aaaa-bbbb-cc",
    );
    // The codes replace the form in the same dialog: focus moves to the dialog's action.
    expect(within(done).getByRole("button", { name: "I've saved my codes" })).toHaveFocus();
    await userEvent.click(within(done).getByRole("button", { name: "I've saved my codes" }));
    expect(await screen.findByText("On")).toBeInTheDocument();
    expect(screen.queryByText("aaaa-bbbb-cc")).not.toBeInTheDocument();
    expect(server.calls("POST /api/v1/auth/mfa/enable").at(-1)?.headers.get("X-CSRF-Token")).toBe(
      "csrf-from-me",
    );
  });

  it("shows new recovery codes with focus on their action, and Escape closes them", async () => {
    mockApi({
      "GET /api/v1/auth/me": () => json(200, makeMe(undefined, { mfa_enabled: true })),
      "GET /api/v1/auth/sessions": () => json(200, []),
      "POST /api/v1/auth/mfa/recovery-codes": () =>
        json(200, { recovery_codes: ["gggg-hhhh-ii", "jjjj-kkkk-ll"] }),
    });
    renderApp("/settings/security");
    await userEvent.click(await screen.findByRole("button", { name: "New recovery codes" }));
    const dialog = screen.getByRole("dialog", { name: "Generate new recovery codes" });
    await userEvent.type(within(dialog).getByLabelText("Authentication code"), "123456");
    await userEvent.click(within(dialog).getByRole("button", { name: "Generate codes" }));
    const done = await screen.findByRole("dialog", { name: "New recovery codes" });
    expect(done).toHaveTextContent("gggg-hhhh-ii");
    expect(within(done).getByRole("button", { name: "I've saved my codes" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("turns MFA off with password and a recovery code", async () => {
    const server = mockApi({
      "GET /api/v1/auth/me": () => json(200, makeMe(undefined, { mfa_enabled: true })),
      "GET /api/v1/auth/sessions": () => json(200, []),
      "POST /api/v1/auth/mfa/disable": () =>
        apiError(401, "invalid_password", "The password is incorrect."),
    });
    renderApp("/settings/security");
    await userEvent.click(await screen.findByRole("button", { name: "Turn off" }));
    const dialog = screen.getByRole("dialog", { name: "Turn off two-factor authentication?" });
    await userEvent.type(within(dialog).getByLabelText("Password"), "my password");
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Use a recovery code instead" }),
    );
    await userEvent.type(within(dialog).getByLabelText("Recovery code"), "aaaa-bbbb-cc");
    await userEvent.click(within(dialog).getByRole("button", { name: "Turn off" }));
    expect(await within(dialog).findByText("The password is incorrect.")).toBeInTheDocument();
    expect(server.calls("POST /api/v1/auth/mfa/disable")[0]?.body).toEqual({
      password: "my password",
      recovery_code: "aaaa-bbbb-cc",
    });
  });

  it("changes the password and stores the rotated CSRF token", async () => {
    const server = mockApi({
      "GET /api/v1/auth/me": () => json(200, makeMe()),
      "GET /api/v1/auth/sessions": () => json(200, []),
      "POST /api/v1/auth/password/change": () => json(200, { csrf_token: "rotated" }),
      "DELETE /api/v1/auth/sessions/:id": () => json(204, null),
    });
    renderApp("/settings/security");
    await userEvent.type(await screen.findByLabelText("Current password"), "old password!");
    await userEvent.type(screen.getByLabelText("New password"), "short");
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    expect(screen.getByText("Use at least 12 characters.")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("New password"));
    await userEvent.type(screen.getByLabelText("New password"), "a much longer passphrase");
    await userEvent.type(screen.getByLabelText("Confirm new password"), "a much longer passphrase");
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText("Password changed")).toBeInTheDocument();
    expect(screen.getByLabelText("Current password")).toHaveValue("");
    expect(server.calls("POST /api/v1/auth/password/change")[0]?.body).toEqual({
      current_password: "old password!",
      new_password: "a much longer passphrase",
    });
  });

  it("revokes another session, and signs out when revoking this one", async () => {
    const sessions = [
      {
        id: "s-1",
        created_at: "2026-12-01T00:00:00Z",
        last_seen_at: "2026-12-07T00:00:00Z",
        expires_at: "2026-12-08T00:00:00Z",
        ip: "198.51.100.7",
        user_agent: "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
        current: false,
      },
      {
        id: "s-2",
        created_at: "2026-12-06T00:00:00Z",
        last_seen_at: "2026-12-07T00:00:00Z",
        expires_at: "2026-12-13T00:00:00Z",
        ip: "203.0.113.9",
        user_agent:
          "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 Version/17.5 Safari/605.1.15",
        current: true,
      },
    ];
    let signedIn = true;
    const server = mockApi({
      "GET /api/v1/auth/me": () =>
        signedIn ? json(200, makeMe()) : apiError(401, "not_authenticated"),
      "GET /api/v1/auth/sessions": () => json(200, sessions),
      "DELETE /api/v1/auth/sessions/:id": (_r, p) => {
        const index = sessions.findIndex((s) => s.id === p.id);
        if (sessions[index]?.current) signedIn = false;
        sessions.splice(index, 1);
        return json(204, null);
      },
    });
    const { router } = renderApp("/settings/security");
    expect(await screen.findByText("This device")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Revoke Firefox on Linux session" }));
    await userEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", { name: "Revoke session" }),
    );
    await waitFor(() => expect(screen.queryByText("Firefox on Linux")).not.toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: "Sign out Safari on macOS session" }));
    await userEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", { name: "Sign out" }),
    );
    await waitFor(() => expect(router.state.location.pathname).toBe("/sign-in"));
    expect(server.calls("DELETE /api/v1/auth/sessions/:id").map((c) => c.path)).toEqual([
      "/api/v1/auth/sessions/s-1",
      "/api/v1/auth/sessions/s-2",
    ]);
  });
});

describe("account deletion", () => {
  it("explains which organisations need a new owner first", async () => {
    mockApi({
      "GET /api/v1/auth/me": () =>
        json(200, makeMe([membership(ORG_A, "owner")], { mfa_enabled: true })),
      "DELETE /api/v1/auth/account": () =>
        apiError(409, "ownership_transfer_required", "Transfer ownership first.", {
          org_ids: [ORG_A],
        }),
    });
    renderApp("/settings/account");
    await userEvent.click(await screen.findByRole("button", { name: "Delete account" }));
    const dialog = screen.getByRole("alertdialog", { name: "Delete your account permanently?" });
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
    await userEvent.type(within(dialog).getByLabelText("Password"), "my password");
    await userEvent.type(
      within(dialog).getByLabelText("Authentication or recovery code"),
      "123456",
    );
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete account" }));
    expect(await within(dialog).findByText("Transfer ownership first")).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "Acme Hardware" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/settings/members`,
    );
  });

  it("signs out and confirms after deleting the account", async () => {
    let deleted = false;
    const server = mockApi({
      "GET /api/v1/auth/me": () =>
        deleted ? apiError(401, "not_authenticated") : json(200, makeMe()),
      "DELETE /api/v1/auth/account": () => {
        deleted = true;
        return json(202, { scheduled_org_deletions: [] });
      },
    });
    const { router } = renderApp("/settings/account");
    await userEvent.click(await screen.findByRole("button", { name: "Delete account" }));
    const dialog = screen.getByRole("alertdialog");
    await userEvent.type(within(dialog).getByLabelText("Password"), "my password");
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete account" }));
    expect(await screen.findByText(/Your account was deleted/)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/sign-in");
    expect(server.calls("DELETE /api/v1/auth/account")[0]?.body).toEqual({
      password: "my password",
    });
  });
});
