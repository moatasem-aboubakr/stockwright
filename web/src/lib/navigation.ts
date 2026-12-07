/**
 * Helpers for URLs that come from outside the app (query strings, e-mail links).
 */

/**
 * A post-sign-in destination is accepted only when it is a path on this origin. Anything else (absolute
 * URLs, protocol-relative `//host`, backslash tricks, control characters) falls back to `fallback`, so the
 * `next` parameter cannot be used as an open redirect.
 */
export function safeNextPath(value: string | null | undefined, fallback = "/"): string {
  if (!value) return fallback;
  if (!value.startsWith("/") || value.startsWith("//") || value.includes("\\")) return fallback;
  // eslint-disable-next-line no-control-regex -- rejecting control characters is the point
  if (/[\u0000-\u001f\u007f]/.test(value)) return fallback;
  try {
    const url = new URL(value, "https://stockwright.invalid");
    if (url.origin !== "https://stockwright.invalid") return fallback;
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return fallback;
  }
}

/** `/sign-in?next=<current path>` for redirects when a session is missing or has expired. */
export function signInPath(next: string | null, base = "/sign-in"): string {
  const target = safeNextPath(next, "");
  return target && target !== "/" ? `${base}?next=${encodeURIComponent(target)}` : base;
}

/**
 * E-mail links carry one-time tokens in the URL fragment (#token=...), which browsers never send to a
 * server or put in a Referer. `readFragmentToken` is pure (safe in render); call `clearFragmentToken`
 * afterwards (in an effect) to remove the token from the address bar and the history entry.
 */
export function readFragmentToken(hash: string = window.location.hash): string | null {
  const token = new URLSearchParams(hash.replace(/^#/, "")).get("token");
  return token && token.length > 0 ? token : null;
}

export function clearFragmentToken(): void {
  const { pathname, search, hash } = window.location;
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  if (!params.has("token")) return;
  params.delete("token");
  const rest = params.toString();
  window.history.replaceState(
    window.history.state,
    "",
    `${pathname}${search}${rest ? `#${rest}` : ""}`,
  );
}

/** Only https URLs (or same-origin in development) may be used for billing redirects. */
export function isSafeExternalRedirect(
  url: string,
  origin: string = window.location.origin,
): boolean {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.origin === origin;
  } catch {
    return false;
  }
}
