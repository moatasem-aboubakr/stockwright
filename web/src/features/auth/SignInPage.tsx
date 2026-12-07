import { useState, type SubmitEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { setCsrfToken, setPendingMfaCsrfToken } from "../../api/csrf";
import { isApiError, userMessage } from "../../api/errors";
import { useAuth } from "../../auth/AuthContext";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { usePageTitle } from "../../components/Page";
import { PasswordField } from "../../components/PasswordField";
import { AuthLayout } from "../../layout/AuthLayout";
import { useFormErrors } from "../../lib/forms";
import { safeNextPath } from "../../lib/navigation";

export interface AuthNotice {
  notice?: string;
}

export function SignInPage() {
  usePageTitle("Sign in");
  const auth = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [params] = useSearchParams();
  const next = safeNextPath(params.get("next"));
  const notice = (location.state as AuthNotice | null)?.notice;
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } = useFormErrors<
    "email" | "password"
  >();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);
  const [unverified, setUnverified] = useState(false);

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const missing: Partial<Record<"email" | "password", string>> = {};
    if (!email.trim()) missing.email = "Enter your e-mail address.";
    if (!password) missing.password = "Enter your password.";
    if (Object.keys(missing).length > 0) {
      showErrors(missing);
      return;
    }
    setPending(true);
    setUnverified(false);
    try {
      const result = await unwrap(
        api.POST("/api/v1/auth/login", { body: { email: email.trim(), password } }),
      );
      if (result.mfa_required) {
        setPendingMfaCsrfToken(result.csrf_token);
        await auth.refresh();
        await navigate(`/mfa${next !== "/" ? `?next=${encodeURIComponent(next)}` : ""}`, {
          replace: true,
        });
        return;
      }
      setCsrfToken(result.csrf_token);
      await auth.refresh();
      await navigate(next, { replace: true });
    } catch (error) {
      setPending(false);
      setPassword("");
      if (isApiError(error, "email_not_verified")) setUnverified(true);
      showApiError(error);
    }
  }

  return (
    <AuthLayout
      footer={
        <p>
          New to Stockwright?{" "}
          <Link to={`/sign-up${params.get("next") ? `?next=${encodeURIComponent(next)}` : ""}`}>
            Create an account
          </Link>
        </p>
      }
    >
      <h1 className="sw-auth__title">Sign in</h1>
      {notice && (
        <Alert tone="success" live>
          {notice}
        </Alert>
      )}
      {!notice && auth.signedOutReason === "expired" && (
        <Alert tone="info" live>
          Your session ended. Sign in again to continue.
        </Alert>
      )}
      {!notice && auth.signedOutReason === "signed_out" && (
        <Alert tone="success" live>
          You've signed out.
        </Alert>
      )}
      <form ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
        <ErrorSummary items={summary} />
        <TextField
          label="E-mail address"
          type="email"
          name="email"
          autoComplete="username"
          inputMode="email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          error={fieldErrors.email}
        />
        <PasswordField
          label="Password"
          name="password"
          autoComplete="current-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={fieldErrors.password}
        />
        {unverified ? <UnverifiedNotice email={email.trim()} /> : <FormError error={formError} />}
        <Button type="submit" variant="primary" loading={pending}>
          Sign in
        </Button>
        <p className="sw-auth__aside">
          <Link to="/forgot-password">Forgot your password?</Link>
        </p>
      </form>
    </AuthLayout>
  );
}

function UnverifiedNotice({ email }: { email: string }) {
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  const [error, setError] = useState<unknown>(null);

  async function resend() {
    setState("sending");
    setError(null);
    try {
      await unwrap(api.POST("/api/v1/auth/verify-email/resend", { body: { email } }));
      setState("sent");
    } catch (caught) {
      setError(caught);
      setState("idle");
    }
  }

  return (
    <div data-form-error="" tabIndex={-1} className="sw-form-error">
      <Alert
        tone="warning"
        title="Confirm your e-mail address first"
        live
        actions={
          state !== "sent" && (
            <Button size="sm" onClick={resend} loading={state === "sending"}>
              Send a new confirmation e-mail
            </Button>
          )
        }
      >
        <p>
          {state === "sent"
            ? "If the address can receive mail from us, a new confirmation link is on its way."
            : "We sent a confirmation link when you signed up. Open it, then sign in."}
        </p>
        {error !== null && <p>{userMessage(error)}</p>}
      </Alert>
    </div>
  );
}
