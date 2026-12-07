/**
 * A warning shown where forecasts are used (Forecasts, Orders) while the current champion fails the
 * coverage breach rule. A weekly cycle rolls a breaching champion back only to a previous champion; an
 * organisation's first champion has none, so it keeps driving forecasts and order proposals.
 */
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { api, unwrap } from "../../api/client";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { formatInteger, formatPercent } from "../../lib/format";
import { productKeys } from "./keys";

export function ChampionBreachNotice() {
  const { org } = useOrg();
  // The same query (and cache entry) as the Monitoring page's unfiltered view.
  const monitoring = useQuery({
    queryKey: productKeys.monitoring(org.id, null),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/monitoring", {
          params: { path: { org_id: org.id }, query: {} },
        }),
      ),
  });
  const current = monitoring.data?.current;
  if (!current?.breach) return null;
  return (
    <Alert
      tone="warning"
      title="The champion is failing its coverage check"
      actions={<Link to={productPath(org.id, "models", "monitoring")}>See monitoring</Link>}
    >
      Over the last {formatInteger(current.weeks)} scored weeks its 80% intervals held{" "}
      {formatPercent(current.coverage)} of actual sales ({formatInteger(current.covered)} of{" "}
      {formatInteger(current.n)} SKU-weeks), too few to trust. Forecasts and order proposals still
      come from this model until a weekly cycle rolls it back to a previous champion, which an
      organisation&apos;s first champion does not have, or a new model is promoted. Check quantities
      before you order.
    </Alert>
  );
}
