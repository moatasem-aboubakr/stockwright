import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ORG_A, ORG_B, makeMe, membership } from "../test/fixtures";
import { apiError, json, mockApi } from "../test/mockApi";
import { renderApp } from "../test/render";

const MEMBERS = [
  {
    user_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    email: "sam@example.test",
    display_name: "Sam Rivera",
    role: "owner",
    joined_at: "2026-11-01T09:00:00Z",
  },
];

describe("authentication flow", () => {
  it("sends a signed-out visitor to sign-in and back to where they were going", async () => {
    let signedIn = false;
    const server = mockApi({
      "GET /api/v1/auth/me": () =>
        signedIn ? json(200, makeMe()) : apiError(401, "not_authenticated", "Sign in to continue."),
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return json(200, { mfa_required: false, csrf_token: "csrf-login" });
      },
      "GET /api/v1/orgs/:org/members": () => json(200, MEMBERS),
    });
    const { router } = renderApp(`/orgs/${ORG_A}/settings/members`);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/sign-in");
    expect(router.state.location.search).toBe(
      `?next=${encodeURIComponent(`/orgs/${ORG_A}/settings/members`)}`,
    );

    await userEvent.type(screen.getByLabelText("E-mail address"), "sam@example.test");
    await userEvent.type(screen.getByLabelText("Password"), "correct horse battery");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Members" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/orgs/${ORG_A}/settings/members`);
    expect(server.calls("POST /api/v1/auth/login")[0]?.body).toEqual({
      email: "sam@example.test",
      password: "correct horse battery",
    });
  });

  it("validates required fields before calling the API and summarises every error", async () => {
    const server = mockApi({ "GET /api/v1/auth/me": () => apiError(401, "not_authenticated") });
    renderApp("/sign-in");
    await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    const email = screen.getByLabelText("E-mail address");
    expect(email).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Password")).toHaveAttribute("aria-invalid", "true");
    // Two problems: the summary at the top of the form takes focus and links to each field.
    const summary = screen.getByRole("group", { name: "There are 2 problems" });
    expect(summary).toHaveFocus();
    const links = within(summary).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual([
      expect.stringMatching(/^E-mail address: /),
      "Password: Enter your password.",
    ]);
    await userEvent.click(links[0]!);
    expect(email).toHaveFocus();
    expect(server.calls("POST /api/v1/auth/login")).toHaveLength(0);
  });

  it("moves focus straight to the field when only one is invalid", async () => {
    mockApi({ "GET /api/v1/auth/me": () => apiError(401, "not_authenticated") });
    renderApp("/sign-in");
    await userEvent.type(await screen.findByLabelText("E-mail address"), "sam@example.test");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(screen.getByLabelText("Password")).toHaveFocus();
    expect(screen.queryByRole("group", { name: /problem/ })).not.toBeInTheDocument();
  });

  it("shows wrong-credential and rate-limit errors on the form", async () => {
    let attempt = 0;
    mockApi({
      "GET /api/v1/auth/me": () => apiError(401, "not_authenticated"),
      "POST /api/v1/auth/login": () => {
        attempt += 1;
        return attempt === 1
          ? apiError(
              401,
              "invalid_credentials",
              "Invalid e-mail or password, or the account is temporarily locked.",
            )
          : apiError(
              429,
              "rate_limited",
              "Too many requests",
              { retry_after_seconds: 120 },
              { "Retry-After": "120" },
            );
      },
    });
    const { router } = renderApp("/sign-in");
    await userEvent.type(await screen.findByLabelText("E-mail address"), "sam@example.test");
    await userEvent.type(screen.getByLabelText("Password"), "wrong password!!");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText(/Invalid e-mail or password/)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/sign-in");
    expect(screen.getByLabelText("Password")).toHaveValue("");
    await userEvent.type(screen.getByLabelText("Password"), "another try!!");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText(/Try again in 2 minutes/)).toBeInTheDocument();
  });

  it("offers a new confirmation e-mail when the address is unverified", async () => {
    const server = mockApi({
      "GET /api/v1/auth/me": () => apiError(401, "not_authenticated"),
      "POST /api/v1/auth/login": () =>
        apiError(403, "email_not_verified", "Confirm your e-mail address first."),
      "POST /api/v1/auth/verify-email/resend": () =>
        json(202, { status: "accepted", message: "ok" }),
    });
    renderApp("/sign-in");
    await userEvent.type(await screen.findByLabelText("E-mail address"), "new@example.test");
    await userEvent.type(screen.getByLabelText("Password"), "a long password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await userEvent.click(
      await screen.findByRole("button", { name: "Send a new confirmation e-mail" }),
    );
    expect(await screen.findByText(/a new confirmation link is on its way/)).toBeInTheDocument();
    expect(server.calls("POST /api/v1/auth/verify-email/resend")[0]?.body).toEqual({
      email: "new@example.test",
    });
  });

  it("completes the MFA step with a TOTP code, sending the pending session's CSRF token", async () => {
    let stage: "anon" | "pending" | "full" = "anon";
    const server = mockApi({
      "GET /api/v1/auth/me": () =>
        stage === "full"
          ? json(200, makeMe())
          : stage === "pending"
            ? apiError(401, "mfa_required", "Complete two-factor authentication first.")
            : apiError(401, "not_authenticated"),
      "POST /api/v1/auth/login": () => {
        stage = "pending";
        return json(200, { mfa_required: true, csrf_token: "csrf-pending" });
      },
      "POST /api/v1/auth/login/mfa": (request) => {
        if ((request.body as { code?: string }).code !== "123456") {
          return apiError(401, "invalid_mfa_code", "That code is not valid.");
        }
        stage = "full";
        return json(200, { csrf_token: "csrf-full" });
      },
      "GET /api/v1/orgs/:org": () =>
        json(200, {
          id: ORG_A,
          name: "Acme Hardware",
          slug: "acme-hardware",
          plan: "free",
          created_at: "2026-11-01T00:00:00Z",
          role: "owner",
        }),
    });
    const { router } = renderApp("/sign-in");
    await userEvent.type(await screen.findByLabelText("E-mail address"), "sam@example.test");
    await userEvent.type(screen.getByLabelText("Password"), "a long password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(
      await screen.findByRole("heading", { name: "Two-factor authentication" }),
    ).toBeInTheDocument();
    const codeInput = await screen.findByLabelText("Authentication code");
    expect(codeInput).toHaveAttribute("autocomplete", "one-time-code");
    expect(codeInput).toHaveAttribute("inputmode", "numeric");
    await userEvent.type(codeInput, "000000");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByText("That code is not valid.")).toBeInTheDocument();
    expect(screen.getByLabelText("Authentication code")).toHaveFocus();

    await userEvent.type(screen.getByLabelText("Authentication code"), "123 456");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/orgs/${ORG_A}/onboarding`));
    const mfaCalls = server.calls("POST /api/v1/auth/login/mfa");
    expect(mfaCalls.at(-1)?.headers.get("X-CSRF-Token")).toBe("csrf-pending");
    expect(mfaCalls.at(-1)?.body).toEqual({ code: "123456" });
  });

  it("accepts a recovery code instead", async () => {
    const server = mockApi({
      "GET /api/v1/auth/me": () => apiError(401, "mfa_required"),
      "POST /api/v1/auth/login/mfa": () =>
        apiError(401, "invalid_mfa_code", "That code is not valid."),
    });
    renderApp("/mfa");
    await userEvent.click(
      await screen.findByRole("button", { name: "Use a recovery code instead" }),
    );
    await userEvent.type(screen.getByLabelText("Recovery code"), " abcde-12345 ");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    await screen.findByText("That code is not valid.");
    expect(server.calls("POST /api/v1/auth/login/mfa")[0]?.body).toEqual({
      recovery_code: "abcde-12345",
    });
  });

  it("sends the user back to sign-in with an explanation when the session expires mid-use", async () => {
    let expired = false;
    mockApi({
      "GET /api/v1/auth/me": () =>
        expired ? apiError(401, "not_authenticated") : json(200, makeMe()),
      "GET /api/v1/orgs/:org": () => {
        expired = true;
        return apiError(401, "not_authenticated", "Sign in to continue.");
      },
    });
    const { router } = renderApp(`/orgs/${ORG_A}/settings/organisation`);
    expect(
      await screen.findByText("Your session ended. Sign in again to continue."),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/sign-in");
    expect(router.state.location.search).toContain("next=");
  });

  it("explains an unreachable API instead of a blank page", async () => {
    mockApi({ "GET /api/v1/auth/me": () => apiError(503, "database_unavailable") });
    renderApp(`/orgs/${ORG_A}`);
    expect(
      await screen.findByRole("heading", { name: "Stockwright can't be reached" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/temporarily unavailable/)).toBeInTheDocument();
  });

  it("signs out from the user menu", async () => {
    let signedIn = true;
    const server = mockApi({
      "GET /api/v1/auth/me": () =>
        signedIn ? json(200, makeMe()) : apiError(401, "not_authenticated"),
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return json(204, null);
      },
      "GET /api/v1/orgs/:org": () =>
        json(200, {
          id: ORG_A,
          name: "Acme Hardware",
          slug: "acme-hardware",
          plan: "free",
          created_at: "2026-11-01T00:00:00Z",
          role: "owner",
        }),
    });
    const { router } = renderApp(`/orgs/${ORG_A}/settings/organisation`);
    await userEvent.click(await screen.findByRole("button", { name: "Account: Sam Rivera" }));
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByText("You've signed out.")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/sign-in");
    expect(router.state.location.search).toBe("");
    expect(server.calls("POST /api/v1/auth/logout")[0]?.headers.get("X-CSRF-Token")).toBe(
      "csrf-from-me",
    );
  });
});

/** Product areas in navigation order (src/app/routes.tsx); every role sees them. */
const PRODUCT_LINKS = ["Get started", "Data", "Evidence", "Forecasts", "Orders", "Models"];

describe("app shell and navigation", () => {
  function setup(role: "owner" | "admin" | "analyst" | "viewer") {
    mockApi({
      "GET /api/v1/auth/me": () =>
        json(200, makeMe([membership(ORG_A, role), membership(ORG_B, "viewer")])),
      "GET /api/v1/orgs/:org": (_r, p) =>
        json(200, {
          id: p.org,
          name: "Acme Hardware",
          slug: "acme-hardware",
          plan: "free",
          created_at: "2026-11-01T00:00:00Z",
          role,
        }),
      "GET /api/v1/orgs/:org/members": () => json(200, MEMBERS),
    });
    return renderApp(`/orgs/${ORG_A}`);
  }

  it("has landmarks, a skip link and lands on the first product screen", async () => {
    const { router } = setup("owner");
    expect(
      await screen.findByRole("heading", { level: 1, name: "Get started" }),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/orgs/${ORG_A}/onboarding`);
    expect(screen.getByRole("link", { name: "Skip to main content" })).toHaveAttribute(
      "href",
      "#main",
    );
    expect(screen.getByRole("banner")).toBeInTheDocument();
    expect(screen.getByRole("main")).toHaveAttribute("id", "main");
    const nav = screen.getByRole("navigation", { name: "Organisation" });
    expect(within(nav).getByRole("link", { name: "Get started" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(document.title).toBe("Get started · Acme Hardware · Stockwright");
  });

  it("shows owners the product screens and every settings page", async () => {
    setup("owner");
    const nav = await screen.findByRole("navigation", { name: "Organisation" });
    const labels = within(nav)
      .getAllByRole("link")
      .map((link) => link.textContent);
    expect(labels).toEqual([
      ...PRODUCT_LINKS,
      "Organisation",
      "Members",
      "Invitations",
      "API keys",
      "Billing",
      "Audit log",
      "Data export",
      "Delete organisation",
    ]);
  });

  it("hides admin and owner pages from viewers", async () => {
    setup("viewer");
    const nav = await screen.findByRole("navigation", { name: "Organisation" });
    expect(
      within(nav)
        .getAllByRole("link")
        .map((link) => link.textContent),
    ).toEqual([...PRODUCT_LINKS, "Organisation", "Members"]);
    expect(screen.queryByRole("heading", { name: "Rename" })).not.toBeInTheDocument();
  });

  it("explains, rather than shows, a page the role can't use when reached by URL", async () => {
    mockApi({
      "GET /api/v1/auth/me": () => json(200, makeMe([membership(ORG_A, "analyst")])),
    });
    renderApp(`/orgs/${ORG_A}/settings/api-keys`);
    expect(await screen.findByText("Not available with your role")).toBeInTheDocument();
    expect(
      screen.getByText(/You need the Admin role or higher to manage API keys/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create API key" })).not.toBeInTheDocument();
  });

  it("does not reveal organisations the user doesn't belong to", async () => {
    mockApi({ "GET /api/v1/auth/me": () => json(200, makeMe([membership(ORG_A, "owner")])) });
    renderApp(`/orgs/${ORG_B}/settings/members`);
    expect(
      await screen.findByRole("heading", { name: "Organisation not found" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Organisation" })).not.toBeInTheDocument();
  });

  it("switches organisation keeping the section but nothing specific to the old one", async () => {
    setup("owner");
    await userEvent.click(await screen.findByRole("link", { name: "Members" }));
    await screen.findByRole("heading", { level: 1, name: "Members" });
    await userEvent.click(screen.getByRole("button", { name: /Organisation: Acme Hardware/ }));
    const other = screen.getByRole("link", { name: /Birch Books/ });
    expect(other).toHaveAttribute("href", `/orgs/${ORG_B}/settings/members`);
    expect(screen.getByRole("link", { name: /Acme Hardware/ })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("moves focus to the new page heading after navigation", async () => {
    setup("owner");
    await userEvent.click(await screen.findByRole("link", { name: "Members" }));
    const heading = await screen.findByRole("heading", { level: 1, name: "Members" });
    await waitFor(() => expect(heading).toHaveFocus());
  });

  it("sends the root to the last-used organisation", async () => {
    window.localStorage.setItem("sw.last-org", ORG_B);
    mockApi({
      "GET /api/v1/auth/me": () =>
        json(200, makeMe([membership(ORG_A, "owner"), membership(ORG_B, "viewer")])),
      "GET /api/v1/orgs/:org": (_r, p) =>
        json(200, {
          id: p.org,
          name: "Birch Books",
          slug: "birch-books",
          plan: "free",
          created_at: "2026-11-01T00:00:00Z",
          role: "viewer",
        }),
    });
    const { router } = renderApp("/");
    await waitFor(() => expect(router.state.location.pathname).toBe(`/orgs/${ORG_B}/onboarding`));
  });

  it("lists organisations, and offers to create one when there are none", async () => {
    mockApi({ "GET /api/v1/auth/me": () => json(200, makeMe([])) });
    const { router } = renderApp("/");
    expect(
      await screen.findByText("You're not a member of any organisation yet"),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/orgs");
  });
});
