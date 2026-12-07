import { useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { useNavigate } from "react-router";

import { api, unwrap } from "../../api/client";
import { queryKeys } from "../../api/queryKeys";
import { useAuth, useMe } from "../../auth/AuthContext";
import { Button, ButtonLink } from "../../components/Button";
import { TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { PageHeader, Panel, usePageTitle } from "../../components/Page";
import { useToast } from "../../components/ToastContext";
import { useFormErrors } from "../../lib/forms";

/** /orgs/new */
export function CreateOrgPage() {
  usePageTitle("New organisation");
  const me = useMe();
  const auth = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const queryClient = useQueryClient();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } =
    useFormErrors<"name">();
  const [name, setName] = useState("");
  const [pending, setPending] = useState(false);

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim()) {
      showErrors({ name: "Enter a name for the organisation." });
      return;
    }
    setPending(true);
    try {
      const org = await unwrap(api.POST("/api/v1/orgs", { body: { name: name.trim() } }));
      await auth.refresh();
      await queryClient.invalidateQueries({ queryKey: queryKeys.orgs });
      toast.show({ tone: "success", title: `${org.name} is ready` });
      await navigate(`/orgs/${org.id}`);
    } catch (error) {
      setPending(false);
      showApiError(error);
    }
  }

  return (
    <div className="sw-stack sw-stack--lg sw-narrow-page">
      <PageHeader
        title="New organisation"
        description="Usually one per business. You'll be its owner and can invite your team next."
      />
      <Panel>
        <form ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
          <ErrorSummary items={summary} />
          <TextField
            label="Organisation name"
            description="Shown to your teammates; you can change it later."
            name="organization"
            autoComplete="organization"
            maxLength={100}
            value={name}
            onChange={(event) => setName(event.target.value)}
            error={fieldErrors.name}
          />
          <FormError error={formError} />
          <div className="sw-inline">
            <Button type="submit" variant="primary" loading={pending}>
              Create organisation
            </Button>
            {me.orgs.length > 0 && <ButtonLink to="/orgs">Cancel</ButtonLink>}
          </div>
        </form>
      </Panel>
    </div>
  );
}
