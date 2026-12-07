import { NavLink } from "react-router";

import { useOrg } from "../auth/OrgContext";
import { roleAtLeast } from "../auth/roles";
import {
  ACCOUNT_SETTINGS_ROUTES,
  ORG_SETTINGS_ROUTES,
  availableProductRoutes,
} from "../app/routes";

function linkClass({ isActive }: { isActive: boolean }): string {
  return isActive ? "sw-nav__link sw-nav__link--active" : "sw-nav__link";
}

/** Navigation inside an organisation: product features that exist in this build, then settings. */
export function OrgNav() {
  const { org, role } = useOrg();
  const base = `/orgs/${org.id}`;
  const product = availableProductRoutes().filter((route) => roleAtLeast(role, route.minRole));
  const settings = ORG_SETTINGS_ROUTES.filter((route) => roleAtLeast(role, route.minRole));
  return (
    <div className="sw-nav">
      {product.length > 0 && (
        <ul className="sw-nav__list">
          {product.map((route) => (
            <li key={route.path}>
              <NavLink to={`${base}/${route.path}`} className={linkClass}>
                {route.label}
              </NavLink>
            </li>
          ))}
        </ul>
      )}
      <p className="sw-nav__heading" id="org-settings-nav">
        Settings
      </p>
      <ul className="sw-nav__list" aria-labelledby="org-settings-nav">
        {settings.map((route) => (
          <li key={route.path}>
            <NavLink to={`${base}/settings/${route.path}`} className={linkClass}>
              {route.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Navigation for personal account settings. */
export function AccountNav() {
  return (
    <div className="sw-nav">
      <p className="sw-nav__heading" id="account-settings-nav">
        Your account
      </p>
      <ul className="sw-nav__list" aria-labelledby="account-settings-nav">
        {ACCOUNT_SETTINGS_ROUTES.map((route) => (
          <li key={route.path}>
            <NavLink to={`/settings/${route.path}`} className={linkClass}>
              {route.label}
            </NavLink>
          </li>
        ))}
      </ul>
      <ul className="sw-nav__list sw-nav__list--secondary">
        <li>
          <NavLink to="/orgs" end className={linkClass}>
            Organisations
          </NavLink>
        </li>
      </ul>
    </div>
  );
}
