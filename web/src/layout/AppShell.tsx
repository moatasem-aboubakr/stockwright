/**
 * The signed-in layout: skip link, banner (brand, organisation switcher, account menu), primary
 * navigation and the main region. Below 900px the navigation collapses behind a "Menu" button.
 * On every route change focus moves to the new page's heading (or <main>), so screen-reader and keyboard
 * users start at the new content (WCAG 2.4.3).
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Outlet, useLocation, useNavigation } from "react-router";

import { Icon } from "../components/Icon";
import { cx } from "../lib/cx";
import { Brand } from "./Brand";
import { OrgSwitcher } from "./OrgSwitcher";
import { AccountNav, OrgNav } from "./SideNav";
import { UserMenu } from "./UserMenu";

export type ShellNav = "org" | "account" | "none";

function useFocusOnRouteChange(): void {
  const { pathname } = useLocation();
  const previous = useRef(pathname);
  useEffect(() => {
    if (previous.current === pathname) return;
    previous.current = pathname;
    const target =
      document.querySelector<HTMLElement>("main [data-page-heading]") ??
      document.getElementById("main");
    target?.focus();
  }, [pathname]);
}

export function SkipLink() {
  return (
    <a className="sw-skip-link" href="#main">
      Skip to main content
    </a>
  );
}

/** A thin progress bar while a lazily loaded screen is fetched. */
function NavigationProgress() {
  const navigation = useNavigation();
  const loading = navigation.state === "loading";
  return (
    <>
      <div className={cx("sw-progress", loading && "sw-progress--active")} aria-hidden="true" />
      <span className="sw-visually-hidden" role="status">
        {loading ? "Loading page…" : ""}
      </span>
    </>
  );
}

export function AppShell({ nav, children }: { nav: ShellNav; children?: ReactNode }) {
  const [navOpen, setNavOpen] = useState(false);
  const { pathname } = useLocation();
  const [openedAt, setOpenedAt] = useState(pathname);
  useFocusOnRouteChange();

  // Close the collapsed navigation after navigating.
  if (navOpen && openedAt !== pathname) {
    setNavOpen(false);
  }

  const hasNav = nav !== "none";
  return (
    <div className={cx("sw-shell", hasNav && "sw-shell--with-nav")}>
      <SkipLink />
      <NavigationProgress />
      <header className="sw-topbar">
        {hasNav && (
          <button
            type="button"
            className="sw-icon-button sw-topbar__menu"
            aria-expanded={navOpen}
            aria-controls="primary-navigation"
            onClick={() => {
              setOpenedAt(pathname);
              setNavOpen((open) => !open);
            }}
          >
            <Icon name={navOpen ? "close" : "menu"} size={20} label="Menu" />
          </button>
        )}
        <Brand />
        <div className="sw-topbar__org">
          <OrgSwitcher />
        </div>
        <div className="sw-topbar__spacer" />
        <UserMenu />
      </header>
      <div className="sw-shell__body">
        {hasNav && (
          <nav
            id="primary-navigation"
            className={cx("sw-shell__nav", navOpen && "sw-shell__nav--open")}
            aria-label={nav === "org" ? "Organisation" : "Account settings"}
          >
            {nav === "org" ? <OrgNav /> : <AccountNav />}
          </nav>
        )}
        <main id="main" className="sw-shell__main" tabIndex={-1}>
          <div className="sw-shell__content">{children ?? <Outlet />}</div>
        </main>
      </div>
    </div>
  );
}
