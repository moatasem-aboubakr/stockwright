/**
 * Query keys. Everything scoped to an organisation starts with ["org", orgId] so it can be invalidated or
 * dropped as a unit (switching organisation, losing membership, deleting the organisation). Product
 * features (part 2) add their keys under the same prefix, e.g. ["org", orgId, "uploads", ...].
 */

export const queryKeys = {
  me: ["auth", "me"] as const,
  sessions: ["auth", "sessions"] as const,
  orgs: ["orgs"] as const,
  org: (orgId: string) => ["org", orgId] as const,
  orgDetails: (orgId: string) => ["org", orgId, "details"] as const,
  members: (orgId: string) => ["org", orgId, "members"] as const,
  invitations: (orgId: string) => ["org", orgId, "invitations"] as const,
  apiKeys: (orgId: string) => ["org", orgId, "api-keys"] as const,
  billing: (orgId: string) => ["org", orgId, "billing"] as const,
  audit: (orgId: string, before: number | null) => ["org", orgId, "audit", before] as const,
  job: (orgId: string, jobId: string) => ["org", orgId, "jobs", jobId] as const,
};
