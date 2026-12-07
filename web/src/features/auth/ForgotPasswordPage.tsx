import { Link } from "react-router";

import { usePageTitle } from "../../components/Page";
import { AuthLayout } from "../../layout/AuthLayout";
import { EmailRequestForm } from "./EmailRequestForm";

export function ForgotPasswordPage() {
  usePageTitle("Reset your password");
  return (
    <AuthLayout footer={<Link to="/sign-in">Back to sign in</Link>}>
      <h1 className="sw-auth__title">Reset your password</h1>
      <p className="sw-muted">
        Enter the address you sign in with. We'll e-mail you a link to choose a new password; it
        works for 60 minutes.
      </p>
      <EmailRequestForm endpoint="/api/v1/auth/password/forgot" submitLabel="Send reset link" />
    </AuthLayout>
  );
}
