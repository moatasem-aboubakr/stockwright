import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { useNavigate } from "react-router";

import { api, unwrap, unwrapVoid } from "../../api/client";
import { setCsrfToken } from "../../api/csrf";
import { isApiError } from "../../api/errors";
import { queryKeys } from "../../api/queryKeys";
import type { SessionView } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DateTime } from "../../components/DateTime";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { PageHeader, Panel, usePageTitle } from "../../components/Page";
import { PasswordField } from "../../components/PasswordField";
import { DataTable, type Column } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { passwordProblem, useFormErrors } from "../../lib/forms";
import { PASSWORD_HINT } from "../auth/SignUpPage";
import { MfaSection } from "./MfaSection";
import { describeUserAgent } from "./userAgent";

export default function SecurityPage() {
  usePageTitle("Security");
  return (
    <div className="sw-stack sw-stack--lg">
      <PageHeader
        eyebrow="Your account"
        title="Security"
        description="Your password, two-factor authentication and where you're signed in."
      />
      <MfaSection />
      <PasswordPanel />
      <SessionsPanel />
    </div>
  );
}

type PasswordInput = "current_password" | "new_password" | "confirm";

function PasswordPanel() {
  const toast = useToast();
  const queryClient = useQueryClient();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError, clearErrors } =
    useFormErrors<PasswordInput>();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const change = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/auth/password/change", {
          body: { current_password: current, new_password: next },
        }),
      ),
    onSuccess: async (result) => {
      setCsrfToken(result.csrf_token);
      clearErrors();
      setCurrent("");
      setNext("");
      setConfirm("");
      await queryClient.invalidateQueries({ queryKey: queryKeys.sessions });
      toast.show({
        tone: "success",
        title: "Password changed",
        description: "You were signed out on your other devices.",
      });
    },
    onError: (error) => {
      if (isApiError(error, "invalid_password")) showErrors({ current_password: error.message });
      else if (isApiError(error, "weak_password")) showErrors({ new_password: error.message });
      else showApiError(error);
    },
  });

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const problems: Partial<Record<PasswordInput, string>> = {};
    if (!current) problems.current_password = "Enter your current password.";
    const weak = passwordProblem(next);
    if (weak) problems.new_password = weak;
    else if (next !== confirm) problems.confirm = "The passwords don't match.";
    if (Object.keys(problems).length > 0) {
      showErrors(problems);
      return;
    }
    change.mutate();
  }

  return (
    <Panel title="Password" description="Changing it signs you out everywhere else.">
      <form ref={formRef} className="sw-stack sw-form-narrow" onSubmit={submit} noValidate>
        <ErrorSummary items={summary} />
        <PasswordField
          label="Current password"
          autoComplete="current-password"
          value={current}
          onChange={(event) => setCurrent(event.target.value)}
          error={fieldErrors.current_password}
        />
        <PasswordField
          label="New password"
          autoComplete="new-password"
          description={PASSWORD_HINT}
          value={next}
          onChange={(event) => setNext(event.target.value)}
          error={fieldErrors.new_password}
        />
        <PasswordField
          label="Confirm new password"
          autoComplete="new-password"
          value={confirm}
          onChange={(event) => setConfirm(event.target.value)}
          error={fieldErrors.confirm}
        />
        <FormError error={formError} />
        <div>
          <Button type="submit" variant="primary" loading={change.isPending}>
            Change password
          </Button>
        </div>
      </form>
    </Panel>
  );
}

function SessionsPanel() {
  const auth = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [revoking, setRevoking] = useState<SessionView | null>(null);
  const sessions = useQuery({
    queryKey: queryKeys.sessions,
    queryFn: () => unwrap(api.GET("/api/v1/auth/sessions")),
  });

  const columns: Column<SessionView>[] = [
    {
      id: "device",
      header: "Device",
      rowHeader: true,
      sortValue: (s) => describeUserAgent(s.user_agent),
      cell: (s) => (
        <span className="sw-cell-stack">
          <span>
            {describeUserAgent(s.user_agent)}{" "}
            {s.current && <Badge tone="accent">This device</Badge>}
          </span>
        </span>
      ),
    },
    { id: "ip", header: "IP address", cell: (s) => <span className="sw-mono">{s.ip ?? "—"}</span> },
    {
      id: "created",
      header: "Signed in",
      sortValue: (s) => s.created_at,
      cell: (s) => <DateTime value={s.created_at} />,
    },
    {
      id: "seen",
      header: "Last active",
      sortValue: (s) => s.last_seen_at,
      cell: (s) => <DateTime value={s.last_seen_at} mode="relative" />,
    },
    {
      id: "actions",
      header: "Actions",
      hideHeader: true,
      align: "end",
      cell: (s) => (
        <Button size="sm" variant="ghost" onClick={() => setRevoking(s)}>
          {s.current ? "Sign out" : "Revoke"}{" "}
          <span className="sw-visually-hidden">{describeUserAgent(s.user_agent)} session</span>
        </Button>
      ),
    },
  ];

  return (
    <Panel
      title="Where you're signed in"
      description="Revoke any session you don't recognise, then change your password."
    >
      <DataTable
        caption="Active sessions"
        captionHidden
        columns={columns}
        rows={sessions.data}
        rowKey={(s) => s.id}
        loading={sessions.isPending}
        error={sessions.error}
        onRetry={() => void sessions.refetch()}
        defaultSort={{ columnId: "seen", direction: "descending" }}
      />
      <ConfirmDialog
        open={revoking !== null}
        onClose={() => setRevoking(null)}
        title={revoking?.current ? "Sign out of this device?" : "Revoke this session?"}
        confirmLabel={revoking?.current ? "Sign out" : "Revoke session"}
        onConfirm={async () => {
          if (!revoking) return;
          await unwrapVoid(
            api.DELETE("/api/v1/auth/sessions/{session_id}", {
              params: { path: { session_id: revoking.id } },
            }),
          );
          if (revoking.current) {
            await auth.forget("signed_out");
            await navigate("/sign-in", { replace: true });
            return;
          }
          await queryClient.invalidateQueries({ queryKey: queryKeys.sessions });
          toast.show({ tone: "success", title: "Session revoked" });
        }}
      >
        <p>
          {revoking?.current
            ? "You'll need to sign in again on this device."
            : `${describeUserAgent(revoking?.user_agent)} will be signed out immediately.`}
        </p>
      </ConfirmDialog>
    </Panel>
  );
}
