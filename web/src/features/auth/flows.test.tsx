import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ORG_A, makeMe, membership } from "../../test/fixtures";
import { apiError, json, mockApi } from "../../test/mockApi";
import { renderApp } from "../../test/render";

const anonymous = () => apiError(401, "not_authenticated");

describe("sign-up", () => {
  it("checks the password policy locally and shows the server's message afterwards", async () => {
    const server = mockApi({
      "GET /api/v1/auth/me": anonymous,
      "POST /api/v1/auth/register": (request) =>
        (request.body as { password: string }).password === "password1234"
          ? apiError(
              400,
              "weak_password",
              "This password is too common; choose a less predictable one.",
              { reason: "too_common" },
            )
          : json(202, {
              status: "accepted",
              message: "Check your inbox to confirm your e-mail address.",
            }),
    });
    renderApp("/sign-up");
    await userEvent.type(await screen.findByLabelText("Your name"), "Sam Rivera");
    await userEvent.type(screen.getByLabelText("Work e-mail address"), "sam@example.test");
    await userEvent.type(screen.getByLabelText("Password"), "short");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(screen.getByText("Use at least 12 characters.")).toBeInTheDocument();
    expect(server.calls("POST /api/v1/auth/register")).toHaveLength(0);

    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "password1234");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText(/too common/)).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toHaveAttribute("aria-invalid", "true");

    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "quiet maple river lantern");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("heading", { name: "Check your inbox" })).toBeInTheDocument();
  });

  it("toggles password visibility", async () => {
    mockApi({ "GET /api/v1/auth/me": anonymous });
    renderApp("/sign-up");
    const input = await screen.findByLabelText("Password");
    expect(input).toHaveAttribute("type", "password");
    await userEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(input).toHaveAttribute("type", "text");
  });
});

describe("e-mail links", () => {
  it("verifies the address exactly once and removes the token from the URL", async () => {
    window.history.replaceState(null, "", "/verify-email#token=tok_1234567890abcdef"); // gitleaks:allow - synthetic token
    const server = mockApi({
      "GET /api/v1/auth/me": anonymous,
      "POST /api/v1/auth/verify-email": () =>
        json(200, { status: "verified", message: "Your e-mail address is confirmed." }),
    });
    renderApp("/verify-email");
    expect(await screen.findByText("Your e-mail address is confirmed.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/sign-in");
    expect(server.calls("POST /api/v1/auth/verify-email")).toHaveLength(1);
    expect(server.calls("POST /api/v1/auth/verify-email")[0]?.body).toEqual({
      token: "tok_1234567890abcdef", // gitleaks:allow - synthetic token
    });
    expect(window.location.hash).toBe("");
  });

  it("offers a new link when verification fails", async () => {
    window.history.replaceState(null, "", "/verify-email#token=tok_expired_123456");
    mockApi({
      "GET /api/v1/auth/me": anonymous,
      "POST /api/v1/auth/verify-email": () =>
        apiError(400, "invalid_token", "This link is invalid or has expired."),
    });
    renderApp("/verify-email");
    expect(await screen.findByText(/This link is invalid or has expired/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send a new link" })).toBeInTheDocument();
  });

  it("requests a reset link with the same answer whether or not the account exists", async () => {
    mockApi({
      "GET /api/v1/auth/me": anonymous,
      "POST /api/v1/auth/password/forgot": () =>
        json(202, {
          status: "accepted",
          message: "If the address can receive mail from us, a message is on its way.",
        }),
    });
    renderApp("/forgot-password");
    await userEvent.type(await screen.findByLabelText("E-mail address"), "anyone@example.test");
    await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByText(/a message is on its way/)).toBeInTheDocument();
  });

  it("resets the password from the link", async () => {
    window.history.replaceState(null, "", "/reset-password#token=reset_token_123456");
    const server = mockApi({
      "GET /api/v1/auth/me": anonymous,
      "POST /api/v1/auth/password/reset": () =>
        json(200, { status: "password_reset", message: "ok" }),
    });
    renderApp("/reset-password");
    await userEvent.type(await screen.findByLabelText("New password"), "quiet maple river lantern");
    await userEvent.type(
      screen.getByLabelText("Confirm new password"),
      "quiet maple river lanterns",
    );
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    expect(screen.getByText("The passwords don't match.")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("Confirm new password"));
    await userEvent.type(
      screen.getByLabelText("Confirm new password"),
      "quiet maple river lantern",
    );
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText(/signed out everywhere/)).toBeInTheDocument();
    expect(server.calls("POST /api/v1/auth/password/reset")[0]?.body).toEqual({
      token: "reset_token_123456",
      new_password: "quiet maple river lantern",
    });
  });

  it("reports a rejected token at form level instead of failing silently", async () => {
    // A link cut short by a mail client: the token is not a form field, but the API flags it.
    window.history.replaceState(null, "", "/reset-password#token=short");
    mockApi({
      "GET /api/v1/auth/me": anonymous,
      "POST /api/v1/auth/password/reset": () =>
        apiError(422, "validation_error", "The request is invalid.", {
          errors: [
            {
              loc: ["body", "token"],
              msg: "String should have at least 16 characters",
              type: "string_too_short",
            },
          ],
        }),
    });
    renderApp("/reset-password");
    await userEvent.type(await screen.findByLabelText("New password"), "quiet maple river lantern");
    await userEvent.type(
      screen.getByLabelText("Confirm new password"),
      "quiet maple river lantern",
    );
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    // The token is not on screen, so the summary names it in words (no link) and takes focus.
    const summary = await screen.findByRole("group", { name: "There is a problem" });
    expect(summary).toHaveTextContent("Token: String should have at least 16 characters");
    expect(within(summary).queryByRole("link")).not.toBeInTheDocument();
    await waitFor(() => expect(summary).toHaveFocus());
  });

  it("lists every flagged field, including ones the form doesn't show", async () => {
    window.history.replaceState(null, "", "/reset-password#token=short");
    mockApi({
      "GET /api/v1/auth/me": anonymous,
      "POST /api/v1/auth/password/reset": () =>
        apiError(422, "validation_error", "The request is invalid.", {
          errors: [
            { loc: ["body", "token"], msg: "String should have at least 16 characters" },
            { loc: ["body", "new_password"], msg: "Use a less common password." },
          ],
        }),
    });
    renderApp("/reset-password");
    const password = await screen.findByLabelText("New password");
    await userEvent.type(password, "quiet maple river lantern");
    await userEvent.type(
      screen.getByLabelText("Confirm new password"),
      "quiet maple river lantern",
    );
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    const summary = await screen.findByRole("group", { name: "There are 2 problems" });
    await waitFor(() => expect(summary).toHaveFocus());
    // The visible field links to its input and keeps its inline error; the hidden one is text.
    const link = within(summary).getByRole("link", {
      name: "New password: Use a less common password.",
    });
    expect(summary).toHaveTextContent("Token: String should have at least 16 characters");
    expect(password).toHaveAttribute("aria-invalid", "true");
    expect(password).toHaveAccessibleDescription(/Use a less common password\./);
    await userEvent.click(link);
    expect(password).toHaveFocus();
  });

  it("explains an incomplete reset link", async () => {
    window.history.replaceState(null, "", "/reset-password");
    mockApi({ "GET /api/v1/auth/me": anonymous });
    renderApp("/reset-password");
    expect(
      await screen.findByText("This link is incomplete or was already used."),
    ).toBeInTheDocument();
  });
});

describe("invitations", () => {
  it("asks a signed-out invitee to sign in, keeping the token for afterwards", async () => {
    window.history.replaceState(null, "", "/invitations/accept#token=invite_token_123456");
    mockApi({ "GET /api/v1/auth/me": anonymous });
    renderApp("/invitations/accept");
    expect(await screen.findByRole("link", { name: "Sign in" })).toHaveAttribute(
      "href",
      `/sign-in?next=${encodeURIComponent("/invitations/accept")}`,
    );
    expect(window.sessionStorage.getItem("sw.invitation")).toBe("invite_token_123456");
    expect(window.location.hash).toBe("");
  });

  it("joins the organisation after an explicit confirmation", async () => {
    window.sessionStorage.setItem("sw.invitation", "invite_token_123456");
    let joined = false;
    const server = mockApi({
      "GET /api/v1/auth/me": () => json(200, makeMe(joined ? [membership(ORG_A, "analyst")] : [])),
      "POST /api/v1/invitations/accept": () => {
        joined = true;
        return json(200, {
          id: ORG_A,
          name: "Acme Hardware",
          slug: "acme-hardware",
          plan: "free",
          created_at: "2026-11-01T00:00:00Z",
          role: null,
        });
      },
      "GET /api/v1/orgs/:org": () =>
        json(200, {
          id: ORG_A,
          name: "Acme Hardware",
          slug: "acme-hardware",
          plan: "free",
          created_at: "2026-11-01T00:00:00Z",
          role: "analyst",
        }),
    });
    const { router } = renderApp("/invitations/accept");
    expect(await screen.findByText("sam@example.test")).toBeInTheDocument();
    expect(server.calls("POST /api/v1/invitations/accept")).toHaveLength(0);
    await userEvent.click(screen.getByRole("button", { name: "Accept invitation" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/orgs/${ORG_A}/onboarding`));
    expect(server.calls("POST /api/v1/invitations/accept")[0]?.body).toEqual({
      token: "invite_token_123456",
    });
    expect(window.sessionStorage.getItem("sw.invitation")).toBeNull();
  });

  it("offers to switch accounts when the invitation is for another address", async () => {
    window.sessionStorage.setItem("sw.invitation", "invite_token_123456");
    mockApi({
      "GET /api/v1/auth/me": () => json(200, makeMe([])),
      "POST /api/v1/invitations/accept": () =>
        apiError(
          403,
          "invitation_email_mismatch",
          "This invitation was sent to a different e-mail address.",
        ),
    });
    renderApp("/invitations/accept");
    await userEvent.click(await screen.findByRole("button", { name: "Accept invitation" }));
    expect(
      await screen.findByText("This invitation was sent to a different e-mail address."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Sign in with a different account" }),
    ).toBeInTheDocument();
  });
});
