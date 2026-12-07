import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { api, unwrap, unwrapVoid } from "../../api/client";
import { userMessage } from "../../api/errors";
import { queryKeys } from "../../api/queryKeys";
import type { MemberView, Role } from "../../api/types";
import { useAuth, useMe } from "../../auth/AuthContext";
import { useOrg } from "../../auth/OrgContext";
import { ROLES, ROLE_DESCRIPTIONS, ROLE_LABELS } from "../../auth/roles";
import { Badge } from "../../components/Badge";
import { Button, ButtonLink } from "../../components/Button";
import { Checkbox, Select } from "../../components/Field";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DateTime } from "../../components/DateTime";
import { Panel } from "../../components/Page";
import { DataTable, type Column } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { SettingsHeader } from "./common";

/** What the signed-in member may do to one row, mirroring services/members.py (the API decides). */
export interface MemberPermissions {
  canChangeRole: boolean;
  roleOptions: readonly Role[];
  canRemove: boolean;
  isSelf: boolean;
  lastOwner: boolean;
}

export function memberPermissions(
  member: MemberView,
  actor: { userId: string; role: Role },
  ownerCount: number,
): MemberPermissions {
  const isSelf = member.user_id === actor.userId;
  const actorIsOwner = actor.role === "owner";
  const actorIsAdmin = actorIsOwner || actor.role === "admin";
  const targetIsOwner = member.role === "owner";
  const lastOwner = targetIsOwner && ownerCount <= 1;
  const canChangeRole = actorIsAdmin && (!targetIsOwner || actorIsOwner) && !lastOwner;
  const roleOptions = actorIsOwner ? ROLES : ROLES.filter((role) => role !== "owner");
  const canRemove = !lastOwner && (isSelf || (actorIsAdmin && (!targetIsOwner || actorIsOwner)));
  return { canChangeRole, roleOptions, canRemove, isSelf, lastOwner };
}

type PendingAction =
  | { kind: "remove"; member: MemberView }
  | { kind: "transfer"; member: MemberView }
  | { kind: "role"; member: MemberView; role: Role };

export default function MembersPage() {
  const { org, role: actorRole, can } = useOrg();
  const me = useMe();
  const auth = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState<PendingAction | null>(null);
  const [stepDown, setStepDown] = useState(true);

  const members = useQuery({
    queryKey: queryKeys.members(org.id),
    queryFn: () =>
      unwrap(api.GET("/api/v1/orgs/{org_id}/members", { params: { path: { org_id: org.id } } })),
  });
  const ownerCount = members.data?.filter((m) => m.role === "owner").length ?? 0;
  const actor = { userId: me.user.id, role: actorRole };

  async function changeRole(userId: string, role: Role) {
    await unwrap(
      api.PATCH("/api/v1/orgs/{org_id}/members/{user_id}", {
        params: { path: { org_id: org.id, user_id: userId } },
        body: { role },
      }),
    );
  }

  async function afterChange(touchesSelf: boolean) {
    await queryClient.invalidateQueries({ queryKey: queryKeys.members(org.id) });
    if (touchesSelf) await auth.refresh();
  }

  const quickRole = useMutation({
    mutationFn: ({ member, role }: { member: MemberView; role: Role }) =>
      changeRole(member.user_id, role),
    onSuccess: async (_data, { member, role }) => {
      await afterChange(false);
      toast.show({
        tone: "success",
        title: `${member.display_name} is now ${ROLE_LABELS[role].toLowerCase()}`,
      });
    },
    onError: (error) =>
      toast.show({
        tone: "danger",
        title: "The role wasn't changed",
        description: userMessage(error),
      }),
  });

  function requestRoleChange(member: MemberView, role: Role) {
    if (role === member.role) return;
    if (role === "owner") setPending({ kind: "transfer", member });
    else if (member.user_id === me.user.id || member.role === "owner")
      setPending({ kind: "role", member, role });
    else quickRole.mutate({ member, role });
  }

  const columns: Column<MemberView>[] = [
    {
      id: "name",
      header: "Member",
      rowHeader: true,
      sortValue: (m) => m.display_name,
      cell: (m) => (
        <span className="sw-cell-stack">
          <span>
            {m.display_name}
            {m.user_id === me.user.id && <span className="sw-muted"> (you)</span>}
          </span>
          <span className="sw-muted">{m.email}</span>
        </span>
      ),
    },
    {
      id: "role",
      header: "Role",
      sortValue: (m) => ROLES.indexOf(m.role),
      cell: (m) => {
        const permissions = memberPermissions(m, actor, ownerCount);
        if (!permissions.canChangeRole) {
          return (
            <span className="sw-cell-stack">
              <Badge tone={m.role === "owner" ? "accent" : "neutral"}>{ROLE_LABELS[m.role]}</Badge>
              {permissions.lastOwner && can("manageMembers") && (
                <span className="sw-muted sw-text-sm">Only owner</span>
              )}
            </span>
          );
        }
        return (
          <Select
            aria-label={`Role of ${m.display_name}`}
            value={m.role}
            disabled={quickRole.isPending}
            options={permissions.roleOptions.map((role) => ({
              value: role,
              label: ROLE_LABELS[role],
            }))}
            onChange={(event) => requestRoleChange(m, event.target.value as Role)}
          />
        );
      },
    },
    {
      id: "joined",
      header: "Joined",
      sortValue: (m) => m.joined_at,
      cell: (m) => <DateTime value={m.joined_at} mode="date" />,
    },
    {
      id: "actions",
      header: "Actions",
      hideHeader: true,
      align: "end",
      cell: (m) => {
        const permissions = memberPermissions(m, actor, ownerCount);
        if (!permissions.canRemove) return null;
        return (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setPending({ kind: "remove", member: m })}
          >
            {permissions.isSelf ? (
              "Leave"
            ) : (
              <>
                Remove <span className="sw-visually-hidden">{m.display_name}</span>
              </>
            )}
          </Button>
        );
      },
    },
  ];

  return (
    <div className="sw-stack sw-stack--lg">
      <SettingsHeader
        title="Members"
        description="People with access to this organisation and what each may do."
        actions={
          can("manageInvitations") && (
            <ButtonLink to={`/orgs/${org.id}/settings/invitations`} variant="primary">
              Invite people
            </ButtonLink>
          )
        }
      />
      <DataTable
        caption="Members"
        captionHidden
        columns={columns}
        rows={members.data}
        rowKey={(m) => m.user_id}
        loading={members.isPending}
        error={members.error}
        onRetry={() => void members.refetch()}
        defaultSort={{ columnId: "role", direction: "ascending" }}
      />
      <Panel title="Roles" headingLevel={2}>
        <dl className="sw-dl sw-dl--wide">
          {ROLES.map((role) => (
            <div className="sw-dl__row" key={role}>
              <dt>{ROLE_LABELS[role]}</dt>
              <dd>{ROLE_DESCRIPTIONS[role]}</dd>
            </div>
          ))}
        </dl>
      </Panel>

      <ConfirmDialog
        open={pending?.kind === "remove"}
        onClose={() => setPending(null)}
        title={
          pending?.kind === "remove" && pending.member.user_id === me.user.id
            ? `Leave ${org.name}?`
            : `Remove ${pending?.member.display_name ?? ""}?`
        }
        confirmLabel={
          pending?.member.user_id === me.user.id ? "Leave organisation" : "Remove member"
        }
        onConfirm={async () => {
          if (pending?.kind !== "remove") return;
          const leaving = pending.member.user_id === me.user.id;
          await unwrapVoid(
            api.DELETE("/api/v1/orgs/{org_id}/members/{user_id}", {
              params: { path: { org_id: org.id, user_id: pending.member.user_id } },
            }),
          );
          if (leaving) {
            await navigate("/orgs", { replace: true });
            await auth.refresh();
            toast.show({ tone: "success", title: `You left ${org.name}` });
          } else {
            await afterChange(false);
            toast.show({ tone: "success", title: `${pending.member.display_name} was removed` });
          }
        }}
      >
        <p>
          {pending?.member.user_id === me.user.id
            ? "You'll lose access to this organisation's data immediately. Someone with the Admin role can invite you again."
            : "They lose access immediately. Their past actions stay in the audit log."}
        </p>
      </ConfirmDialog>

      <ConfirmDialog
        open={pending?.kind === "role"}
        onClose={() => setPending(null)}
        tone="primary"
        title={
          pending?.kind === "role"
            ? `Change ${pending.member.user_id === me.user.id ? "your" : `${pending.member.display_name}'s`} role to ${ROLE_LABELS[pending.role]}?`
            : ""
        }
        confirmLabel="Change role"
        onConfirm={async () => {
          if (pending?.kind !== "role") return;
          await changeRole(pending.member.user_id, pending.role);
          await afterChange(pending.member.user_id === me.user.id);
          toast.show({ tone: "success", title: "Role changed" });
        }}
      >
        {pending?.kind === "role" && (
          <p>
            {ROLE_DESCRIPTIONS[pending.role]}{" "}
            {pending.member.user_id === me.user.id && "You may not be able to undo this yourself."}
          </p>
        )}
      </ConfirmDialog>

      <ConfirmDialog
        open={pending?.kind === "transfer"}
        onClose={() => setPending(null)}
        tone="primary"
        title={`Make ${pending?.member.display_name ?? ""} an owner?`}
        confirmLabel="Transfer ownership"
        onConfirm={async () => {
          if (pending?.kind !== "transfer") return;
          await changeRole(pending.member.user_id, "owner");
          try {
            if (stepDown) await changeRole(me.user.id, "admin");
          } finally {
            await afterChange(true);
          }
          toast.show({
            tone: "success",
            title: `${pending.member.display_name} is now an owner`,
            description: stepDown ? "Your role is now Admin." : undefined,
          });
        }}
      >
        <p>
          Owners control billing, ownership and deleting the organisation. An organisation can have
          several owners.
        </p>
        <Checkbox
          label="Change my role to Admin afterwards"
          description="Leave this ticked to hand over ownership rather than share it."
          checked={stepDown}
          onChange={(event) => setStepDown(event.target.checked)}
        />
      </ConfirmDialog>
    </div>
  );
}
