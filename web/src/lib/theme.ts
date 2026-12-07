/** Colour theme preference: follow the system, or force light or dark. Stored per browser. */

export type ThemePreference = "system" | "light" | "dark";

const KEY = "sw.theme";

export function readThemePreference(): ThemePreference {
  try {
    const value = window.localStorage.getItem(KEY);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system";
  }
}

export function applyThemePreference(preference: ThemePreference): void {
  const root = document.documentElement;
  if (preference === "system") delete root.dataset.theme;
  else root.dataset.theme = preference;
}

export function saveThemePreference(preference: ThemePreference): void {
  try {
    if (preference === "system") window.localStorage.removeItem(KEY);
    else window.localStorage.setItem(KEY, preference);
  } catch {
    // Storage can be disabled; the choice then lasts for this page only.
  }
  applyThemePreference(preference);
}
