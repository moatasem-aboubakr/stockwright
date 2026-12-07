/**
 * A tiny event channel from the data layer (React Query caches) to the auth provider, so any request that
 * finds the session gone or awaiting MFA can send the user to the right page without each screen handling
 * it.
 */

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
