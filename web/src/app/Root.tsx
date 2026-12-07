import { Outlet } from "react-router";

import { AuthProvider } from "../auth/AuthProvider";

/** The root route: session state is available to every screen (it needs the router for redirects). */
export function Root() {
  return (
    <AuthProvider>
      <Outlet />
    </AuthProvider>
  );
}
