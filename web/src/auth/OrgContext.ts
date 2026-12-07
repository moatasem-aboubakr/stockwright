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
