import { isApiError, userMessage } from "../../api/errors";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { ButtonLink } from "../../components/Button";

/** Explains a 403 plan_limit_exceeded and, for owners, links to billing. Renders nothing otherwise. */
export function PlanLimitNotice({ error }: { error: unknown }) {
  const { org, can } = useOrg();
  if (!isApiError(error, "plan_limit_exceeded")) return null;
  return (
    <div data-form-error="" tabIndex={-1} className="sw-form-error">
      <Alert
        tone="warning"
        title="Plan limit reached"
        live
        actions={
          can("manageBilling") ? (
            <ButtonLink size="sm" to={`/orgs/${org.id}/settings/billing`}>
              See plans
            </ButtonLink>
          ) : undefined
        }
      >
        {userMessage(error)}
        {!can("manageBilling") && " An owner of this organisation can change the plan."}
      </Alert>
    </div>
  );
}
