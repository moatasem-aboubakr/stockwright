import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { Spinner } from "../components/Status";
import { userMessage } from "../api/errors";
import { Brand } from "./Brand";

/** Whole-page loading state (while the session is checked). */
export function FullPageLoading({ label = "Loading Stockwright…" }: { label?: string }) {
  return (
    <div className="sw-fullpage" role="status">
      <Spinner />
      <span>{label}</span>
    </div>
  );
}

/** Whole-page failure (the API is unreachable while checking the session). */
export function FullPageError({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return (
    <div className="sw-auth">
      <header className="sw-auth__header">
        <Brand />
      </header>
      <main id="main" className="sw-auth__main" tabIndex={-1}>
        <div className="sw-auth__card">
          <h1 className="sw-auth__title">Stockwright can't be reached</h1>
          <Alert tone="danger" live>
            {userMessage(error)}
          </Alert>
          <Button variant="primary" onClick={onRetry}>
            Try again
          </Button>
        </div>
      </main>
    </div>
  );
}
