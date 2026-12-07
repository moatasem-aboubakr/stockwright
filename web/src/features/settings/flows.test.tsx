import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Role } from "../../api/types";
import { ORG_A, ORG_B, USER_ID, makeMe, membership } from "../../test/fixtures";
import { apiError, json, mockApi, type Handler } from "../../test/mockApi";
import { renderApp } from "../../test/render";
import { useBrowserTimeZone } from "../../test/timezone";

function signedIn(
  role: Role,
  routes: Record<string, Handler> = {},
  orgs = [membership(ORG_A, role)],
) {
  return mockApi({ "GET /api/v1/auth/me": () => json(200, makeMe(orgs)), ...routes });
}

const KEY = {
  id: "key-1",
  name: "Nightly POS export",
  prefix: "abcd1234",
  scopes: ["ingest:write"],
  created_at: "2026-11-02T10:00:00Z",
  last_used_at: null,
  revoked_at: null,
};

describe("API keys", () => {
  it("creates a key and shows the secret exactly once", async () => {
    const keys = [KEY];
    const server = signedIn("admin", {
      "GET /api/v1/orgs/:org/api-keys": () => json(200, keys),
      "POST /api/v1/orgs/:org/api-keys": (request) => {
        const body = request.body as { name: string; scopes: string[] };
        const created = {
          ...KEY,
          id: "key-2",
          name: body.name,
          scopes: body.scopes,
          prefix: "efgh5678",
        };
        keys.push(created);
        return json(201, { ...created, key: "sw_efgh5678_s3cr3t-value" });
      },
    });
    renderApp(`/orgs/${ORG_A}/settings/api-keys`);
    expect(
      await screen.findByRole("rowheader", { name: "Nightly POS export" }),
    ).toBeInTheDocument();
    expect(screen.getByText("sw_abcd1234_…")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Create API key" }));
    const dialog = screen.getByRole("dialog", { name: "Create API key" });
    await userEvent.click(within(dialog).getByRole("checkbox", { name: /Ingest/ }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Create key" }));
    // Both problems: inline next to their fields, and in the focused summary with links to the fields.
    const summary = within(dialog).getByRole("group", { name: "There are 2 problems" });
    expect(summary).toHaveFocus();
    expect(within(dialog).getAllByText(/Give the key a name/)).toHaveLength(2);
    expect(within(dialog).getAllByText(/Choose at least one scope\./)).toHaveLength(2);
    await userEvent.click(
      within(summary).getByRole("link", { name: /^Name: Give the key a name/ }),
    );
    expect(within(dialog).getByLabelText("Name")).toHaveFocus();
    await userEvent.click(
      within(summary).getByRole("link", { name: /: Choose at least one scope\.$/ }),
    );
    expect(within(dialog).getAllByRole("checkbox")[0]).toHaveFocus();

    await userEvent.type(within(dialog).getByLabelText("Name"), "Warehouse sync");
    await userEvent.click(within(dialog).getByRole("checkbox", { name: /Read/ }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Create key" }));

    const reveal = await screen.findByRole("dialog", { name: "Copy your new API key" });
    expect(within(reveal).getByLabelText("API key “Warehouse sync”")).toHaveValue(
      "sw_efgh5678_s3cr3t-value",
    );
    const post = server.calls("POST /api/v1/orgs/:org/api-keys")[0];
    expect(post?.body).toEqual({ name: "Warehouse sync", scopes: ["read"] });
    expect(post?.headers.get("X-CSRF-Token")).toBe("csrf-from-me");
    await userEvent.click(within(reveal).getByRole("button", { name: "I've stored the key" }));
    expect(screen.queryByDisplayValue("sw_efgh5678_s3cr3t-value")).not.toBeInTheDocument();
    expect(await screen.findByRole("rowheader", { name: "Warehouse sync" })).toBeInTheDocument();
  });

  it("explains plan limits", async () => {
    signedIn("owner", {
      "GET /api/v1/orgs/:org/api-keys": () => json(200, [KEY]),
      "POST /api/v1/orgs/:org/api-keys": () =>
        apiError(403, "plan_limit_exceeded", "Your plan allows 1 api keys; upgrade to add more.", {
          entitlement: "api_keys",
          limit: 1,
          current: 1,
          requested: 1,
        }),
    });
    renderApp(`/orgs/${ORG_A}/settings/api-keys`);
    await userEvent.click(await screen.findByRole("button", { name: "Create API key" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Name"), "Second");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create key" }));
    expect(await within(dialog).findByText("Plan limit reached")).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "See plans" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/settings/billing`,
    );
  });

  it("revokes a key after confirmation", async () => {
    let revoked = false;
    const server = signedIn("admin", {
      "GET /api/v1/orgs/:org/api-keys": () =>
        json(200, [{ ...KEY, revoked_at: revoked ? "2026-12-07T10:00:00Z" : null }]),
      "DELETE /api/v1/orgs/:org/api-keys/:key": () => {
        revoked = true;
        return json(204, null);
      },
    });
    renderApp(`/orgs/${ORG_A}/settings/api-keys`);
    await userEvent.click(await screen.findByRole("button", { name: "Revoke Nightly POS export" }));
    await userEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", { name: "Revoke key" }),
    );
    expect(await screen.findByText("Revoked")).toBeInTheDocument();
    expect(server.calls("DELETE /api/v1/orgs/:org/api-keys/:key")[0]?.path).toBe(
      `/api/v1/orgs/${ORG_A}/api-keys/key-1`,
    );
  });
});

describe("session expiry inside a confirmation", () => {
  it("sends a 401 from a dialog's direct API call to sign-in, keeping the way back", async () => {
    let expired = false;
    const server = mockApi({
      "GET /api/v1/auth/me": () =>
        expired
          ? apiError(401, "not_authenticated", "Sign in to continue.")
          : json(200, makeMe([membership(ORG_A, "admin")])),
      "GET /api/v1/orgs/:org/api-keys": () => json(200, [KEY]),
      "DELETE /api/v1/orgs/:org/api-keys/:key": () => {
        expired = true;
        return apiError(401, "not_authenticated", "Sign in to continue.");
      },
    });
    const { router } = renderApp(`/orgs/${ORG_A}/settings/api-keys`);
    await userEvent.click(await screen.findByRole("button", { name: "Revoke Nightly POS export" }));
    await userEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", { name: "Revoke key" }),
    );
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/sign-in");
    expect(router.state.location.search).toBe(
      `?next=${encodeURIComponent(`/orgs/${ORG_A}/settings/api-keys`)}`,
    );
    expect(screen.getByText("Your session ended. Sign in again to continue.")).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(server.calls("DELETE /api/v1/orgs/:org/api-keys/:key")).toHaveLength(1);
  });

  it("keeps other refusals inside the dialog", async () => {
    mockApi({
      "GET /api/v1/auth/me": () => json(200, makeMe([membership(ORG_A, "admin")])),
      "GET /api/v1/orgs/:org/api-keys": () => json(200, [KEY]),
      "DELETE /api/v1/orgs/:org/api-keys/:key": () =>
        apiError(403, "forbidden", "You can't revoke this key."),
    });
    const { router } = renderApp(`/orgs/${ORG_A}/settings/api-keys`);
    await userEvent.click(await screen.findByRole("button", { name: "Revoke Nightly POS export" }));
    const dialog = screen.getByRole("alertdialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Revoke key" }));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/orgs/${ORG_A}/settings/api-keys`);
  });
});

const BILLING = {
  plan: "free",
  status: "active",
  current_period_end: null,
  cancel_at_period_end: false,
  billing_available: true,
  has_billing_account: false,
  entitlements: { skus: 500, members: 2, backtests_per_month: 10, api_keys: 1 },
  usage: { skus: 420, members: 2, backtests_per_month: 3, api_keys: 0 },
  metered: { backtest_runs: 3, forecast_runs: 5, rows_ingested: 12000 },
  period: "2026-12-01",
};

describe("billing", () => {
  it("shows limits and handles billing being unavailable when starting checkout", async () => {
    const server = signedIn("owner", {
      "GET /api/v1/orgs/:org/billing": () => json(200, BILLING),
      "POST /api/v1/orgs/:org/billing/checkout": () =>
        apiError(503, "billing_unavailable", "Billing is not configured."),
    });
    renderApp(`/orgs/${ORG_A}/settings/billing`);
    expect(await screen.findByRole("meter", { name: "SKUs" })).toHaveAttribute(
      "aria-valuetext",
      "420 of 500 SKUs",
    );
    expect(screen.getByRole("meter", { name: "Members" }).closest(".sw-meter")).toHaveClass(
      "sw-meter--danger",
    );
    expect(screen.getByText("12,000")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Upgrade to Team" }));
    expect(
      await screen.findByText(/Online billing isn't available on this server right now/),
    ).toBeInTheDocument();
    expect(server.calls("POST /api/v1/orgs/:org/billing/checkout")[0]?.body).toEqual({
      plan: "team",
    });
  });

  it("shows the usage period's first day for a browser west of UTC", async () => {
    useBrowserTimeZone("America/Los_Angeles");
    signedIn("owner", { "GET /api/v1/orgs/:org/billing": () => json(200, BILLING) });
    renderApp(`/orgs/${ORG_A}/settings/billing`);
    const expected = new Intl.DateTimeFormat(undefined, {
      dateStyle: "medium",
      timeZone: "UTC",
    }).format(new Date(Date.UTC(2026, 11, 1)));
    expect(await screen.findByText(`Since ${expected}.`)).toBeInTheDocument();
  });

  it("disables plan changes when the server has no billing provider", async () => {
    signedIn("owner", {
      "GET /api/v1/orgs/:org/billing": () => json(200, { ...BILLING, billing_available: false }),
    });
    renderApp(`/orgs/${ORG_A}/settings/billing`);
    expect(
      await screen.findByText("Online billing isn't enabled on this server"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Upgrade/ })).not.toBeInTheDocument();
  });

  it("lets admins see billing but only owners change it", async () => {
    signedIn("admin", { "GET /api/v1/orgs/:org/billing": () => json(200, BILLING) });
    renderApp(`/orgs/${ORG_A}/settings/billing`);
    expect(
      await screen.findByText("Only owners can change the plan or payment details."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Upgrade/ })).not.toBeInTheDocument();
  });

  it("sends live subscriptions to the portal and only follows https redirects", async () => {
    signedIn("owner", {
      "GET /api/v1/orgs/:org/billing": () =>
        json(200, {
          ...BILLING,
          plan: "team",
          has_billing_account: true,
          current_period_end: "2027-01-01T00:00:00Z",
        }),
      "POST /api/v1/orgs/:org/billing/portal": () =>
        json(200, { url: "http://evil.example/portal" }),
    });
    renderApp(`/orgs/${ORG_A}/settings/billing`);
    expect(await screen.findByText("Renews on")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Upgrade/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Manage subscription" }));
    expect(await screen.findByText(/address we won't open/)).toBeInTheDocument();
  });

  it("confirms the return from checkout", async () => {
    signedIn("owner", { "GET /api/v1/orgs/:org/billing": () => json(200, BILLING) });
    renderApp(`/orgs/${ORG_A}/settings/billing?checkout=success`);
    expect(
      await screen.findByText("Thanks, your subscription is being set up"),
    ).toBeInTheDocument();
  });
});

describe("audit log", () => {
  it("pages backwards with the cursor and names actors", async () => {
    const entry = (id: number) => ({
      id,
      action: "member.role_changed",
      actor_user_id: USER_ID,
      actor_api_key_id: null,
      target_type: "user",
      target_id: "u-2",
      ip: "203.0.113.5",
      details: { from: "viewer", to: "analyst" },
      created_at: "2026-12-01T10:00:00Z",
    });
    const server = signedIn("admin", {
      "GET /api/v1/orgs/:org/members": () =>
        json(200, [
          {
            user_id: USER_ID,
            email: "sam@example.test",
            display_name: "Sam Rivera",
            role: "admin",
            joined_at: "2026-11-01T00:00:00Z",
          },
        ]),
      "GET /api/v1/orgs/:org/audit": (request) => {
        const before = new URLSearchParams(request.search).get("before");
        if (before === null)
          return json(200, {
            entries: Array.from({ length: 50 }, (_, i) => entry(120 - i)),
            next_before: 71,
          });
        return json(200, { entries: [entry(70)], next_before: null });
      },
    });
    renderApp(`/orgs/${ORG_A}/settings/audit`);
    expect(
      await screen.findByRole("navigation", { name: "Audit log pagination" }),
    ).toHaveTextContent("1–50");
    expect((await screen.findAllByText("Sam Rivera")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Member role changed")).toHaveLength(50);
    await userEvent.click(screen.getByRole("button", { name: "Older" }));
    await waitFor(() => expect(screen.getAllByText("Member role changed")).toHaveLength(1));
    expect(screen.getByRole("navigation", { name: "Audit log pagination" })).toHaveTextContent(
      "51–51",
    );
    expect(server.calls("GET /api/v1/orgs/:org/audit").at(-1)?.search).toContain("before=71");
    expect(screen.getByRole("button", { name: "Older" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Newer" }));
    await waitFor(() => expect(screen.getAllByText("Member role changed")).toHaveLength(50));
  });
});

describe("data export", () => {
  it("requests an export, follows the job and offers the download", async () => {
    let polls = 0;
    const job = (status: string) => ({
      id: "job-1",
      kind: "export_org",
      status,
      attempts: 0,
      max_attempts: 3,
      error: null,
      result: null,
      created_at: "2026-12-07T10:00:00Z",
      started_at: null,
      finished_at: status === "succeeded" ? "2026-12-07T10:00:05Z" : null,
    });
    const server = signedIn("owner", {
      "POST /api/v1/orgs/:org/export": () => json(202, job("queued")),
      "GET /api/v1/orgs/:org/jobs/:job": () => {
        polls += 1;
        return json(200, job(polls > 1 ? "succeeded" : "running"));
      },
    });
    renderApp(`/orgs/${ORG_A}/settings/export`);
    await userEvent.click(await screen.findByRole("button", { name: "Request export" }));
    expect(await screen.findByText("Preparing")).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: "Download ZIP" }, { timeout: 4000 }),
    ).toBeInTheDocument();
    expect(window.localStorage.getItem(`sw.export-job:${ORG_A}`)).toBe("job-1");
    expect(server.calls("POST /api/v1/orgs/:org/export")[0]?.path).toBe(
      `/api/v1/orgs/${ORG_A}/export`,
    );
  });

  it("is owner-only", async () => {
    signedIn("admin");
    renderApp(`/orgs/${ORG_A}/settings/export`);
    expect(await screen.findByText(/You need the Owner role to export/)).toBeInTheDocument();
  });
});

describe("organisation deletion", () => {
  it("requires typing the identifier and the password, and returns to the organisation list", async () => {
    let deleted = false;
    const server = signedIn("owner", {
      "GET /api/v1/auth/me": () =>
        json(
          200,
          makeMe(
            deleted
              ? [membership(ORG_B, "viewer")]
              : [membership(ORG_A, "owner"), membership(ORG_B, "viewer")],
          ),
        ),
      "DELETE /api/v1/orgs/:org": () => {
        deleted = true;
        return json(202, {
          id: "job-9",
          kind: "delete_org",
          status: "queued",
          attempts: 0,
          max_attempts: 3,
          error: null,
          result: null,
          created_at: "",
          started_at: null,
          finished_at: null,
        });
      },
    });
    const { router } = renderApp(`/orgs/${ORG_A}/settings/delete`);
    await userEvent.click(await screen.findByRole("button", { name: "Delete organisation" }));
    const dialog = screen.getByRole("alertdialog");
    const confirm = within(dialog).getByRole("button", { name: "Delete organisation" });
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText(/to confirm/), "acme-hardware");
    await userEvent.click(confirm);
    // The slug only guards against mistakes; a stolen session must also know the password.
    expect(await within(dialog).findAllByText("Enter your password.")).not.toHaveLength(0);
    expect(server.calls("DELETE /api/v1/orgs/:org")).toHaveLength(0);
    await userEvent.type(within(dialog).getByLabelText("Your password"), "my password");
    await userEvent.click(confirm);
    await waitFor(() => expect(router.state.location.pathname).toBe("/orgs"));
    expect(server.calls("DELETE /api/v1/orgs/:org")[0]?.body).toEqual({
      confirm_slug: "acme-hardware",
      password: "my password",
    });
    expect(await screen.findByText("Acme Hardware is being deleted")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Acme Hardware/ })).not.toBeInTheDocument();
  });

  it("asks for the second factor when MFA is on and shows a wrong password next to the field", async () => {
    let attempts = 0;
    const server = signedIn("owner", {
      "GET /api/v1/auth/me": () =>
        json(200, makeMe([membership(ORG_A, "owner")], { mfa_enabled: true })),
      "DELETE /api/v1/orgs/:org": () => {
        attempts += 1;
        return apiError(400, "invalid_password", "The password is incorrect.");
      },
    });
    renderApp(`/orgs/${ORG_A}/settings/delete`);
    await userEvent.click(await screen.findByRole("button", { name: "Delete organisation" }));
    const dialog = screen.getByRole("alertdialog");
    await userEvent.type(within(dialog).getByLabelText(/to confirm/), "acme-hardware");
    await userEvent.type(within(dialog).getByLabelText("Your password"), "wrong password");
    await userEvent.type(
      within(dialog).getByLabelText("Authentication or recovery code"),
      "123456",
    );
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete organisation" }));
    expect(await within(dialog).findAllByText("The password is incorrect.")).not.toHaveLength(0);
    expect(attempts).toBe(1);
    expect(server.calls("DELETE /api/v1/orgs/:org")[0]?.body).toEqual({
      confirm_slug: "acme-hardware",
      password: "wrong password",
      code: "123456",
    });
  });
});

describe("members and invitations", () => {
  const members = [
    {
      user_id: USER_ID,
      email: "sam@example.test",
      display_name: "Sam Rivera",
      role: "owner",
      joined_at: "2026-11-01T00:00:00Z",
    },
    {
      user_id: "u-2",
      email: "lee@example.test",
      display_name: "Lee Chen",
      role: "analyst",
      joined_at: "2026-11-05T00:00:00Z",
    },
  ];

  it("changes a role and transfers ownership with confirmation", async () => {
    const server = signedIn("owner", {
      "GET /api/v1/orgs/:org/members": () => json(200, members),
      "PATCH /api/v1/orgs/:org/members/:user": (request) => json(200, request.body),
    });
    renderApp(`/orgs/${ORG_A}/settings/members`);
    const select = await screen.findByRole("combobox", { name: "Role of Lee Chen" });
    // The only owner can't change their own role or leave.
    expect(screen.queryByRole("combobox", { name: "Role of Sam Rivera" })).not.toBeInTheDocument();
    expect(screen.getByText("Only owner")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Leave" })).not.toBeInTheDocument();

    await userEvent.selectOptions(select, "admin");
    await waitFor(() =>
      expect(server.calls("PATCH /api/v1/orgs/:org/members/:user")).toHaveLength(1),
    );
    expect(server.calls("PATCH /api/v1/orgs/:org/members/:user")[0]?.body).toEqual({
      role: "admin",
    });

    await userEvent.selectOptions(select, "owner");
    const dialog = screen.getByRole("alertdialog", { name: "Make Lee Chen an owner?" });
    expect(within(dialog).getByRole("checkbox", { name: /Change my role to Admin/ })).toBeChecked();
    await userEvent.click(within(dialog).getByRole("button", { name: "Transfer ownership" }));
    await waitFor(() =>
      expect(server.calls("PATCH /api/v1/orgs/:org/members/:user")).toHaveLength(3),
    );
    const [, promote, stepDown] = server.calls("PATCH /api/v1/orgs/:org/members/:user");
    expect(promote?.path).toBe(`/api/v1/orgs/${ORG_A}/members/u-2`);
    expect(promote?.body).toEqual({ role: "owner" });
    expect(stepDown?.path).toBe(`/api/v1/orgs/${ORG_A}/members/${USER_ID}`);
    expect(stepDown?.body).toEqual({ role: "admin" });
  });

  it("shows the server's refusal when a role change is rejected", async () => {
    signedIn("owner", {
      "GET /api/v1/orgs/:org/members": () => json(200, members),
      "PATCH /api/v1/orgs/:org/members/:user": () =>
        apiError(403, "forbidden", "Only an owner can grant, revoke or remove ownership."),
    });
    renderApp(`/orgs/${ORG_A}/settings/members`);
    await userEvent.selectOptions(
      await screen.findByRole("combobox", { name: "Role of Lee Chen" }),
      "viewer",
    );
    expect(await screen.findByText("The role wasn't changed")).toBeInTheDocument();
    expect(
      screen.getByText("Only an owner can grant, revoke or remove ownership."),
    ).toBeInTheDocument();
  });

  it("gives viewers a read-only list with a Leave action for themselves", async () => {
    signedIn("viewer", {
      "GET /api/v1/orgs/:org/members": () =>
        json(200, [
          { ...members[0], role: "owner", user_id: "u-owner" },
          { ...members[1], user_id: USER_ID, display_name: "Sam Rivera", role: "viewer" },
        ]),
    });
    renderApp(`/orgs/${ORG_A}/settings/members`);
    expect(await screen.findByRole("button", { name: "Leave" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Remove/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Invite people" })).not.toBeInTheDocument();
  });

  it("sends and revokes invitations; admins can't invite owners", async () => {
    const invites: {
      id: string;
      email: string;
      role: string;
      expires_at: string;
      created_at: string;
    }[] = [];
    const server = signedIn("admin", {
      "GET /api/v1/orgs/:org/invitations": () => json(200, invites),
      "POST /api/v1/orgs/:org/invitations": (request) => {
        const body = request.body as { email: string; role: string };
        if (body.email === "sam@example.test")
          return apiError(409, "already_member", "This person is already a member.");
        const invite = {
          id: "inv-1",
          ...body,
          expires_at: "2026-12-14T10:00:00Z",
          created_at: "2026-12-07T10:00:00Z",
        };
        invites.push(invite);
        return json(201, invite);
      },
      "DELETE /api/v1/orgs/:org/invitations/:id": () => {
        invites.pop();
        return json(204, null);
      },
    });
    renderApp(`/orgs/${ORG_A}/settings/invitations`);
    const role = await screen.findByLabelText("Role");
    expect(within(role).queryByRole("option", { name: "Owner" })).not.toBeInTheDocument();
    expect(await screen.findByText("No pending invitations.")).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("E-mail address"), "sam@example.test");
    await userEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(await screen.findByText("This person is already a member.")).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText("E-mail address"));
    await userEvent.type(screen.getByLabelText("E-mail address"), "kim@example.test");
    await userEvent.selectOptions(role, "viewer");
    await userEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(await screen.findByRole("rowheader", { name: "kim@example.test" })).toBeInTheDocument();
    expect(server.calls("POST /api/v1/orgs/:org/invitations").at(-1)?.body).toEqual({
      email: "kim@example.test",
      role: "viewer",
    });

    await userEvent.click(
      screen.getByRole("button", { name: "Revoke invitation for kim@example.test" }),
    );
    await userEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", { name: "Revoke invitation" }),
    );
    expect(await screen.findByText("No pending invitations.")).toBeInTheDocument();
  });
});

describe("organisation settings", () => {
  it("renames the organisation and updates the switcher", async () => {
    let name = "Acme Hardware";
    const server = signedIn("admin", {
      "GET /api/v1/auth/me": () => json(200, makeMe([{ ...membership(ORG_A, "admin"), name }])),
      "GET /api/v1/orgs/:org": () =>
        json(200, {
          id: ORG_A,
          name,
          slug: "acme-hardware",
          plan: "free",
          created_at: "2026-11-01T00:00:00Z",
          role: "admin",
        }),
      "PATCH /api/v1/orgs/:org": (request) => {
        name = (request.body as { name: string }).name;
        return json(200, {
          id: ORG_A,
          name,
          slug: "acme-hardware",
          plan: "free",
          created_at: "2026-11-01T00:00:00Z",
          role: "admin",
        });
      },
    });
    renderApp(`/orgs/${ORG_A}/settings/organisation`);
    const input = await screen.findByLabelText("Organisation name");
    await userEvent.clear(input);
    await userEvent.type(input, "Acme Tools");
    await userEvent.click(screen.getByRole("button", { name: "Save name" }));
    expect(await screen.findByText("Organisation renamed")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Organisation: Acme Tools/ })).toBeInTheDocument();
    expect(server.calls("PATCH /api/v1/orgs/:org")[0]?.body).toEqual({ name: "Acme Tools" });
  });

  it("creates an organisation and opens it", async () => {
    let orgs = [membership(ORG_A, "owner")];
    signedIn("owner", {
      "GET /api/v1/auth/me": () => json(200, makeMe(orgs)),
      "POST /api/v1/orgs": (request) => {
        orgs = [
          ...orgs,
          { ...membership(ORG_B, "owner"), name: (request.body as { name: string }).name },
        ];
        return json(201, {
          id: ORG_B,
          name: "Birch Books",
          slug: "birch-books",
          plan: "free",
          created_at: "2026-12-07T00:00:00Z",
          role: "owner",
        });
      },
      "GET /api/v1/orgs/:org": () =>
        json(200, {
          id: ORG_B,
          name: "Birch Books",
          slug: "birch-books",
          plan: "free",
          created_at: "2026-12-07T00:00:00Z",
          role: "owner",
        }),
    });
    const { router } = renderApp("/orgs/new");
    await userEvent.type(await screen.findByLabelText("Organisation name"), "Birch Books");
    await userEvent.click(screen.getByRole("button", { name: "Create organisation" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/orgs/${ORG_B}/onboarding`));
    expect(screen.queryByText("Organisation not found")).not.toBeInTheDocument();
  });
});
