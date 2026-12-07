import { useMutation } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { Link, useNavigate } from "react-router";

import { api, unwrap } from "../../api/client";
import { isApiError } from "../../api/errors";
import { useAuth, useMe } from "../../auth/AuthContext";
import { useOrg } from "../../auth/OrgContext";
import { Button } from "../../components/Button";
import { Dialog } from "../../components/Dialog";
import { ErrorSummary } from "../../components/ErrorSummary";
import { TextField } from "../../components/Field";
import { FormError } from "../../components/FormError";
import { Panel } from "../../components/Page";
import { PasswordField } from "../../components/PasswordField";
import { useToast } from "../../components/ToastContext";
import { useFormErrors } from "../../lib/forms";
import { RequireCapability, SettingsHeader } from "./common";

export default function DeleteOrgPage() {
  return (
    <div className="sw-stack sw-stack--lg">
      <SettingsHeader title="Delete organisation" />
      <RequireCapability capability="deleteOrg" what="delete the organisation">
        <DeletePanel />
      </RequireCapability>
    </div>
  );
}

function DeletePanel() {
  const { org } = useOrg();
  const [confirming, setConfirming] = useState(false);

  return (
    <Panel tone="danger" title={`Delete ${org.name}`}>
      <div className="sw-stack">
        <p>Deleting the organisation:</p>
        <ul className="sw-list">
          <li>removes access for every member and revokes all API keys immediately;</li>
          <li>
            permanently deletes its uploads, forecasts, models, order proposals and exports shortly
            afterwards;
          </li>
          <li>cancels a paid subscription, if there is one.</li>
        </ul>
        <p>
          This can&apos;t be undone. Consider a{" "}
          <Link to={`/orgs/${org.id}/settings/export`}>data export</Link> first.
        </p>
        <div>
          <Button variant="danger" onClick={() => setConfirming(true)}>
            Delete organisation
          </Button>
        </div>
      </div>
      {confirming && <DeleteOrgDialog onClose={() => setConfirming(false)} />}
    </Panel>
  );
}

type DeleteField = "confirm_slug" | "password" | "code";

/**
 * Typing the slug guards against mistakes (any member can read it); the password, and the second factor
 * when MFA is on, guard against a stolen session, as for account deletion.
 */
function DeleteOrgDialog({ onClose }: { onClose: () => void }) {
  const { org } = useOrg();
  const me = useMe();
  const auth = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } =
    useFormErrors<DeleteField>();
  const [typed, setTyped] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const mfa = me.user.mfa_enabled;
  const matches = typed.trim() === org.slug;
  const remove = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE("/api/v1/orgs/{org_id}", {
          params: { path: { org_id: org.id } },
          body: {
            confirm_slug: typed.trim(),
            password,
            ...(mfa
              ? /^\d{6,8}$/.test(code.trim())
                ? { code: code.trim() }
                : { recovery_code: code.trim() }
              : {}),
          },
        }),
      ),
    onSuccess: async () => {
      await navigate("/orgs", { replace: true });
      await auth.refresh();
      toast.show({
        tone: "success",
        title: `${org.name} is being deleted`,
        description: "Members have lost access; its data is removed in the background.",
      });
    },
    onError: (error) => {
      if (isApiError(error, "invalid_password")) showErrors({ password: error.message });
      else if (isApiError(error, "invalid_mfa_code")) showErrors({ code: error.message });
      else if (isApiError(error, "confirmation_mismatch"))
        showErrors({ confirm_slug: error.message });
      else showApiError(error, { recovery_code: "code" });
    },
  });

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!matches || remove.isPending) return;
    const problems: Partial<Record<DeleteField, string>> = {};
    if (!password) problems.password = "Enter your password.";
    if (mfa && !code.trim())
      problems.code = "Enter a code from your authenticator app or a recovery code.";
    if (Object.keys(problems).length > 0) {
      showErrors(problems);
      return;
    }
    remove.mutate();
  }

  return (
    <Dialog
      open
      onClose={onClose}
      role="alertdialog"
      title={`Delete ${org.name} permanently?`}
      description="All of its data will be deleted. Members and API keys lose access immediately."
      dismissible={!remove.isPending}
      footer={
        <>
          <Button onClick={onClose} disabled={remove.isPending} data-autofocus="">
            Cancel
          </Button>
          <Button
            type="submit"
            form="delete-org"
            variant="danger"
            loading={remove.isPending}
            disabled={!matches}
          >
            Delete organisation
          </Button>
        </>
      }
    >
      <form id="delete-org" ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
        <ErrorSummary items={summary} />
        <TextField
          label={
            <>
              Type <strong className="sw-mono">{org.slug}</strong> to confirm
            </>
          }
          autoComplete="off"
          autoCapitalize="off"
          spellCheck={false}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
          error={fieldErrors.confirm_slug}
        />
        <PasswordField
          label="Your password"
          autoComplete="current-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={fieldErrors.password}
        />
        {mfa && (
          <TextField
            label="Authentication or recovery code"
            autoComplete="one-time-code"
            maxLength={32}
            value={code}
            onChange={(event) => setCode(event.target.value)}
            error={fieldErrors.code}
          />
        )}
        <FormError error={formError} />
      </form>
    </Dialog>
  );
}
