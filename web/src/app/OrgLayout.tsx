import { useEffect, useMemo } from "react";
import { Navigate, Outlet, useParams } from "react-router";

import { useMe } from "../auth/AuthContext";
import { OrgContext, setActiveOrg, type OrgContextValue } from "../auth/OrgContext";
import { can } from "../auth/roles";
import { ButtonLink } from "../components/Button";
import { EmptyState } from "../components/Status";
import { usePageTitle } from "../components/Page";
import { AppShell } from "../layout/AppShell";
import { LAST_ORG_KEY, writePreference } from "../lib/storage";
import { orgHomePath } from "./routes";

/**
 * /orgs/:orgId: resolves the organisation from the signed-in user's memberships and provides it (with the
 * member's role) to everything below. Unknown ids and organisations the user has left get a not-found
 * page, mirroring the API's 404 for non-members.
 */
export function OrgLayout() {
  const { orgId } = useParams();
  const me = useMe();
  const org = me.orgs.find((candidate) => candidate.id === orgId);

  useEffect(() => {
    if (org) writePreference(LAST_ORG_KEY, org.id);
  }, [org]);

  useEffect(() => {
    setActiveOrg(org?.id ?? null);
    return () => {
      setActiveOrg(null);
    };
  }, [org?.id]);

  const value = useMemo<OrgContextValue | null>(
    () => (org ? { org, role: org.role, can: (capability) => can(org.role, capability) } : null),
    [org],
  );

  if (!value) {
    return (
      <AppShell nav="none">
        <OrgNotFound />
      </AppShell>
    );
  }
  return (
    <OrgContext value={value}>
      <AppShell nav="org">
        {/* Keyed by organisation: switching org (the switcher keeps the section) must remount the page,
            so no form value, paging offset or saved-job state seeded from the old organisation survives. */}
        <Outlet key={value.org.id} />
      </AppShell>
    </OrgContext>
  );
}

function OrgNotFound() {
  usePageTitle("Organisation not found");
  return (
    <>
      <h1 className="sw-page-header__title" tabIndex={-1} data-page-heading="">
        Organisation not found
      </h1>
      <EmptyState
        title="This organisation doesn't exist, or you're not a member of it."
        action={<ButtonLink to="/orgs">See your organisations</ButtonLink>}
      />
    </>
  );
}

/** /orgs/:orgId itself. */
export function OrgIndex() {
  return <Navigate to={orgHomePath()} replace />;
}
