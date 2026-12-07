import { Navigate } from "react-router";

import { useMe } from "../auth/AuthContext";
import { LAST_ORG_KEY, readPreference } from "../lib/storage";

/** "/" goes to the organisation used last (if still a member), the only one, or the list. */
export function HomeRedirect() {
  const me = useMe();
  const last = readPreference(LAST_ORG_KEY);
  const target =
    me.orgs.find((org) => org.id === last) ?? (me.orgs.length === 1 ? me.orgs[0] : undefined);
  return <Navigate to={target ? `/orgs/${target.id}` : "/orgs"} replace />;
}
