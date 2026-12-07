import { Navigate, Outlet, useLocation, useSearchParams } from "react-router";

import { useAuth } from "../auth/AuthContext";
import { FullPageError, FullPageLoading } from "../layout/FullPage";
import { safeNextPath, signInPath } from "../lib/navigation";

/** Routes below need a full session; otherwise send the user to sign-in (or the MFA step) and back. */
export function RequireAuth() {
  const auth = useAuth();
  const location = useLocation();
  const here = `${location.pathname}${location.search}`;
  switch (auth.status) {
    case "loading":
      return <FullPageLoading />;
    case "error":
      return (
        <FullPageError
          error={auth.error}
          onRetry={() => void auth.refresh().catch(() => undefined)}
        />
      );
    case "anonymous":
      return (
        <Navigate
          to={auth.signedOutReason === "signed_out" ? "/sign-in" : signInPath(here)}
          replace
        />
      );
    case "mfa_pending":
      return <Navigate to={signInPath(here, "/mfa")} replace />;
    case "authenticated":
      return <Outlet />;
  }
}

/** Sign-in and sign-up: a signed-in visitor goes straight to where they were heading. */
export function PublicOnly() {
  const auth = useAuth();
  const [params] = useSearchParams();
  if (auth.status === "authenticated") {
    return <Navigate to={safeNextPath(params.get("next"))} replace />;
  }
  return <Outlet />;
}
