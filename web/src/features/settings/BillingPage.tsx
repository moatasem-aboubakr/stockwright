import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { useSearchParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { ApiError, userMessage } from "../../api/errors";
import { queryKeys } from "../../api/queryKeys";
import type { BillingOverview } from "../../api/types";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge, type BadgeTone } from "../../components/Badge";
import { Button } from "../../components/Button";
import { DateTime } from "../../components/DateTime";
import { Meter } from "../../components/Meter";
import { DescriptionList, Panel } from "../../components/Page";
import { Stat, StatGrid } from "../../components/Stat";
import { ErrorState, LoadingState } from "../../components/Status";
import { formatDate, formatInteger } from "../../lib/format";
import { isSafeExternalRedirect } from "../../lib/navigation";
import { RequireCapability, SettingsHeader } from "./common";
import { ENTITLEMENT_LABELS, METERED_LABELS, planLabel } from "./plans";

const STATUS_TONES: Record<string, BadgeTone> = {
  active: "success",
  trialing: "info",
  past_due: "warning",
  canceled: "neutral",
};

const STATUS_LABELS: Record<string, string> = {
  active: "Active",
  trialing: "Trial",
  past_due: "Payment overdue",
  canceled: "Cancelled",
};

/** A paid subscription that is still live (Checkout would create a second one; use the Portal). */
export function hasLiveSubscription(billing: BillingOverview): boolean {
  return billing.plan !== "free" && billing.status !== "canceled";
}

function redirectTo(url: string): void {
  if (!isSafeExternalRedirect(url)) {
    // Refused here, before navigating; reported like a client-side validation failure.
    throw new ApiError({
      status: 400,
      code: "unsafe_redirect",
      message: "The billing provider returned an address we won't open.",
    });
  }
  window.location.assign(url);
}

export default function BillingPage() {
  return (
    <div className="sw-stack sw-stack--lg">
      <SettingsHeader
        title="Billing"
        description="Your plan, what it includes and what you've used."
      />
      <RequireCapability capability="viewBilling" what="see billing">
        <BillingContent />
      </RequireCapability>
    </div>
  );
}

function BillingContent() {
  const { org, can } = useOrg();
  const [params, setParams] = useSearchParams();
  const checkout = params.get("checkout");
  const billing = useQuery({
    queryKey: queryKeys.billing(org.id),
    queryFn: () =>
      unwrap(api.GET("/api/v1/orgs/{org_id}/billing", { params: { path: { org_id: org.id } } })),
  });
  const { refetch } = billing;

  // Back from Stripe Checkout: the webhook may land a moment later, so read the plan again shortly.
  useEffect(() => {
    if (checkout !== "success") return undefined;
    const timer = window.setTimeout(() => void refetch(), 3000);
    return () => window.clearTimeout(timer);
  }, [checkout, refetch]);

  const startCheckout = useMutation({
    mutationFn: async (plan: "team" | "business") => {
      const { url } = await unwrap(
        api.POST("/api/v1/orgs/{org_id}/billing/checkout", {
          params: { path: { org_id: org.id } },
          body: { plan },
        }),
      );
      redirectTo(url);
    },
  });
  const openPortal = useMutation({
    mutationFn: async () => {
      const { url } = await unwrap(
        api.POST("/api/v1/orgs/{org_id}/billing/portal", { params: { path: { org_id: org.id } } }),
      );
      redirectTo(url);
    },
  });
  const actionError = startCheckout.error ?? openPortal.error;

  if (billing.isPending) return <LoadingState lines={4} />;
  if (billing.isError) return <ErrorState error={billing.error} onRetry={() => void refetch()} />;
  const data = billing.data;
  const live = hasLiveSubscription(data);
  const manage = can("manageBilling");

  return (
    <>
      {checkout === "success" && (
        <Alert
          tone="success"
          live
          title="Thanks, your subscription is being set up"
          actions={
            <Button size="sm" variant="ghost" onClick={() => setParams({}, { replace: true })}>
              Dismiss
            </Button>
          }
        >
          It can take a minute for the new plan to appear here.
        </Alert>
      )}
      {checkout === "canceled" && (
        <Alert tone="info" live title="Checkout was cancelled">
          Nothing was charged and your plan is unchanged.
        </Alert>
      )}

      <Panel
        title="Plan"
        actions={
          <Badge tone={STATUS_TONES[data.status] ?? "neutral"}>
            {STATUS_LABELS[data.status] ?? data.status}
          </Badge>
        }
      >
        <div className="sw-stack">
          <DescriptionList
            items={[
              { term: "Current plan", detail: planLabel(data.plan) },
              ...(data.current_period_end
                ? [
                    {
                      term: data.cancel_at_period_end ? "Ends on" : "Renews on",
                      detail: <DateTime value={data.current_period_end} mode="date" />,
                    },
                  ]
                : []),
            ]}
          />
          {data.status === "past_due" && (
            <Alert tone="warning" title="Payment overdue">
              Update your payment method in the billing portal to keep your plan.
            </Alert>
          )}
          {data.cancel_at_period_end && data.current_period_end && (
            <Alert tone="info">
              The subscription ends on {formatDate(data.current_period_end)}; the organisation then
              moves to the Free plan.
            </Alert>
          )}
          {!data.billing_available ? (
            <Alert tone="info" title="Online billing isn't enabled on this server">
              Plan changes aren't available here. Contact whoever runs your Stockwright
              installation.
            </Alert>
          ) : !manage ? (
            <p className="sw-muted">Only owners can change the plan or payment details.</p>
          ) : (
            <div className="sw-inline">
              {!live && (
                <>
                  <Button
                    variant="primary"
                    loading={startCheckout.isPending && startCheckout.variables === "team"}
                    onClick={() => startCheckout.mutate("team")}
                  >
                    Upgrade to Team
                  </Button>
                  <Button
                    loading={startCheckout.isPending && startCheckout.variables === "business"}
                    onClick={() => startCheckout.mutate("business")}
                  >
                    Upgrade to Business
                  </Button>
                </>
              )}
              {(live || data.has_billing_account) && (
                <Button
                  variant={live ? "primary" : "secondary"}
                  loading={openPortal.isPending}
                  onClick={() => openPortal.mutate()}
                >
                  {live ? "Manage subscription" : "Invoices and payment details"}
                </Button>
              )}
            </div>
          )}
          {actionError && (
            <Alert
              tone={
                actionError instanceof ApiError && actionError.kind === "unavailable"
                  ? "warning"
                  : "danger"
              }
              live
            >
              {userMessage(actionError)}
            </Alert>
          )}
        </div>
      </Panel>

      <Panel
        title="Limits"
        description="What your plan includes and how much is in use. Pending invitations count as members."
      >
        <div className="sw-meter-list">
          {Object.entries(ENTITLEMENT_LABELS).map(([key, meta]) => {
            const limit = data.entitlements[key];
            if (limit === undefined) return null;
            return (
              <Meter
                key={key}
                label={meta.label}
                value={data.usage[key] ?? 0}
                max={limit}
                unit={meta.unit}
              />
            );
          })}
        </div>
      </Panel>

      <Panel title="Usage this month" description={`Since ${formatDate(data.period)}.`}>
        <StatGrid>
          {Object.entries(METERED_LABELS).map(([key, label]) => (
            <Stat key={key} label={label} value={formatInteger(data.metered[key] ?? 0)} />
          ))}
        </StatGrid>
      </Panel>
    </>
  );
}
