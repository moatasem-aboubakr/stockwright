/**
 * The per-session CSRF token (ARCHITECTURE §7). The API returns it from /auth/me, /auth/login,
 * /auth/login/mfa, /auth/password/change and /auth/mfa/enable; the client sends it as X-CSRF-Token on
 * unsafe requests.
 *
 * It lives in memory. The one exception is the gap between the password step and the MFA step of sign-in:
 * /auth/me cannot return a token for a session that still awaits its second factor, so the token from
 * /auth/login is mirrored to sessionStorage (this tab only) until MFA completes, which lets a reload of the
 * MFA page still work. The token is useless without the HttpOnly session cookie.
 */

const PENDING_KEY = "sw.csrf.pending";

let current: string | null = null;

function storage(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

export function getCsrfToken(): string | null {
  return current ?? storage()?.getItem(PENDING_KEY) ?? null;
}

/** Store the token of a fully signed-in session (clears any pending-MFA copy). */
export function setCsrfToken(token: string | null): void {
  current = token;
  storage()?.removeItem(PENDING_KEY);
}

/** Store the token of a session that still needs its second factor. */
export function setPendingMfaCsrfToken(token: string): void {
  current = token;
  storage()?.setItem(PENDING_KEY, token);
}
