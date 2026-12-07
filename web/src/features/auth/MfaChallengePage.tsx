import { useState, type SubmitEvent } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { setCsrfToken } from "../../api/csrf";
import { isApiError, userMessage } from "../../api/errors";
import { useAuth } from "../../auth/AuthContext";
import { Alert } from "../../components/Alert";
import { Button, ButtonLink } from "../../components/Button";
import { TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { usePageTitle } from "../../components/Page";
import { LoadingState } from "../../components/Status";
import { AuthLayout } from "../../layout/AuthLayout";
import { useFormErrors } from "../../lib/forms";
import { safeNextPath } from "../../lib/navigation";

type Mode = "code" | "recovery";

/** The second sign-in step: a TOTP code from the authenticator app, or a single-use recovery code. */
export function MfaChallengePage() {
  usePageTitle("Two-factor authentication");
  const auth = useAuth();
  const [params] = useSearchParams();
  const next = safeNextPath(params.get("next"));

  if (auth.status === "authenticated") return <Navigate to={next} replace />;
  return (
    <AuthLayout footer={<Link to="/sign-in">Back to sign in</Link>}>
      <h1 className="sw-auth__title">Two-factor authentication</h1>
      {auth.status === "loading" && <LoadingState lines={2} />}
      {(auth.status === "anonymous" || auth.status === "error") && (
        <Alert tone="info" actions={<ButtonLink to="/sign-in">Sign in again</ButtonLink>}>
          {auth.status === "error"
            ? userMessage(auth.error)
            : "This sign-in attempt has expired or was already completed."}
        </Alert>
      )}
      {auth.status === "mfa_pending" && <MfaForm next={next} />}
    </AuthLayout>
  );
}

function MfaForm({ next }: { next: string }) {
  const auth = useAuth();
  const navigate = useNavigate();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError, clearErrors } =
    useFormErrors<"code">();
  const [mode, setMode] = useState<Mode>("code");
  const [code, setCode] = useState("");
  const [pending, setPending] = useState(false);
  const [leaving, setLeaving] = useState(false);

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = mode === "code" ? code.replace(/\s+/g, "") : code.trim();
    if (!value) {
      showErrors({
        code: mode === "code" ? "Enter the 6-digit code." : "Enter one of your recovery codes.",
      });
      return;
    }
    setPending(true);
    try {
      const result = await unwrap(
        api.POST("/api/v1/auth/login/mfa", {
          body: mode === "code" ? { code: value } : { recovery_code: value },
        }),
      );
      setCsrfToken(result.csrf_token);
      await auth.refresh();
      await navigate(next, { replace: true });
    } catch (error) {
      setPending(false);
      setCode("");
      if (isApiError(error, "invalid_mfa_code")) showErrors({ code: error.message });
      else showApiError(error, { code: "code", recovery_code: "code" });
    }
  }

  async function useOtherAccount() {
    setLeaving(true);
    try {
      await auth.signOut();
      await navigate("/sign-in", { replace: true });
    } catch (error) {
      setLeaving(false);
      showErrors({}, error);
    }
  }

  function switchMode() {
    setMode((m) => (m === "code" ? "recovery" : "code"));
    setCode("");
    clearErrors();
  }

  return (
    <form ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
      <ErrorSummary items={summary} />
      <p className="sw-muted">
        {mode === "code"
          ? "Open your authenticator app and enter the current code for Stockwright."
          : "Enter one of the recovery codes you saved when you set up two-factor authentication. Each code works once."}
      </p>
      {mode === "code" ? (
        <TextField
          key="code"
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
      ) : (
        <TextField
          key="recovery"
          label="Recovery code"
          name="recovery-code"
          autoComplete="off"
          autoCapitalize="off"
          spellCheck={false}
          maxLength={32}
          value={code}
          onChange={(event) => setCode(event.target.value)}
          error={fieldErrors.code}
        />
      )}
      <FormError error={formError} />
      <Button type="submit" variant="primary" loading={pending}>
        Verify
      </Button>
      <div className="sw-auth__links">
        <Button variant="ghost" size="sm" onClick={switchMode}>
          {mode === "code" ? "Use a recovery code instead" : "Use an authentication code instead"}
        </Button>
        <Button variant="ghost" size="sm" onClick={useOtherAccount} loading={leaving}>
          Sign in with a different account
        </Button>
      </div>
    </form>
  );
}
