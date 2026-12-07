/**
 * A tiny event channel from the data layer (React Query caches) to the auth provider, so any request that
 * finds the session gone or awaiting MFA can send the user to the right page without each screen handling
 * it.
 */
import { ApiError } from "./errors";

export type AuthEvent = "unauthenticated" | "mfa_required";
type Listener = (event: AuthEvent) => void;

const listeners = new Set<Listener>();

export function onAuthEvent(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function emitAuthEvent(event: AuthEvent): void {
  for (const listener of [...listeners]) listener(event);
}

/** Errors already announced, so one failure seen by several layers sends the user away only once. */
const reported = new WeakSet<object>();

/**
 * Announce a request failure that means the session is gone (401 not_authenticated) or waiting for the
 * second factor (401 mfa_required). React Query's caches call this for every query and mutation; code
 * that calls the API directly (for example a ConfirmDialog action) calls it too, so an expired session
 * always ends at sign-in with the way back preserved. Other errors, including wrong credentials, are
 * ignored. Returns whether the error was an auth event.
 */
export function reportAuthError(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  const kind = error.kind;
  if (kind !== "unauthenticated" && kind !== "mfa_required") return false;
  if (!reported.has(error)) {
    reported.add(error);
    emitAuthEvent(kind);
  }
  return true;
}
