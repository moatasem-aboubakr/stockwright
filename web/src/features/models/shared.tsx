import type { QueryClient } from "@tanstack/react-query";

import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { SubNav } from "../product/common";
import { productKeys } from "../product/keys";

export const SECTION = "Models";

export function ModelsNav() {
  const { org } = useOrg();
  return (
    <SubNav
      label="Models"
      items={[
        { to: productPath(org.id, "models"), label: "Registry", end: true },
        { to: productPath(org.id, "models", "monitoring"), label: "Monitoring" },
      ]}
    />
  );
}

/**
 * Refresh everything that depends on which model is champion after a promotion, rollback or weekly
 * cycle: the registry and gate decisions, and monitoring (its series, current state and events follow
 * the champion). Inactive queries are marked stale and refetch when their screen is next shown.
 */
export function invalidateModelQueries(queryClient: QueryClient, orgId: string): Promise<void> {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: productKeys.models(orgId) }),
    queryClient.invalidateQueries({ queryKey: productKeys.monitoringAll(orgId) }),
  ]).then(() => undefined);
}
