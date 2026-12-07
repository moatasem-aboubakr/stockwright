import { Link, useLocation } from "react-router";

import { useMe } from "../auth/AuthContext";
import { useOptionalOrg } from "../auth/OrgContext";
import { ROLE_LABELS } from "../auth/roles";
import { MenuButton } from "../components/MenuButton";

/** The part of the current path after /orgs/:orgId, kept when switching organisation. */
function sectionPath(pathname: string, orgId: string): string {
  const prefix = `/orgs/${orgId}/`;
  if (!pathname.startsWith(prefix)) return "";
  const [first, second] = pathname.slice(prefix.length).split("/");
  // Keep the section (and the settings page), never ids that belong to the other organisation.
  return first === "settings" && second ? `settings/${second}` : (first ?? "");
}

export function OrgSwitcher() {
  const me = useMe();
  const current = useOptionalOrg();
  const { pathname } = useLocation();
  const section = current ? sectionPath(pathname, current.org.id) : "";

  return (
    <MenuButton
      className="sw-org-switcher"
      buttonContent={
        <span className="sw-org-switcher__current">
          {current && <span className="sw-visually-hidden">Organisation:</span>}{" "}
          <span className="sw-org-switcher__name">
            {current ? current.org.name : "Organisations"}
          </span>{" "}
          {current && <span className="sw-org-switcher__role">{ROLE_LABELS[current.role]}</span>}
        </span>
      }
    >
      {(close) => (
        <div className="sw-menu__section">
          {me.orgs.length > 0 && (
            <>
              <p className="sw-menu__heading" id="org-switcher-heading">
                Your organisations
              </p>
              <ul className="sw-menu__list" aria-labelledby="org-switcher-heading">
                {me.orgs.map((org) => (
                  <li key={org.id}>
                    <Link
                      className="sw-menu__item"
                      to={`/orgs/${org.id}${section ? `/${section}` : ""}`}
                      aria-current={org.id === current?.org.id ? "page" : undefined}
                      onClick={close}
                    >
                      <span>{org.name}</span>
                      <span className="sw-menu__meta">{ROLE_LABELS[org.role]}</span>
                    </Link>
                  </li>
                ))}
              </ul>
              <hr className="sw-menu__divider" />
            </>
          )}
          <ul className="sw-menu__list">
            <li>
              <Link className="sw-menu__item" to="/orgs" onClick={close}>
                All organisations
              </Link>
            </li>
            <li>
              <Link className="sw-menu__item" to="/orgs/new" onClick={close}>
                New organisation
              </Link>
            </li>
          </ul>
        </div>
      )}
    </MenuButton>
  );
}
