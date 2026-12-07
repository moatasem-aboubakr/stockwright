import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { api, unwrap } from "../../api/client";
import { userMessage } from "../../api/errors";
import { useAuth } from "../../auth/AuthContext";
import { Alert } from "../../components/Alert";
import { ButtonLink } from "../../components/Button";
import { usePageTitle } from "../../components/Page";
import { LoadingState } from "../../components/Status";
import { AuthLayout } from "../../layout/AuthLayout";
import { clearFragmentToken, readFragmentToken } from "../../lib/navigation";
import { EmailRequestForm } from "./EmailRequestForm";

/** /verify-email#token=…: confirms the address as soon as the page opens. */
export function VerifyEmailPage() {
  usePageTitle("Confirm your e-mail address");
  const auth = useAuth();
  const [token] = useState(() => readFragmentToken());
  const started = useRef(false);
  const verify = useMutation({
    mutationFn: (value: string) =>
      unwrap(api.POST("/api/v1/auth/verify-email", { body: { token: value } })),
  });
  const { mutate } = verify;

  useEffect(() => {
    clearFragmentToken();
    // The token is single-use: never submit it twice (React may run effects twice in development).
    if (token && !started.current) {
      started.current = true;
      mutate(token);
    }
  }, [token, mutate]);

  const continueTo = auth.status === "authenticated" ? "/" : "/sign-in";
  const continueLabel = auth.status === "authenticated" ? "Continue to Stockwright" : "Sign in";

  let content;
  if (!token) {
    content = (
      <>
        <Alert tone="warning">
          This link is incomplete. Open the link from the e-mail again, or ask for a new one.
        </Alert>
        <EmailRequestForm
          endpoint="/api/v1/auth/verify-email/resend"
          submitLabel="Send a new link"
        />
      </>
    );
  } else if (verify.isSuccess) {
    content = (
      <>
        <Alert tone="success" live>
          {verify.data.message}
        </Alert>
        <ButtonLink to={continueTo} variant="primary">
          {continueLabel}
        </ButtonLink>
      </>
    );
  } else if (verify.isError) {
    content = (
      <>
        <Alert tone="danger" live title="We couldn't confirm your address">
          {userMessage(verify.error)} You can ask for a new link below.
        </Alert>
        <EmailRequestForm
          endpoint="/api/v1/auth/verify-email/resend"
          submitLabel="Send a new link"
        />
      </>
    );
  } else {
    content = <LoadingState label="Confirming your e-mail address…" lines={2} />;
  }

  return (
    <AuthLayout footer={<Link to="/sign-in">Back to sign in</Link>}>
      <h1 className="sw-auth__title">Confirm your e-mail address</h1>
      {content}
    </AuthLayout>
  );
}
