import type { ReactNode } from "react";

import { useOrg } from "../../auth/OrgContext";
import { CAPABILITY_MIN_ROLE, ROLE_LABELS, type Capability } from "../../auth/roles";
import { Alert } from "../../components/Alert";
import { PageHeader, usePageTitle } from "../../components/Page";

/** Header for an organisation settings page; also sets the document title. */
export function SettingsHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  const { org } = useOrg();
  usePageTitle(title, org.name);
  return (
    <PageHeader eyebrow="Settings" title={title} description={description} actions={actions} />
  );
}

/**
 * Renders `children` only if the member's role allows `capability`; otherwise explains which role is
 * needed. Used for pages reachable by URL that the navigation hides.
 */
export function RequireCapability({
  capability,
  what,
  children,
}: {
  capability: Capability;
  /** Completes "You need the X role or higher to …". */
  what: string;
  children: ReactNode;
}) {
  const { can } = useOrg();
  if (can(capability)) return children;
  const minimum = CAPABILITY_MIN_ROLE[capability];
  return (
    <Alert tone="info" title="Not available with your role">
      You need the {ROLE_LABELS[minimum]} role{minimum === "owner" ? "" : " or higher"} to {what}.
      Ask an owner of this organisation if you need access.
    </Alert>
  );
}
