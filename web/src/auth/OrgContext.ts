import { createContext, useContext } from "react";

import type { OrgMembership, Role } from "../api/types";
import type { Capability } from "./roles";

export interface OrgContextValue {
  org: OrgMembership;
  role: Role;
  /** Whether the signed-in member's role allows `capability` (UI only; the API decides). */
  can: (capability: Capability) => boolean;
}

export const OrgContext = createContext<OrgContextValue | null>(null);

/** The organisation of the current /orgs/:orgId route. */
export function useOrg(): OrgContextValue {
  const value = useContext(OrgContext);
  if (value === null) throw new Error("useOrg must be used below an /orgs/:orgId route");
  return value;
}

export function useOptionalOrg(): OrgContextValue | null {
  return useContext(OrgContext);
}

// The organisation whose route is on screen, kept by OrgLayout. Callbacks that can outlive their page, such as
// a request that finishes after the user switched organisation, check it before moving the user anywhere.
let activeOrgId: string | null = null;

export function setActiveOrg(orgId: string | null): void {
  activeOrgId = orgId;
}

export function isActiveOrg(orgId: string): boolean {
  return activeOrgId === orgId;
}
