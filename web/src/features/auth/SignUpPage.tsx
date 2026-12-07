import { useState, type SubmitEvent } from "react";
import { Link, useSearchParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { isApiError } from "../../api/errors";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { usePageTitle } from "../../components/Page";
import { PasswordField } from "../../components/PasswordField";
import { AuthLayout } from "../../layout/AuthLayout";
import {
  PASSWORD_MAX_LENGTH,
  PASSWORD_MIN_LENGTH,
  passwordProblem,
  useFormErrors,
} from "../../lib/forms";
import { safeNextPath } from "../../lib/navigation";

type Field = "display_name" | "email" | "password";

export const PASSWORD_HINT = `${PASSWORD_MIN_LENGTH} to ${PASSWORD_MAX_LENGTH} characters. A few unrelated words make a strong, memorable password.`;

export function SignUpPage() {
  usePageTitle("Create an account");
  const [params] = useSearchParams();
  const next = params.get("next");
  const signInLink = `/sign-in${next ? `?next=${encodeURIComponent(safeNextPath(next))}` : ""}`;
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } =
    useFormErrors<Field>();
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);
  const [sentMessage, setSentMessage] = useState<string | null>(null);

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const problems: Partial<Record<Field, string>> = {};
    if (!displayName.trim()) problems.display_name = "Enter your name.";
    if (!email.trim()) problems.email = "Enter your e-mail address.";
    const weak = passwordProblem(password);
    if (weak) problems.password = weak;
    if (Object.keys(problems).length > 0) {
      showErrors(problems);
      return;
    }
    setPending(true);
    try {
      const result = await unwrap(
        api.POST("/api/v1/auth/register", {
          body: { display_name: displayName.trim(), email: email.trim(), password },
        }),
      );
      setSentMessage(result.message);
    } catch (error) {
      setPending(false);
      if (isApiError(error, "weak_password")) showErrors({ password: error.message });
      else showApiError(error);
    }
  }

  if (sentMessage !== null) {
    return (
      <AuthLayout footer={<Link to={signInLink}>Back to sign in</Link>}>
        <h1 className="sw-auth__title">Check your inbox</h1>
        <Alert tone="success" live>
          {sentMessage}
        </Alert>
        <p className="sw-muted">
          The link expires in 24 hours. Once your address is confirmed, sign in to set up your
          organisation. If you were invited to one, open the invitation link again after signing in.
        </p>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      footer={
        <p>
          Already have an account? <Link to={signInLink}>Sign in</Link>
        </p>
      }
    >
      <h1 className="sw-auth__title">Create an account</h1>
      <form ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
        <ErrorSummary items={summary} />
        <TextField
          label="Your name"
          name="name"
          autoComplete="name"
          value={displayName}
          maxLength={100}
          onChange={(event) => setDisplayName(event.target.value)}
          error={fieldErrors.display_name}
        />
        <TextField
          label="Work e-mail address"
          type="email"
          name="email"
          autoComplete="email"
          inputMode="email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          error={fieldErrors.email}
        />
        <PasswordField
          label="Password"
          name="new-password"
          autoComplete="new-password"
          description={PASSWORD_HINT}
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={fieldErrors.password}
        />
        <FormError error={formError} />
        <Button type="submit" variant="primary" loading={pending}>
          Create account
        </Button>
      </form>
    </AuthLayout>
  );
}
