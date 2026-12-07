import { createContext, useContext } from "react";

import type { Me } from "../api/types";

export type AuthSnapshot =
  { kind: "authenticated"; me: Me } | { kind: "anonymous" } | { kind: "mfa_pending" };

/** Why the user is signed out, for the message on the sign-in page. */
export type SignedOutReason = "signed_out" | "expired" | null;

export interface AuthContextValue {
  status: "loading" | "error" | AuthSnapshot["kind"];
  me: Me | null;
  error: unknown;
  signedOutReason: SignedOutReason;
  /** Re-read /auth/me (after sign-in, MFA, accepting an invitation, membership changes). */
  refresh: () => Promise<AuthSnapshot>;
  /** End the session on the server and forget everything cached for it. */
  signOut: () => Promise<void>;
  /** Forget the session locally after the server ended it (password reset, account deletion). */
  forget: (reason: SignedOutReason) => Promise<void>;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (value === null) throw new Error("useAuth must be used inside <AuthProvider>");
  return value;
}

/** The signed-in user's /auth/me payload; only valid below <RequireAuth>. */
export function useMe(): Me {
  const { me } = useAuth();
  if (me === null) throw new Error("useMe must be used below <RequireAuth>");
  return me;
}
