import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { SubNav } from "../product/common";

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
