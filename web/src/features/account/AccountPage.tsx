import { useMutation } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { Link, useNavigate } from "react-router";

import { api, unwrap } from "../../api/client";
import { isApiError } from "../../api/errors";
import { useAuth, useMe } from "../../auth/AuthContext";
import { Alert } from "../../components/Alert";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { DateTime } from "../../components/DateTime";
import { Dialog } from "../../components/Dialog";
import { TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { DescriptionList, PageHeader, Panel, usePageTitle } from "../../components/Page";
import { PasswordField } from "../../components/PasswordField";
import { useFormErrors } from "../../lib/forms";

export default function AccountPage() {
  usePageTitle("Account");
  const me = useMe();
  const [deleting, setDeleting] = useState(false);
  return (
    <div className="sw-stack sw-stack--lg">
      <PageHeader eyebrow="Your account" title="Account" />
      <Panel title="Profile">
        <DescriptionList
          items={[
            { term: "Name", detail: me.user.display_name },
            {
              term: "E-mail address",
              detail: (
                <span className="sw-inline sw-inline--tight">
                  {me.user.email}
                  {me.user.email_verified ? (
                    <Badge tone="success">Confirmed</Badge>
                  ) : (
                    <Badge tone="warning">Not confirmed</Badge>
                  )}
                </span>
              ),
            },
            { term: "Member since", detail: <DateTime value={me.user.created_at} mode="date" /> },
          ]}
        />
      </Panel>
      <Panel tone="danger" title="Delete your account">
        <div className="sw-stack">
          <p>
            Your personal details are erased and you're signed out everywhere. Organisations where
            you are the only member are deleted with their data. If you're the only owner of an
            organisation that has other members, transfer ownership first.
          </p>
          <div>
            <Button variant="danger" onClick={() => setDeleting(true)}>
              Delete account
            </Button>
          </div>
        </div>
      </Panel>
      {deleting && <DeleteAccountDialog onClose={() => setDeleting(false)} />}
    </div>
  );
}

function DeleteAccountDialog({ onClose }: { onClose: () => void }) {
  const me = useMe();
  const auth = useAuth();
  const navigate = useNavigate();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } = useFormErrors<
    "password" | "code"
  >();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const mfa = me.user.mfa_enabled;
  const remove = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE("/api/v1/auth/account", {
          body: {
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
      await auth.forget(null);
      await navigate("/sign-in", {
        replace: true,
        state: { notice: "Your account was deleted. Thank you for using Stockwright." },
      });
    },
    onError: (error) => {
      if (isApiError(error, "invalid_password")) showErrors({ password: error.message });
      else if (isApiError(error, "invalid_mfa_code")) showErrors({ code: error.message });
      else showApiError(error, { recovery_code: "code" });
    },
  });

  const blocking = isApiError(formError, "ownership_transfer_required")
    ? me.orgs.filter((org) => {
        const ids = formError.details.org_ids;
        return Array.isArray(ids) && ids.includes(org.id);
      })
    : [];

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const problems: Partial<Record<"password" | "code", string>> = {};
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
      title="Delete your account permanently?"
      description="This can't be undone."
      dismissible={!remove.isPending}
      footer={
        <>
          <Button onClick={onClose} disabled={remove.isPending} data-autofocus="">
            Cancel
          </Button>
          <Button type="submit" form="delete-account" variant="danger" loading={remove.isPending}>
            Delete account
          </Button>
        </>
      }
    >
      <form id="delete-account" ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
        <ErrorSummary items={summary} />
        <PasswordField
          label="Password"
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
        {blocking.length > 0 ? (
          <div data-form-error="" tabIndex={-1} className="sw-form-error">
            <Alert tone="warning" title="Transfer ownership first" live>
              <p>You're the only owner of:</p>
              <ul className="sw-list">
                {blocking.map((org) => (
                  <li key={org.id}>
                    <Link to={`/orgs/${org.id}/settings/members`} onClick={onClose}>
                      {org.name}
                    </Link>
                  </li>
                ))}
              </ul>
              <p>Make another member an owner, or remove the other members, then try again.</p>
            </Alert>
          </div>
        ) : (
          <FormError error={formError} />
        )}
      </form>
    </Dialog>
  );
}
