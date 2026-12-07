import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { latestForecast, page, proposalDetail, upload } from "../features/product/fixtures";
import { ORG_A, ORG_B, makeMe, membership } from "../test/fixtures";
import { apiError, json, mockApi, type Handler } from "../test/mockApi";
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

describe("switching organisation remounts the page", () => {
  const orgs = [membership(ORG_A, "owner"), membership(ORG_B, "owner")];

  it("shows the new organisation's name in the rename field and sends nothing on Save", async () => {
    const server = mockApi({
      "GET /api/v1/auth/me": () => json(200, makeMe(orgs)),
      "PATCH /api/v1/orgs/:org": (request, p) =>
        json(200, {
          id: p.org,
          name: (request.body as { name: string }).name,
          slug: "renamed",
          plan: "free",
          created_at: "2026-11-01T00:00:00Z",
        }),
    });
    renderApp(`/orgs/${ORG_A}/settings/organisation`);
    expect(await screen.findByLabelText("Organisation name")).toHaveValue("Acme Hardware");

    await userEvent.click(screen.getByRole("button", { name: /Organisation: Acme Hardware/ }));
    await userEvent.click(screen.getByRole("link", { name: /Birch Books/ }));
    await screen.findByRole("button", { name: /Organisation: Birch Books/ });

    expect(screen.getByLabelText("Organisation name")).toHaveValue("Birch Books");
    await userEvent.click(screen.getByRole("button", { name: "Save name" }));
    expect(server.calls("PATCH /api/v1/orgs/:org")).toHaveLength(0);
  });

  it("starts the new organisation's proposals at the first page", async () => {
    const server = mockApi({
      "GET /api/v1/auth/me": () => json(200, makeMe(orgs)),
      "GET /api/v1/orgs/:org/members": () => json(200, MEMBERS),
      "GET /api/v1/orgs/:org/order-proposals": (request, p) => {
        const query = new URLSearchParams(request.search);
        const offset = Number(query.get("offset") ?? 0);
        const limit = Number(query.get("limit") ?? 50);
        const total = p.org === ORG_A ? 120 : 5;
        const count = Math.max(0, Math.min(limit, total - offset));
        const prefix = p.org === ORG_A ? "aaaaaaaa" : "bbbbbbbb";
        const items = Array.from({ length: count }, (_, i) =>
          proposalDetail({
            id: `${prefix}-0000-4000-8000-${String(offset + i).padStart(12, "0")}`,
          }),
        );
        return json(200, page(items, total, offset, limit));
      },
    });
    renderApp(`/orgs/${ORG_A}/orders`);
    await screen.findAllByRole("rowheader");
    for (const expected of ["21", "41"]) {
      const next = screen.getByRole("button", { name: /Next/ });
      await waitFor(() => expect(next).not.toHaveAttribute("aria-disabled", "true"));
      await userEvent.click(next);
      const nav = screen.getByRole("navigation", { name: /Proposals pagination/ });
      await waitFor(() => expect(nav.textContent).toContain(`${expected}–`));
    }

    await userEvent.click(screen.getByRole("button", { name: /Organisation: Acme Hardware/ }));
    await userEvent.click(screen.getByRole("link", { name: /Birch Books/ }));
    await waitFor(() => expect(screen.getAllByRole("rowheader")).toHaveLength(5));
    const orgBCalls = server
      .calls("GET /api/v1/orgs/:org/order-proposals")
      .filter((call) => call.path.includes(ORG_B));
    expect(orgBCalls.length).toBeGreaterThan(0);
    for (const call of orgBCalls) {
      expect(new URLSearchParams(call.search).get("offset") ?? "0").toBe("0");
    }
    expect(screen.queryByText("No proposals yet.")).not.toBeInTheDocument();
  });

  // Each list keeps its previous page as placeholder data while the next one loads. That must never carry
  // one organisation's rows into another's page: org A answers at once, org B's request is held open, and
  // while it is in flight nothing of org A's may be on screen under org B's header.
  const ACME_ONLY_ID = "aaaa0000-0000-4000-8000-00000000000a";
  it.each<{
    section: string;
    route: string;
    path: string;
    marker: string;
    body: unknown;
    empty: unknown;
  }>([
    {
      section: "proposals",
      route: "orders",
      path: "order-proposals",
      marker: ACME_ONLY_ID,
      body: page([proposalDetail({ id: ACME_ONLY_ID })]),
      empty: page([]),
    },
    {
      section: "audit log",
      route: "settings/audit",
      path: "audit",
      marker: "acme-only-action",
      body: {
        entries: [
          {
            id: 42,
            action: "acme-only-action",
            actor_user_id: null,
            actor_api_key_id: null,
            target_type: "organization",
            target_id: ORG_A,
            ip: null,
            details: {},
            created_at: "2026-12-01T10:00:00Z",
          },
        ],
        next_before: null,
      },
      empty: { entries: [], next_before: null },
    },
    {
      section: "uploads",
      route: "data",
      path: "uploads",
      marker: "acme-only-orders.csv",
      body: page([upload({ id: ACME_ONLY_ID, filename: "acme-only-orders.csv" })]),
      empty: page([]),
    },
    {
      section: "forecasts",
      route: "forecasts",
      path: "forecasts/latest",
      marker: "ACME-ONLY-SKU",
      body: latestForecast({
        items: [
          {
            sku: "ACME-ONLY-SKU",
            recent_weekly_mean: 3,
            next_week: { p10: 1, p50: 3, p90: 6 },
            horizon_expected_total: 24,
          },
        ],
        total: 1,
      }),
      empty: page([]),
    },
  ])(
    "shows none of the old organisation's $section while the new one loads",
    async ({ route, path, marker, body, empty }) => {
      let releaseB: () => void = () => undefined;
      const list: Handler = (_request, p) =>
        p.org === ORG_A
          ? json(200, body)
          : new Promise((resolve) => {
              releaseB = () => resolve(json(200, empty));
            });
      mockApi({
        "GET /api/v1/auth/me": () => json(200, makeMe(orgs)),
        "GET /api/v1/orgs/:org/members": () => json(200, MEMBERS),
        [`GET /api/v1/orgs/:org/${path}`]: list,
      });
      renderApp(`/orgs/${ORG_A}/${route}`);
      const main = () => screen.getByRole("main");
      await waitFor(() => expect(main().innerHTML).toContain(marker));

      await userEvent.click(screen.getByRole("button", { name: /Organisation: Acme Hardware/ }));
      await userEvent.click(screen.getByRole("link", { name: /Birch Books/ }));
      await screen.findByRole("button", { name: /Organisation: Birch Books/ });

      expect(main().innerHTML).not.toContain(marker);
      for (const link of within(main()).queryAllByRole("link")) {
        expect(link.getAttribute("href") ?? "").not.toContain(ACME_ONLY_ID);
      }
      await act(async () => releaseB());
      expect(main().innerHTML).not.toContain(marker);
    },
  );
});
