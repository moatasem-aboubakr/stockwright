import { Link } from "react-router";

import { useMe } from "../../auth/AuthContext";
import { ROLE_LABELS } from "../../auth/roles";
import { Badge } from "../../components/Badge";
import { ButtonLink } from "../../components/Button";
import { PageHeader, usePageTitle } from "../../components/Page";
import { EmptyState } from "../../components/Status";
import { planLabel } from "../settings/plans";

/** /orgs: the organisations the user belongs to. */
export function OrgListPage() {
  usePageTitle("Organisations");
  const me = useMe();
  return (
    <div className="sw-stack sw-stack--lg sw-narrow-page">
      <PageHeader
        title="Organisations"
        description="Each organisation has its own data, models, members and plan."
        actions={
          me.orgs.length > 0 && (
            <ButtonLink to="/orgs/new" variant="primary">
              New organisation
            </ButtonLink>
          )
        }
      />
      {me.orgs.length === 0 ? (
        <EmptyState
          title="You're not a member of any organisation yet"
          action={
            <ButtonLink to="/orgs/new" variant="primary">
              Create an organisation
            </ButtonLink>
          }
        >
          <p>Create one for your business, or open the link in an invitation e-mail to join one.</p>
        </EmptyState>
      ) : (
        <ul className="sw-org-list">
          {me.orgs.map((org) => (
            <li key={org.id} className="sw-org-list__item">
              <Link to={`/orgs/${org.id}`} className="sw-org-list__link">
                <span className="sw-org-list__name">{org.name}</span>
                <span className="sw-org-list__slug sw-mono">{org.slug}</span>
              </Link>
              <span className="sw-org-list__meta">
                <Badge>{ROLE_LABELS[org.role]}</Badge>
                <Badge tone="accent">{planLabel(org.plan)}</Badge>
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
