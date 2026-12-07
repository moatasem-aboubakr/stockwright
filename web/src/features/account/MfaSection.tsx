import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { api, unwrap, unwrapVoid } from "../../api/client";
import { setCsrfToken } from "../../api/csrf";
import { isApiError } from "../../api/errors";
import { queryKeys } from "../../api/queryKeys";
import { useAuth, useMe } from "../../auth/AuthContext";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { CopyField } from "../../components/CopyField";
import { Dialog } from "../../components/Dialog";
import { TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { Panel } from "../../components/Page";
import { PasswordField } from "../../components/PasswordField";
import { QrCode } from "../../components/QrCode";
import { useToast } from "../../components/ToastContext";
import { useFormErrors } from "../../lib/forms";
import { RecoveryCodes } from "./RecoveryCodes";

/** "JBSWY3DPEHPK3PXP" -> "JBSW Y3DP EHPK 3PXP" for typing into an authenticator by hand. */
export function groupSecret(secret: string): string {
  return secret.replace(/\s+/g, "").replace(/(.{4})(?=.)/g, "$1 ");
}

export function MfaSection() {
  const me = useMe();
  const [dialog, setDialog] = useState<"setup" | "regenerate" | "disable" | null>(null);
  const enabled = me.user.mfa_enabled;
  const close = () => setDialog(null);
  return (
    <Panel
      title="Two-factor authentication"
      description="A code from an authenticator app on your phone is required at sign-in, in addition to your password."
      actions={enabled ? <Badge tone="success">On</Badge> : <Badge tone="warning">Off</Badge>}
    >
      <div className="sw-inline">
        {enabled ? (
          <>
            <Button onClick={() => setDialog("regenerate")}>New recovery codes</Button>
            <Button variant="ghost" onClick={() => setDialog("disable")}>
              Turn off
            </Button>
          </>
        ) : (
          <Button variant="primary" onClick={() => setDialog("setup")}>
            Set up two-factor authentication
          </Button>
        )}
      </div>
      {dialog === "setup" && <SetupDialog onClose={close} />}
      {dialog === "regenerate" && <RegenerateDialog onClose={close} />}
      {dialog === "disable" && <DisableDialog onClose={close} />}
    </Panel>
  );
}

function SetupDialog({ onClose }: { onClose: () => void }) {
  const me = useMe();
  const auth = useAuth();
  const queryClient = useQueryClient();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } = useFormErrors<
    "code" | "password"
  >();
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const setup = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/mfa/setup")),
  });
  const enable = useMutation({
    mutationFn: (value: string) =>
      unwrap(api.POST("/api/v1/auth/mfa/enable", { body: { password, code: value } })),
    onSuccess: async (result) => {
      // The session was rotated and every other session ended (as for a password change).
      setCsrfToken(result.csrf_token);
      setPassword("");
      setCodes(result.recovery_codes);
      await queryClient.invalidateQueries({ queryKey: queryKeys.sessions });
    },
    onError: (error) => {
      setCode("");
      if (isApiError(error, "invalid_password")) showErrors({ password: error.message });
      else if (isApiError(error, "invalid_mfa_code")) showErrors({ code: error.message });
      else showApiError(error);
    },
  });

  async function finish() {
    onClose();
    await auth.refresh();
  }

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = code.replace(/\s+/g, "");
    const problems: Partial<Record<"code" | "password", string>> = {};
    if (!/^\d{6}$/.test(value)) problems.code = "Enter the 6-digit code from your app.";
    if (!password) problems.password = "Enter your password.";
    if (Object.keys(problems).length > 0) {
      showErrors(problems);
      return;
    }
    enable.mutate(value);
  }

  if (codes) {
    return (
      <Dialog
        open
        onClose={() => void finish()}
        title="Two-factor authentication is on"
        size="md"
        footer={
          <Button variant="primary" onClick={() => void finish()} data-autofocus="">
            I've saved my codes
          </Button>
        }
      >
        <RecoveryCodes codes={codes} email={me.user.email} />
      </Dialog>
    );
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title="Set up two-factor authentication"
      size="md"
      dismissible={!enable.isPending}
      footer={
        setup.data && (
          <>
            <Button onClick={onClose}>Cancel</Button>
            <Button type="submit" form="mfa-setup" variant="primary" loading={enable.isPending}>
              Turn on
            </Button>
          </>
        )
      }
    >
      {!setup.data ? (
        <div className="sw-stack">
          <p>
            You'll need an authenticator app, such as the one built into your password manager or a
            dedicated app on your phone.
          </p>
          <FormError error={setup.error} />
          <div>
            <Button
              variant="primary"
              loading={setup.isPending}
              onClick={() => setup.mutate()}
              data-autofocus=""
            >
              Continue
            </Button>
          </div>
        </div>
      ) : (
        <form id="mfa-setup" ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
          <ErrorSummary items={summary} />
          <ol className="sw-steps">
            <li>
              <p>Scan this code with your authenticator app.</p>
              <div className="sw-qr-frame">
                <QrCode
                  value={setup.data.otpauth_uri}
                  label="QR code for adding Stockwright to an authenticator app"
                />
              </div>
              <CopyField
                label="Or enter this key by hand"
                description="Time-based, 6 digits, 30 seconds."
                value={groupSecret(setup.data.secret)}
              />
            </li>
            <li>
              <TextField
                label="Enter the 6-digit code the app shows"
                name="one-time-code"
                autoComplete="one-time-code"
                inputMode="numeric"
                maxLength={10}
                className="sw-field--code"
                data-autofocus=""
                value={code}
                onChange={(event) => setCode(event.target.value)}
                error={fieldErrors.code}
              />
            </li>
            <li>
              <PasswordField
                label="Confirm with your password"
                description="You will be signed out on your other devices."
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                error={fieldErrors.password}
              />
            </li>
          </ol>
          <FormError error={formError} />
        </form>
      )}
    </Dialog>
  );
}

function RegenerateDialog({ onClose }: { onClose: () => void }) {
  const me = useMe();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } =
    useFormErrors<"code">();
  const [code, setCode] = useState("");
  const regenerate = useMutation({
    mutationFn: (value: string) =>
      unwrap(api.POST("/api/v1/auth/mfa/recovery-codes", { body: { code: value } })),
    onError: (error) => {
      setCode("");
      if (isApiError(error, "invalid_mfa_code")) showErrors({ code: error.message });
      else showApiError(error);
    },
  });

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = code.replace(/\s+/g, "");
    if (!value) {
      showErrors({ code: "Enter the code from your app." });
      return;
    }
    regenerate.mutate(value);
  }

  if (regenerate.data) {
    return (
      <Dialog
        open
        onClose={onClose}
        title="New recovery codes"
        footer={
          <Button variant="primary" onClick={onClose} data-autofocus="">
            I've saved my codes
          </Button>
        }
      >
        <RecoveryCodes codes={regenerate.data.recovery_codes} email={me.user.email} />
      </Dialog>
    );
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title="Generate new recovery codes"
      description="Your current recovery codes stop working. Confirm with a code from your authenticator app."
      dismissible={!regenerate.isPending}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            type="submit"
            form="mfa-regenerate"
            variant="primary"
            loading={regenerate.isPending}
          >
            Generate codes
          </Button>
        </>
      }
    >
      <form id="mfa-regenerate" ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
        <ErrorSummary items={summary} />
        <TextField
          label="Authentication code"
          name="one-time-code"
          autoComplete="one-time-code"
          inputMode="numeric"
          maxLength={10}
          className="sw-field--code"
          value={code}
          onChange={(event) => setCode(event.target.value)}
          error={fieldErrors.code}
        />
        <FormError error={formError} />
      </form>
    </Dialog>
  );
}

function DisableDialog({ onClose }: { onClose: () => void }) {
  const auth = useAuth();
  const toast = useToast();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } = useFormErrors<
    "password" | "code"
  >();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
  const disable = useMutation({
    mutationFn: () =>
      unwrapVoid(
        api.POST("/api/v1/auth/mfa/disable", {
          body: useRecovery
            ? { password, recovery_code: code.trim() }
            : { password, code: code.replace(/\s+/g, "") },
        }),
      ),
    onSuccess: async () => {
      onClose();
      await auth.refresh();
      toast.show({ tone: "success", title: "Two-factor authentication is off" });
    },
    onError: (error) => {
      setCode("");
      if (isApiError(error, "invalid_password")) showErrors({ password: error.message });
      else if (isApiError(error, "invalid_mfa_code")) showErrors({ code: error.message });
      else showApiError(error, { recovery_code: "code" });
    },
  });

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const problems: Partial<Record<"password" | "code", string>> = {};
    if (!password) problems.password = "Enter your password.";
    if (!code.trim())
      problems.code = useRecovery ? "Enter a recovery code." : "Enter the code from your app.";
    if (Object.keys(problems).length > 0) {
      showErrors(problems);
      return;
    }
    disable.mutate();
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title="Turn off two-factor authentication?"
      description="Your account will be protected by your password alone."
      dismissible={!disable.isPending}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" form="mfa-disable" variant="danger" loading={disable.isPending}>
            Turn off
          </Button>
        </>
      }
    >
      <form id="mfa-disable" ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
        <ErrorSummary items={summary} />
        <PasswordField
          label="Password"
          autoComplete="current-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={fieldErrors.password}
        />
        <TextField
          key={useRecovery ? "recovery" : "code"}
          label={useRecovery ? "Recovery code" : "Authentication code"}
          autoComplete={useRecovery ? "off" : "one-time-code"}
          inputMode={useRecovery ? "text" : "numeric"}
          maxLength={useRecovery ? 32 : 10}
          value={code}
          onChange={(event) => setCode(event.target.value)}
          error={fieldErrors.code}
        />
        <div>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setUseRecovery((v) => !v);
              setCode("");
            }}
          >
            {useRecovery ? "Use an authentication code instead" : "Use a recovery code instead"}
          </Button>
        </div>
        <FormError error={formError} />
      </form>
    </Dialog>
  );
}
