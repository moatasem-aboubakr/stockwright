/**
 * The route registry: the single place that decides which screens exist and what the navigation shows.
 * The router (router.tsx) and the navigation (layout/SideNav.tsx) are both built from it.
 *
 * Product features (data, evidence, forecasts, orders, models, onboarding) plug in by adding a module at
 * `src/features/<feature>/index.tsx` whose default export is the feature's root component. It is mounted
 * at `/orgs/:orgId/<path>/*` and may render nested <Routes> for its own sub-pages (relative paths), e.g.
 *
 *     export default function DataFeature() {
 *       return (
 *         <Routes>
 *           <Route index element={<UploadsPage />} />
 *           <Route path="uploads/:uploadId" element={<UploadPage />} />
 *         </Routes>
 *       );
 *     }
 *
 * Until that module exists the entry below is inert: no route, no navigation item. Feature modules are
 * code-split (loaded on first visit). Use `useOrg()` for the organisation and role, `api`/`unwrap` for
 * requests, and `queryKeys`-style keys under ["org", orgId, ...].
 */
import type { ComponentType } from "react";

import type { Role } from "../api/types";

export type ProductFeature = "onboarding" | "data" | "evidence" | "forecasts" | "orders" | "models";

export interface FeatureModule {
  default: ComponentType;
}

type Loader = () => Promise<FeatureModule>;

export interface ProductRoute {
  feature: ProductFeature;
  /** URL segment under /orgs/:orgId/. */
  path: string;
  label: string;
  /** Lowest role that sees the navigation item (the API still enforces every action). */
  minRole: Role;
}

/** Navigation order, which follows the workflow: onboard, validate, prove, forecast, decide, operate. */
export const PRODUCT_ROUTES: readonly ProductRoute[] = [
  { feature: "onboarding", path: "onboarding", label: "Get started", minRole: "viewer" },
  { feature: "data", path: "data", label: "Data", minRole: "viewer" },
  { feature: "evidence", path: "evidence", label: "Evidence", minRole: "viewer" },
  { feature: "forecasts", path: "forecasts", label: "Forecasts", minRole: "viewer" },
  { feature: "orders", path: "orders", label: "Orders", minRole: "viewer" },
  { feature: "models", path: "models", label: "Models", minRole: "viewer" },
];

/**
 * Absolute path of a product screen, for links between product areas:
 * `productPath(orgId, "data", "catalog", sku)` -> `/orgs/<id>/data/catalog/<sku>`. Each segment is
 * URL-encoded (SKUs may contain spaces, slashes or other reserved characters).
 */
export function productPath(orgId: string, feature: ProductFeature, ...segments: string[]): string {
  const route = PRODUCT_ROUTES.find((candidate) => candidate.feature === feature);
  const base = `/orgs/${encodeURIComponent(orgId)}/${route?.path ?? feature}`;
  return segments.length === 0 ? base : `${base}/${segments.map(encodeURIComponent).join("/")}`;
}

/**
 * Lazy imports of whichever product feature modules exist in this build. Vite resolves the pattern at
 * build time; a feature directory without index.tsx simply contributes nothing.
 */
const FEATURE_MODULES: Record<string, Loader> = import.meta.glob<FeatureModule>(
  "../features/*/index.tsx",
);

export interface AvailableProductRoute extends ProductRoute {
  load: Loader;
}

export function availableProductRoutes(
  modules: Record<string, Loader> = FEATURE_MODULES,
): AvailableProductRoute[] {
  return PRODUCT_ROUTES.flatMap((route) => {
    const load = modules[`../features/${route.feature}/index.tsx`];
    return load ? [{ ...route, load }] : [];
  });
}

export interface SettingsRoute {
  /** URL segment under /orgs/:orgId/settings/ (organisation settings) or /settings/ (account). */
  path: string;
  label: string;
  minRole: Role;
  load: Loader;
}

/** Organisation settings, under /orgs/:orgId/settings/. Visible from `minRole` up. */
export const ORG_SETTINGS_ROUTES: readonly SettingsRoute[] = [
  {
    path: "organisation",
    label: "Organisation",
    minRole: "viewer",
    load: () => import("../features/settings/OrganisationPage"),
  },
  {
    path: "members",
    label: "Members",
    minRole: "viewer",
    load: () => import("../features/settings/MembersPage"),
  },
  {
    path: "invitations",
    label: "Invitations",
    minRole: "admin",
    load: () => import("../features/settings/InvitationsPage"),
  },
  {
    path: "api-keys",
    label: "API keys",
    minRole: "admin",
    load: () => import("../features/settings/ApiKeysPage"),
  },
  {
    path: "billing",
    label: "Billing",
    minRole: "admin",
    load: () => import("../features/settings/BillingPage"),
  },
  {
    path: "audit",
    label: "Audit log",
    minRole: "admin",
    load: () => import("../features/settings/AuditLogPage"),
  },
  {
    path: "export",
    label: "Data export",
    minRole: "owner",
    load: () => import("../features/settings/DataExportPage"),
  },
  {
    path: "delete",
    label: "Delete organisation",
    minRole: "owner",
    load: () => import("../features/settings/DeleteOrgPage"),
  },
];

/** Personal account settings, under /settings/ (the API's e-mails link to /settings/security). */
export const ACCOUNT_SETTINGS_ROUTES: readonly SettingsRoute[] = [
  {
    path: "security",
    label: "Security",
    minRole: "viewer",
    load: () => import("../features/account/SecurityPage"),
  },
  {
    path: "account",
    label: "Account",
    minRole: "viewer",
    load: () => import("../features/account/AccountPage"),
  },
];

/** Where /orgs/:orgId lands: the first available product feature, else the organisation settings. */
export function orgHomePath(
  available: readonly AvailableProductRoute[] = availableProductRoutes(),
): string {
  return available[0]?.path ?? "settings/organisation";
}
