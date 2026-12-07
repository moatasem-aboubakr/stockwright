import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, Navigate, useNavigate } from "react-router";

import { api, unwrap } from "../../api/client";
import { isApiError } from "../../api/errors";
import { queryKeys } from "../../api/queryKeys";
import { useAuth } from "../../auth/AuthContext";
import { Alert } from "../../components/Alert";
import { Button, ButtonLink } from "../../components/Button";
import { FormError } from "../../components/FormError";
import { usePageTitle } from "../../components/Page";
import { LoadingState } from "../../components/Status";
import { useToast } from "../../components/ToastContext";
import { AuthLayout } from "../../layout/AuthLayout";
import { clearFragmentToken, readFragmentToken } from "../../lib/navigation";

const INVITE_KEY = "sw.invitation";
const HERE = "/invitations/accept";

/**
 * The invitation token arrives in the fragment; it is kept in sessionStorage (this tab only) so it
 * survives a detour through sign-in, and removed once used.
 */
function initialToken(): string | null {
  const fromLink = readFragmentToken();
  try {
    if (fromLink) window.sessionStorage.setItem(INVITE_KEY, fromLink);
    return fromLink ?? window.sessionStorage.getItem(INVITE_KEY);
  } catch {
    return fromLink;
  }
}

function forgetToken(): void {
  try {
    window.sessionStorage.removeItem(INVITE_KEY);
  } catch {
    // Storage may be unavailable; nothing to forget then.
  }
}

/** /invitations/accept#token=…: join the organisation that invited you. */
export function AcceptInvitationPage() {
  usePageTitle("Join an organisation");
  const auth = useAuth();
  const [token] = useState(initialToken);

  useEffect(() => {
    clearFragmentToken();
  }, []);

  let content;
  if (!token) {
    content = (
      <Alert tone="warning">
        This invitation link is incomplete or was already used. Open the link from the invitation
        e-mail again, or ask the person who invited you to send a new one.
      </Alert>
    );
  } else if (auth.status === "loading") {
    content = <LoadingState lines={2} />;
  } else if (auth.status === "mfa_pending") {
    return <Navigate to={`/mfa?next=${encodeURIComponent(HERE)}`} replace />;
  } else if (auth.status === "authenticated" && auth.me) {
    content = <AcceptForm token={token} email={auth.me.user.email} />;
  } else {
    content = (
      <>
        <p>
          You've been invited to join an organisation on Stockwright. Sign in with the e-mail
          address the invitation was sent to, or create an account with it.
        </p>
        <div className="sw-inline">
          <ButtonLink to={`/sign-in?next=${encodeURIComponent(HERE)}`} variant="primary">
            Sign in
          </ButtonLink>
          <ButtonLink to={`/sign-up?next=${encodeURIComponent(HERE)}`}>
            Create an account
          </ButtonLink>
        </div>
        <p className="sw-muted">
          New accounts confirm their e-mail address first; open the invitation link again
          afterwards.
        </p>
      </>
    );
  }

  return (
    <AuthLayout footer={<Link to="/">Go to Stockwright</Link>}>
      <h1 className="sw-auth__title">Join an organisation</h1>
      {content}
    </AuthLayout>
  );
}

function AcceptForm({ token, email }: { token: string; email: string }) {
  const auth = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function accept() {
    setPending(true);
    setError(null);
    try {
      const org = await unwrap(api.POST("/api/v1/invitations/accept", { body: { token } }));
      forgetToken();
      await auth.refresh();
      await queryClient.invalidateQueries({ queryKey: queryKeys.orgs });
      toast.show({ tone: "success", title: `You joined ${org.name}` });
      await navigate(`/orgs/${org.id}`, { replace: true });
    } catch (caught) {
      setPending(false);
      setError(caught);
      if (isApiError(caught, "invalid_token")) forgetToken();
    }
  }

  async function switchAccount() {
    await auth.signOut();
    await navigate(`/sign-in?next=${encodeURIComponent(HERE)}`, { replace: true });
  }

  return (
    <div className="sw-stack">
      <p>
        You're signed in as <strong>{email}</strong>. Accept the invitation to join the organisation
        with the role it was sent with.
      </p>
      <FormError error={error} />
      {isApiError(error, "invitation_email_mismatch") ? (
        <Button variant="primary" onClick={switchAccount}>
          Sign in with a different account
        </Button>
      ) : (
        !isApiError(error, "invalid_token") && (
          <Button variant="primary" onClick={accept} loading={pending}>
            Accept invitation
          </Button>
        )
      )}
    </div>
  );
}
