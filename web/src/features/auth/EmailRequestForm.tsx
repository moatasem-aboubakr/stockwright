import { useState, type SubmitEvent } from "react";

import { api, unwrap } from "../../api/client";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { useFormErrors } from "../../lib/forms";

/**
 * Asks for an e-mail address and requests a message (password reset or a new confirmation link). The API
 * answers the same way whether or not the account exists, and so does this form.
 */
export function EmailRequestForm({
  endpoint,
  submitLabel,
  onSent,
}: {
  endpoint: "/api/v1/auth/password/forgot" | "/api/v1/auth/verify-email/resend";
  submitLabel: string;
  onSent?: () => void;
}) {
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } =
    useFormErrors<"email">();
  const [email, setEmail] = useState("");
  const [pending, setPending] = useState(false);
  const [sent, setSent] = useState<string | null>(null);

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!email.trim()) {
      showErrors({ email: "Enter your e-mail address." });
      return;
    }
    setPending(true);
    try {
      const result = await unwrap(api.POST(endpoint, { body: { email: email.trim() } }));
      setSent(result.message);
      onSent?.();
    } catch (error) {
      showApiError(error);
    } finally {
      setPending(false);
    }
  }

  if (sent !== null) {
    return (
      <Alert tone="success" live>
        {sent}
      </Alert>
    );
  }
  return (
    <form ref={formRef} className="sw-stack" onSubmit={submit} noValidate>
      <ErrorSummary items={summary} />
      <TextField
        label="E-mail address"
        type="email"
        name="email"
        autoComplete="email"
        inputMode="email"
        value={email}
        onChange={(event) => setEmail(event.target.value)}
        error={fieldErrors.email}
      />
      <FormError error={formError} />
      <Button type="submit" variant="primary" loading={pending}>
        {submitLabel}
      </Button>
    </form>
  );
}
