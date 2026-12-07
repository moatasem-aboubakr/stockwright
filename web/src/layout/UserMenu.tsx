import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { userMessage } from "../api/errors";
import { useAuth, useMe } from "../auth/AuthContext";
import { MenuButton } from "../components/MenuButton";
import { useToast } from "../components/ToastContext";
import { readThemePreference, saveThemePreference, type ThemePreference } from "../lib/theme";

const THEMES: readonly { value: ThemePreference; label: string }[] = [
  { value: "system", label: "System" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
];

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const first = parts.at(0)?.charAt(0) ?? "";
  const last = parts.length > 1 ? (parts.at(-1)?.charAt(0) ?? "") : "";
  return `${first}${last}`.toUpperCase() || "?";
}

export function UserMenu() {
  const me = useMe();
  const { signOut } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const [theme, setTheme] = useState<ThemePreference>(readThemePreference);
  const [signingOut, setSigningOut] = useState(false);

  async function handleSignOut() {
    setSigningOut(true);
    try {
      await signOut();
      await navigate("/sign-in", { replace: true });
    } catch (error) {
      setSigningOut(false);
      toast.show({ tone: "danger", title: "Couldn't sign out", description: userMessage(error) });
    }
  }

  return (
    <MenuButton
      className="sw-user-menu"
      align="end"
      buttonContent={
        <>
          <span className="sw-visually-hidden">Account:</span>{" "}
          <span className="sw-avatar" aria-hidden="true">
            {initials(me.user.display_name)}
          </span>{" "}
          <span className="sw-user-menu__name">{me.user.display_name}</span>
        </>
      }
    >
      {(close) => (
        <div className="sw-menu__section">
          <div className="sw-menu__identity">
            <p className="sw-menu__identity-name">{me.user.display_name}</p>
            <p className="sw-menu__identity-email">{me.user.email}</p>
          </div>
          <ul className="sw-menu__list">
            <li>
              <Link className="sw-menu__item" to="/settings/security" onClick={close}>
                Security
              </Link>
            </li>
            <li>
              <Link className="sw-menu__item" to="/settings/account" onClick={close}>
                Account
              </Link>
            </li>
          </ul>
          <hr className="sw-menu__divider" />
          <fieldset className="sw-menu__theme">
            <legend className="sw-menu__heading">Theme</legend>
            <div className="sw-segmented">
              {THEMES.map((option) => (
                <label key={option.value} className="sw-segmented__option">
                  <input
                    type="radio"
                    name="sw-theme"
                    value={option.value}
                    checked={theme === option.value}
                    onChange={() => {
                      setTheme(option.value);
                      saveThemePreference(option.value);
                    }}
                  />
                  <span>{option.label}</span>
                </label>
              ))}
            </div>
          </fieldset>
          <hr className="sw-menu__divider" />
          <button
            type="button"
            className="sw-menu__item sw-menu__item--button"
            onClick={handleSignOut}
            aria-busy={signingOut || undefined}
            disabled={signingOut}
          >
            {signingOut ? "Signing out…" : "Sign out"}
          </button>
        </div>
      )}
    </MenuButton>
  );
}
