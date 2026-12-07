/** Small, non-sensitive per-browser preferences (never tokens or personal data). */

function store(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

export function readPreference(key: string): string | null {
  return store()?.getItem(`sw.${key}`) ?? null;
}

export function writePreference(key: string, value: string | null): void {
  const s = store();
  if (!s) return;
  if (value === null) s.removeItem(`sw.${key}`);
  else s.setItem(`sw.${key}`, value);
}

export const LAST_ORG_KEY = "last-org";
