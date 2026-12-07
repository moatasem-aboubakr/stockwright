import { describe, expect, it } from "vitest";

import type { Role } from "../api/types";
import { can, roleAtLeast, type Capability } from "./roles";

describe("roles (ARCHITECTURE §5.1)", () => {
  it("orders roles", () => {
    expect(roleAtLeast("owner", "admin")).toBe(true);
    expect(roleAtLeast("analyst", "admin")).toBe(false);
    expect(roleAtLeast(null, "viewer")).toBe(false);
  });

  const matrix: [Capability, Record<Role, boolean>][] = [
    ["read", { owner: true, admin: true, analyst: true, viewer: true }],
    ["operate", { owner: true, admin: true, analyst: true, viewer: false }],
    ["approve", { owner: true, admin: true, analyst: false, viewer: false }],
    ["manageMembers", { owner: true, admin: true, analyst: false, viewer: false }],
    ["manageApiKeys", { owner: true, admin: true, analyst: false, viewer: false }],
    ["viewAuditLog", { owner: true, admin: true, analyst: false, viewer: false }],
    ["viewBilling", { owner: true, admin: true, analyst: false, viewer: false }],
    ["manageBilling", { owner: true, admin: false, analyst: false, viewer: false }],
    ["exportData", { owner: true, admin: false, analyst: false, viewer: false }],
    ["deleteOrg", { owner: true, admin: false, analyst: false, viewer: false }],
    ["transferOwnership", { owner: true, admin: false, analyst: false, viewer: false }],
  ];

  it.each(matrix)("%s", (capability, expected) => {
    for (const role of Object.keys(expected) as Role[]) {
      expect(can(role, capability), `${role} ${capability}`).toBe(expected[role]);
    }
  });
});
