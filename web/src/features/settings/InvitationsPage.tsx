import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { api, unwrap, unwrapVoid } from "../../api/client";
import { isApiError } from "../../api/errors";
import { queryKeys } from "../../api/queryKeys";
import type { InvitationView, Role } from "../../api/types";
import { useOrg } from "../../auth/OrgContext";
import { ROLES, ROLE_DESCRIPTIONS, ROLE_LABELS } from "../../auth/roles";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DateTime } from "../../components/DateTime";
import { SelectField, TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { Panel } from "../../components/Page";
import { DataTable, type Column } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { useFormErrors } from "../../lib/forms";
import { RequireCapability, SettingsHeader } from "./common";
import { PlanLimitNotice } from "./PlanLimitNotice";

export default function InvitationsPage() {
  return (
    <div className="sw-stack sw-stack--lg">
      <SettingsHeader
        title="Invitations"
        description="Invite people by e-mail. Links expire after 7 days and work once."
      />
      <RequireCapability capability="manageInvitations" what="invite people">
        <InviteForm />
        <PendingInvitations />
      </RequireCapability>
    </div>
  );
}

function InviteForm() {
  const { org, role: actorRole } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError, clearErrors } =
    useFormErrors<"email" | "role">();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("analyst");
  const roles = actorRole === "owner" ? ROLES : ROLES.filter((r) => r !== "owner");

  const invite = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/orgs/{org_id}/invitations", {
          params: { path: { org_id: org.id } },
          body: { email: email.trim(), role },
        }),
      ),
    onSuccess: async (created) => {
      clearErrors();
      setEmail("");
      await queryClient.invalidateQueries({ queryKey: queryKeys.invitations(org.id) });
      toast.show({ tone: "success", title: `Invitation sent to ${created.email}` });
    },
    onError: (error) => {
      if (isApiError(error, "already_member")) showErrors({ email: error.message });
      else showApiError(error);
    },
  });

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!email.trim()) {
      showErrors({ email: "Enter an e-mail address." });
      return;
    }
    invite.mutate();
  }

  return (
    <Panel title="Invite someone">
      <form ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
        <ErrorSummary items={summary} />
        <div className="sw-form-row">
          <TextField
            label="E-mail address"
            type="email"
            name="invite-email"
            autoComplete="off"
            inputMode="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            error={fieldErrors.email}
          />
          <SelectField
            label="Role"
            value={role}
            options={roles.map((r) => ({ value: r, label: ROLE_LABELS[r] }))}
            onChange={(event) => setRole(event.target.value as Role)}
            description={ROLE_DESCRIPTIONS[role]}
            error={fieldErrors.role}
          />
        </div>
        {isApiError(formError, "plan_limit_exceeded") ? (
          <PlanLimitNotice error={formError} />
        ) : (
          <FormError error={formError} />
        )}
        <div>
          <Button type="submit" variant="primary" loading={invite.isPending}>
            Send invitation
          </Button>
        </div>
      </form>
    </Panel>
  );
}

function PendingInvitations() {
  const { org } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [revoking, setRevoking] = useState<InvitationView | null>(null);
  const invitations = useQuery({
    queryKey: queryKeys.invitations(org.id),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/invitations", { params: { path: { org_id: org.id } } }),
      ),
  });

  const columns: Column<InvitationView>[] = [
    {
      id: "email",
      header: "E-mail",
      rowHeader: true,
      sortValue: (i) => i.email,
      cell: (i) => i.email,
    },
    {
      id: "role",
      header: "Role",
      sortValue: (i) => ROLES.indexOf(i.role),
      cell: (i) => <Badge>{ROLE_LABELS[i.role]}</Badge>,
    },
    {
      id: "sent",
      header: "Sent",
      sortValue: (i) => i.created_at,
      cell: (i) => <DateTime value={i.created_at} />,
    },
    {
      id: "expires",
      header: "Expires",
      sortValue: (i) => i.expires_at,
      cell: (i) => <DateTime value={i.expires_at} mode="relative" />,
    },
    {
      id: "actions",
      header: "Actions",
      hideHeader: true,
      align: "end",
      cell: (i) => (
        <Button size="sm" variant="ghost" onClick={() => setRevoking(i)}>
          Revoke <span className="sw-visually-hidden">invitation for {i.email}</span>
        </Button>
      ),
    },
  ];

  return (
    <Panel title="Pending invitations">
      <DataTable
        caption="Pending invitations"
        captionHidden
        columns={columns}
        rows={invitations.data}
        rowKey={(i) => i.id}
        loading={invitations.isPending}
        error={invitations.error}
        onRetry={() => void invitations.refetch()}
        empty="No pending invitations."
        defaultSort={{ columnId: "sent", direction: "descending" }}
      />
      <ConfirmDialog
        open={revoking !== null}
        onClose={() => setRevoking(null)}
        title={`Revoke the invitation for ${revoking?.email ?? ""}?`}
        confirmLabel="Revoke invitation"
        onConfirm={async () => {
          if (!revoking) return;
          await unwrapVoid(
            api.DELETE("/api/v1/orgs/{org_id}/invitations/{invitation_id}", {
              params: { path: { org_id: org.id, invitation_id: revoking.id } },
            }),
          );
          await queryClient.invalidateQueries({ queryKey: queryKeys.invitations(org.id) });
          toast.show({ tone: "success", title: "Invitation revoked" });
        }}
      >
        <p>The link in their e-mail will stop working. You can invite them again later.</p>
      </ConfirmDialog>
    </Panel>
  );
}
