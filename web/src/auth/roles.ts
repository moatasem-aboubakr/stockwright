/**
 * Roles and what each may do (ARCHITECTURE §5.1 plus the stage-1 decisions: data export, billing changes,
 * org deletion and ownership transfer are owner-only; reading billing is admin+; any member may leave).
 *
 * The UI uses this only to hide or disable controls. The API enforces every rule itself.
 */
import type { Role } from "../api/types";

export const ROLES: readonly Role[] = ["owner", "admin", "analyst", "viewer"];

const RANK: Record<Role, number> = { viewer: 0, analyst: 1, admin: 2, owner: 3 };

export const ROLE_LABELS: Record<Role, string> = {
  owner: "Owner",
  admin: "Admin",
  analyst: "Analyst",
  viewer: "Viewer",
};

export const ROLE_DESCRIPTIONS: Record<Role, string> = {
  owner: "Everything, including billing, ownership and deleting the organisation.",
  admin: "Approves orders and models, manages members, invitations, API keys and the audit log.",
  analyst: "Uploads data, runs backtests and forecasts, and drafts order proposals.",
  viewer: "Reads data, forecasts, reports and models.",
};

export function roleAtLeast(role: Role | null | undefined, minimum: Role): boolean {
  return role !== null && role !== undefined && RANK[role] >= RANK[minimum];
}

export const CAPABILITY_MIN_ROLE = {
  /** Read data, forecasts, reports and models. */
  read: "viewer",
  /** Upload data, run backtests and forecasts, create order proposals. */
  operate: "analyst",
  /** Approve or reject proposals, promote or roll back models, edit supply settings. */
  approve: "admin",
  renameOrg: "admin",
  manageMembers: "admin",
  manageInvitations: "admin",
  manageApiKeys: "admin",
  viewAuditLog: "admin",
  viewBilling: "admin",
  manageBilling: "owner",
  exportData: "owner",
  deleteOrg: "owner",
  transferOwnership: "owner",
} as const satisfies Record<string, Role>;

export type Capability = keyof typeof CAPABILITY_MIN_ROLE;

export function can(role: Role | null | undefined, capability: Capability): boolean {
  return roleAtLeast(role, CAPABILITY_MIN_ROLE[capability]);
}
