import { useEffect, useState, type SubmitEvent } from "react";
import { Link } from "react-router";

import { api, unwrap } from "../../api/client";
import { isApiError } from "../../api/errors";
import { useAuth } from "../../auth/AuthContext";
import { Alert } from "../../components/Alert";
import { Button, ButtonLink } from "../../components/Button";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { usePageTitle } from "../../components/Page";
import { PasswordField } from "../../components/PasswordField";
import { AuthLayout } from "../../layout/AuthLayout";
import { passwordProblem, useFormErrors } from "../../lib/forms";
import { clearFragmentToken, readFragmentToken } from "../../lib/navigation";
import { PASSWORD_HINT } from "./SignUpPage";

type Field = "new_password" | "confirm";

/** /reset-password#token=…: choose a new password. Every session of the account is ended. */
export function ResetPasswordPage() {
  usePageTitle("Choose a new password");
  const { forget } = useAuth();
  const [token] = useState(() => readFragmentToken());
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } =
    useFormErrors<Field>();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [pending, setPending] = useState(false);
  const [done, setDone] = useState(false);

  useEffect(() => {
    clearFragmentToken();
  }, []);

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!token) return;
    const problems: Partial<Record<Field, string>> = {};
    const weak = passwordProblem(password);
    if (weak) problems.new_password = weak;
    if (!weak && password !== confirm) problems.confirm = "The passwords don't match.";
    if (Object.keys(problems).length > 0) {
      showErrors(problems);
      return;
    }
    setPending(true);
    try {
      await unwrap(
        api.POST("/api/v1/auth/password/reset", { body: { token, new_password: password } }),
      );
      // The API ended every session of this account, including any in this browser.
      await forget(null);
      setDone(true);
    } catch (error) {
      setPending(false);
      if (isApiError(error, "weak_password")) showErrors({ new_password: error.message });
      else showApiError(error);
    }
  }

  let content;
  if (!token) {
    content = (
      <Alert
        tone="warning"
        actions={<ButtonLink to="/forgot-password">Request a new link</ButtonLink>}
      >
        This link is incomplete or was already used.
      </Alert>
    );
  } else if (done) {
    content = (
      <>
        <Alert tone="success" live>
          Your password was changed and you were signed out everywhere.
        </Alert>
        <ButtonLink to="/sign-in" variant="primary">
          Sign in
        </ButtonLink>
      </>
    );
  } else {
    content = (
      <form ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
        <ErrorSummary items={summary} />
        <PasswordField
          label="New password"
          name="new-password"
          autoComplete="new-password"
          description={PASSWORD_HINT}
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={fieldErrors.new_password}
        />
        <PasswordField
          label="Confirm new password"
          name="confirm-password"
          autoComplete="new-password"
          value={confirm}
          onChange={(event) => setConfirm(event.target.value)}
          error={fieldErrors.confirm}
        />
        <FormError error={formError} />
        {isApiError(formError, "invalid_token") && (
          <p>
            <Link to="/forgot-password">Request a new reset link</Link>
          </p>
        )}
        <Button type="submit" variant="primary" loading={pending}>
          Change password
        </Button>
      </form>
    );
  }

  return (
    <AuthLayout footer={<Link to="/sign-in">Back to sign in</Link>}>
      <h1 className="sw-auth__title">Choose a new password</h1>
      {content}
    </AuthLayout>
  );
}
