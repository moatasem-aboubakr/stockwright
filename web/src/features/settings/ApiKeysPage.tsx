import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { api, unwrap, unwrapVoid } from "../../api/client";
import { isApiError } from "../../api/errors";
import { queryKeys } from "../../api/queryKeys";
import type { ApiKeyScope, ApiKeyView, CreatedApiKey } from "../../api/types";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { CopyField } from "../../components/CopyField";
import { DateTime } from "../../components/DateTime";
import { Dialog } from "../../components/Dialog";
import { Checkbox, Fieldset, TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { DataTable, type Column } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { useFormErrors } from "../../lib/forms";
import { RequireCapability, SettingsHeader } from "./common";
import { PlanLimitNotice } from "./PlanLimitNotice";

export const SCOPES: readonly { value: ApiKeyScope; label: string; description: string }[] = [
  {
    value: "ingest:write",
    label: "Ingest",
    description:
      "Send order lines to POST /api/v1/ingest/orders (for scripts that sync your sales).",
  },
  {
    value: "read",
    label: "Read",
    description: "Read job status and the read-only endpoints that allow API keys.",
  },
];

function scopeLabel(scope: ApiKeyScope): string {
  return SCOPES.find((s) => s.value === scope)?.label ?? scope;
}

export default function ApiKeysPage() {
  const [creating, setCreating] = useState(false);
  const { can } = useOrg();
  return (
    <div className="sw-stack sw-stack--lg">
      <SettingsHeader
        title="API keys"
        description="Keys let your own scripts send data to Stockwright. Each key belongs to this organisation and has only the scopes you give it."
        actions={
          can("manageApiKeys") && (
            <Button variant="primary" onClick={() => setCreating(true)}>
              Create API key
            </Button>
          )
        }
      />
      <RequireCapability capability="manageApiKeys" what="manage API keys">
        <KeyList />
        <CreateKeyDialog open={creating} onClose={() => setCreating(false)} />
      </RequireCapability>
    </div>
  );
}

function KeyList() {
  const { org } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [revoking, setRevoking] = useState<ApiKeyView | null>(null);
  const keys = useQuery({
    queryKey: queryKeys.apiKeys(org.id),
    queryFn: () =>
      unwrap(api.GET("/api/v1/orgs/{org_id}/api-keys", { params: { path: { org_id: org.id } } })),
  });

  const columns: Column<ApiKeyView>[] = [
    { id: "name", header: "Name", rowHeader: true, sortValue: (k) => k.name, cell: (k) => k.name },
    {
      id: "key",
      header: "Key",
      cell: (k) => <code className="sw-code">{`sw_${k.prefix}_…`}</code>,
    },
    {
      id: "scopes",
      header: "Scopes",
      cell: (k) => (
        <span className="sw-inline sw-inline--tight">
          {k.scopes.map((scope) => (
            <Badge key={scope}>{scopeLabel(scope)}</Badge>
          ))}
        </span>
      ),
    },
    {
      id: "created",
      header: "Created",
      sortValue: (k) => k.created_at,
      cell: (k) => <DateTime value={k.created_at} mode="date" />,
    },
    {
      id: "used",
      header: "Last used",
      sortValue: (k) => k.last_used_at,
      cell: (k) =>
        k.last_used_at ? (
          <DateTime value={k.last_used_at} mode="relative" />
        ) : (
          <span className="sw-muted">Never</span>
        ),
    },
    {
      id: "status",
      header: "Status",
      sortValue: (k) => (k.revoked_at ? 1 : 0),
      cell: (k) =>
        k.revoked_at ? <Badge tone="danger">Revoked</Badge> : <Badge tone="success">Active</Badge>,
    },
    {
      id: "actions",
      header: "Actions",
      hideHeader: true,
      align: "end",
      cell: (k) =>
        k.revoked_at ? null : (
          <Button size="sm" variant="ghost" onClick={() => setRevoking(k)}>
            Revoke <span className="sw-visually-hidden">{k.name}</span>
          </Button>
        ),
    },
  ];

  return (
    <>
      <DataTable
        caption="API keys"
        captionHidden
        columns={columns}
        rows={keys.data}
        rowKey={(k) => k.id}
        loading={keys.isPending}
        error={keys.error}
        onRetry={() => void keys.refetch()}
        empty="No API keys yet."
        defaultSort={{ columnId: "status", direction: "ascending" }}
      />
      <ConfirmDialog
        open={revoking !== null}
        onClose={() => setRevoking(null)}
        title={`Revoke “${revoking?.name ?? ""}”?`}
        confirmLabel="Revoke key"
        onConfirm={async () => {
          if (!revoking) return;
          await unwrapVoid(
            api.DELETE("/api/v1/orgs/{org_id}/api-keys/{key_id}", {
              params: { path: { org_id: org.id, key_id: revoking.id } },
            }),
          );
          await queryClient.invalidateQueries({ queryKey: queryKeys.apiKeys(org.id) });
          toast.show({ tone: "success", title: "API key revoked" });
        }}
      >
        <p>
          Requests using this key fail immediately. This can't be undone; create a new key if
          needed.
        </p>
      </ConfirmDialog>
    </>
  );
}

function CreateKeyDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [created, setCreated] = useState<CreatedApiKey | null>(null);
  function close() {
    setCreated(null);
    onClose();
  }
  if (!open) return null;
  return created ? (
    <Dialog
      open
      onClose={close}
      title="Copy your new API key"
      description="This is the only time the full key is shown. Store it in your password manager or secret store now."
      footer={
        <Button variant="primary" onClick={close} data-autofocus="">
          I've stored the key
        </Button>
      }
    >
      <div className="sw-stack">
        <CopyField label={`API key “${created.name}”`} value={created.key} />
        <Alert tone="warning">
          Anyone with this key can act with its scopes ({created.scopes.map(scopeLabel).join(", ")})
          for this organisation. If it leaks, revoke it.
        </Alert>
      </div>
    </Dialog>
  ) : (
    <NewKeyForm onCancel={close} onCreated={setCreated} />
  );
}

function NewKeyForm({
  onCancel,
  onCreated,
}: {
  onCancel: () => void;
  onCreated: (key: CreatedApiKey) => void;
}) {
  const { org } = useOrg();
  const queryClient = useQueryClient();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } = useFormErrors<
    "name" | "scopes"
  >();
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<ApiKeyScope[]>(["ingest:write"]);

  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/orgs/{org_id}/api-keys", {
          params: { path: { org_id: org.id } },
          body: { name: name.trim(), scopes },
        }),
      ),
    onSuccess: async (key) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.apiKeys(org.id) });
      onCreated(key);
    },
    onError: (error) => showApiError(error),
  });

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const problems: Partial<Record<"name" | "scopes", string>> = {};
    if (!name.trim()) problems.name = "Give the key a name, such as the script that will use it.";
    if (scopes.length === 0) problems.scopes = "Choose at least one scope.";
    if (Object.keys(problems).length > 0) {
      showErrors(problems);
      return;
    }
    create.mutate();
  }

  function toggle(scope: ApiKeyScope, checked: boolean) {
    setScopes((current) => (checked ? [...current, scope] : current.filter((s) => s !== scope)));
  }

  return (
    <Dialog
      open
      onClose={onCancel}
      title="Create API key"
      dismissible={!create.isPending}
      footer={
        <>
          <Button onClick={onCancel} disabled={create.isPending}>
            Cancel
          </Button>
          <Button type="submit" form="create-api-key" variant="primary" loading={create.isPending}>
            Create key
          </Button>
        </>
      }
    >
      <form id="create-api-key" ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
        <ErrorSummary items={summary} />
        <TextField
          label="Name"
          description="For your reference, e.g. “Nightly POS export”."
          maxLength={100}
          autoComplete="off"
          value={name}
          onChange={(event) => setName(event.target.value)}
          error={fieldErrors.name}
        />
        <Fieldset legend="Scopes" error={fieldErrors.scopes}>
          {SCOPES.map((scope) => (
            <Checkbox
              key={scope.value}
              label={scope.label}
              description={scope.description}
              checked={scopes.includes(scope.value)}
              onChange={(event) => toggle(scope.value, event.target.checked)}
              aria-invalid={fieldErrors.scopes ? true : undefined}
            />
          ))}
        </Fieldset>
        {isApiError(formError, "plan_limit_exceeded") ? (
          <PlanLimitNotice error={formError} />
        ) : (
          <FormError error={formError} />
        )}
      </form>
    </Dialog>
  );
}
