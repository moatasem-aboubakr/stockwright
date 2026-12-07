import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { api, unwrap } from "../../api/client";
import { queryKeys } from "../../api/queryKeys";
import { useAuth } from "../../auth/AuthContext";
import { useOrg } from "../../auth/OrgContext";
import { ROLE_LABELS } from "../../auth/roles";
import { Button } from "../../components/Button";
import { DateTime } from "../../components/DateTime";
import { TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { DescriptionList, Panel } from "../../components/Page";
import { ErrorState, LoadingState } from "../../components/Status";
import { useToast } from "../../components/ToastContext";
import { useFormErrors } from "../../lib/forms";
import { SettingsHeader } from "./common";
import { planLabel } from "./plans";

export default function OrganisationPage() {
  const { org, role, can } = useOrg();
  const details = useQuery({
    queryKey: queryKeys.orgDetails(org.id),
    queryFn: () =>
      unwrap(api.GET("/api/v1/orgs/{org_id}", { params: { path: { org_id: org.id } } })),
  });

  return (
    <div className="sw-stack sw-stack--lg">
      <SettingsHeader title="Organisation" description="The name and plan of this organisation." />
      <Panel title="Details">
        {details.isPending ? (
          <LoadingState lines={3} />
        ) : details.isError ? (
          <ErrorState error={details.error} onRetry={() => void details.refetch()} />
        ) : (
          <DescriptionList
            items={[
              { term: "Name", detail: details.data.name },
              { term: "Identifier", detail: <span className="sw-mono">{details.data.slug}</span> },
              { term: "Plan", detail: planLabel(details.data.plan) },
              { term: "Your role", detail: ROLE_LABELS[role] },
              { term: "Created", detail: <DateTime value={details.data.created_at} mode="date" /> },
            ]}
          />
        )}
      </Panel>
      {can("renameOrg") && <RenamePanel currentName={org.name} />}
    </div>
  );
}

function RenamePanel({ currentName }: { currentName: string }) {
  const { org } = useOrg();
  const auth = useAuth();
  const toast = useToast();
  const queryClient = useQueryClient();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError, clearErrors } =
    useFormErrors<"name">();
  const [name, setName] = useState(currentName);
  const rename = useMutation({
    mutationFn: (value: string) =>
      unwrap(
        api.PATCH("/api/v1/orgs/{org_id}", {
          params: { path: { org_id: org.id } },
          body: { name: value },
        }),
      ),
    onSuccess: async (updated) => {
      clearErrors();
      queryClient.setQueryData(queryKeys.orgDetails(org.id), updated);
      await auth.refresh();
      toast.show({ tone: "success", title: "Organisation renamed" });
    },
    onError: (error) => showApiError(error),
  });

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = name.trim();
    if (!value) {
      showErrors({ name: "Enter a name." });
      return;
    }
    if (value === currentName) return;
    rename.mutate(value);
  }

  return (
    <Panel
      title="Rename"
      description="The identifier stays the same, so links and integrations keep working."
    >
      <form ref={formRef} className="sw-stack sw-form-narrow" onSubmit={submit} noValidate>
        <ErrorSummary items={summary} />
        <TextField
          label="Organisation name"
          name="organization"
          autoComplete="organization"
          maxLength={100}
          value={name}
          onChange={(event) => setName(event.target.value)}
          error={fieldErrors.name}
        />
        <FormError error={formError} />
        <div>
          <Button type="submit" variant="primary" loading={rename.isPending}>
            Save name
          </Button>
        </div>
      </form>
    </Panel>
  );
}
