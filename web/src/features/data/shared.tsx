import { useQuery } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { SubNav } from "../product/common";
import { productKeys } from "../product/keys";

export const SECTION = "Data";

export function DataNav() {
  const { org } = useOrg();
  return (
    <SubNav
      label="Data"
      items={[
        { to: productPath(org.id, "data"), label: "Uploads", end: true },
        { to: productPath(org.id, "data", "catalog"), label: "Catalogue" },
        { to: productPath(org.id, "data", "supply"), label: "Supply settings" },
      ]}
    />
  );
}

/** One SKU with its weekly history (shared by the catalogue sparklines and the SKU page). */
export function useCatalogSku(sku: string, enabled = true) {
  const { org } = useOrg();
  return useQuery({
    queryKey: productKeys.catalogSku(org.id, sku),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/catalog/{sku}", {
          params: { path: { org_id: org.id, sku } },
        }),
      ),
    enabled,
    staleTime: 60_000,
  });
}

export function useSupplySettings() {
  const { org } = useOrg();
  return useQuery({
    queryKey: productKeys.supply(org.id),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/settings/supply", { params: { path: { org_id: org.id } } }),
      ),
  });
}
