import type { Me, OrgMembership, Role } from "../api/types";

export const ORG_A = "11111111-1111-4111-8111-111111111111";
export const ORG_B = "22222222-2222-4222-8222-222222222222";
export const USER_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";

export function membership(
  id: string,
  role: Role,
  name = id === ORG_A ? "Acme Hardware" : "Birch Books",
): OrgMembership {
  return { id, name, slug: name.toLowerCase().replace(/\s+/g, "-"), plan: "free", role };
}

export function makeMe(
  orgs: OrgMembership[] = [membership(ORG_A, "owner")],
  overrides: Partial<Me["user"]> = {},
): Me {
  return {
    csrf_token: "csrf-from-me",
    orgs,
    user: {
      id: USER_ID,
      email: "sam@example.test",
      display_name: "Sam Rivera",
      email_verified: true,
      mfa_enabled: false,
      created_at: "2026-11-01T09:00:00Z",
      ...overrides,
    },
  };
}
