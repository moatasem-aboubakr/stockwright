/** Short names for the generated schema types used across screens. */
import type { components } from "./schema";

type Schemas = components["schemas"];

export type Me = Schemas["MeResponse"];
export type UserView = Schemas["UserView"];
export type OrgMembership = Schemas["OrgMembership"];
export type OrgView = Schemas["OrgView"];
export type Role = Schemas["Role"];
export type Plan = Schemas["Plan"];
export type MemberView = Schemas["MemberView"];
export type InvitationView = Schemas["InvitationView"];
export type ApiKeyView = Schemas["ApiKeyView"];
export type CreatedApiKey = Schemas["CreatedApiKey"];
export type ApiKeyScope = Schemas["ApiKeyScope"];
export type AuditEntry = Schemas["AuditEntry"];
export type AuditPage = Schemas["AuditPage"];
export type BillingOverview = Schemas["BillingOverview"];
export type SessionView = Schemas["SessionView"];
export type JobView = Schemas["JobView"];
export type JobStatus = Schemas["JobStatus"];
