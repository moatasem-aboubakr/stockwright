import { api } from "../api/client";
import { setCsrfToken } from "../api/csrf";
import { apiErrorFrom } from "../api/errors";
import type { AuthSnapshot } from "./AuthContext";

/** Read /auth/me: a full session, a session waiting for MFA, or none. Other failures throw ApiError. */
export async function fetchSession(): Promise<AuthSnapshot> {
  const { data, error, response } = await api.GET("/api/v1/auth/me");
  if (response.ok && data) {
    setCsrfToken(data.csrf_token);
    return { kind: "authenticated", me: data };
  }
  const apiError = apiErrorFrom(response, error);
  if (apiError.kind === "mfa_required") return { kind: "mfa_pending" };
  if (apiError.kind === "unauthenticated") {
    setCsrfToken(null);
    return { kind: "anonymous" };
  }
  throw apiError;
}
