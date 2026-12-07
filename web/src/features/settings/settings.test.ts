import { describe, expect, it } from "vitest";

import type { MemberView, Role } from "../../api/types";
import { auditActionLabel, auditDetailsText } from "./audit";
import { hasLiveSubscription } from "./BillingPage";
import { filenameFromDisposition, isJobActive } from "./DataExportPage";
import { memberPermissions } from "./MembersPage";

function member(id: string, role: Role): MemberView {
  return {
    user_id: id,
    role,
    email: `${id}@example.test`,
    display_name: id,
    joined_at: "2026-11-01T00:00:00Z",
  };
}

describe("memberPermissions (services/members.py rules)", () => {
  const owner = { userId: "me", role: "owner" as Role };
  const admin = { userId: "me", role: "admin" as Role };
  const viewer = { userId: "me", role: "viewer" as Role };

  it("protects the last owner from demotion and removal, including by themselves", () => {
    const self = memberPermissions(member("me", "owner"), owner, 1);
    expect(self).toMatchObject({ canChangeRole: false, canRemove: false, lastOwner: true });
    const withTwo = memberPermissions(member("me", "owner"), owner, 2);
    expect(withTwo).toMatchObject({ canChangeRole: true, canRemove: true });
  });

  it("lets only owners grant ownership or touch owners", () => {
    expect(memberPermissions(member("x", "analyst"), owner, 1).roleOptions).toContain("owner");
    expect(memberPermissions(member("x", "analyst"), admin, 1).roleOptions).not.toContain("owner");
    expect(memberPermissions(member("o", "owner"), admin, 2)).toMatchObject({
      canChangeRole: false,
      canRemove: false,
    });
    expect(memberPermissions(member("x", "viewer"), admin, 1)).toMatchObject({
      canChangeRole: true,
      canRemove: true,
    });
  });

  it("lets anyone leave but nothing more below admin", () => {
    expect(memberPermissions(member("me", "viewer"), viewer, 1)).toMatchObject({
      canChangeRole: false,
      canRemove: true,
      isSelf: true,
    });
    expect(memberPermissions(member("x", "analyst"), viewer, 1)).toMatchObject({
      canChangeRole: false,
      canRemove: false,
    });
  });
});

describe("audit labels", () => {
  it("humanises action codes", () => {
    expect(auditActionLabel("member.role_changed")).toBe("Member role changed");
    expect(auditActionLabel("api_key.created")).toBe("API key created");
    expect(auditActionLabel("auth.login_succeeded")).toBe("Signed in");
    expect(auditActionLabel("custom")).toBe("Custom");
  });

  it("summarises details", () => {
    expect(
      auditDetailsText({ from: "viewer", to: "admin", self: false, extra: { a: 1 }, none: null }),
    ).toBe('from: viewer · to: admin · self: false · extra: {"a":1} · none: —');
  });
});

describe("billing and export helpers", () => {
  const base = {
    plan: "team" as const,
    status: "active",
    current_period_end: null,
    cancel_at_period_end: false,
    billing_available: true,
    has_billing_account: true,
    entitlements: {},
    usage: {},
    metered: {},
    period: "2026-12-01",
  };

  it("detects a live subscription (Checkout must not create a second one)", () => {
    expect(hasLiveSubscription(base)).toBe(true);
    expect(hasLiveSubscription({ ...base, status: "canceled" })).toBe(false);
    expect(hasLiveSubscription({ ...base, plan: "free" })).toBe(false);
  });

  it("parses download file names safely", () => {
    expect(
      filenameFromDisposition(
        'attachment; filename="stockwright-export-acme-20261207.zip"',
        "x.zip",
      ),
    ).toBe("stockwright-export-acme-20261207.zip");
    expect(filenameFromDisposition("attachment; filename*=UTF-8''a%2Fb.zip", "x.zip")).toBe(
      "a_b.zip",
    );
    expect(filenameFromDisposition(null, "x.zip")).toBe("x.zip");
  });

  it("knows when a job is still running", () => {
    expect(isJobActive(undefined)).toBe(false);
    const job = {
      id: "j",
      kind: "export_org",
      attempts: 0,
      max_attempts: 3,
      error: null,
      result: null,
      created_at: "",
      started_at: null,
      finished_at: null,
    };
    expect(isJobActive({ ...job, status: "queued" })).toBe(true);
    expect(isJobActive({ ...job, status: "running" })).toBe(true);
    expect(isJobActive({ ...job, status: "succeeded" })).toBe(false);
  });
});
