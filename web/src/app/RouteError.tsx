import { isRouteErrorResponse, useRouteError } from "react-router";

import { Alert } from "../components/Alert";
import { Button } from "../components/Button";
import { usePageTitle } from "../components/Page";
import { AuthLayout } from "../layout/AuthLayout";
import { NotFoundPage } from "./NotFoundPage";

function isChunkLoadError(error: unknown): boolean {
  return (
    error instanceof Error &&
    /dynamically imported module|Importing a module script failed|Failed to fetch/i.test(
      error.message,
    )
  );
}

/** Last-resort boundary for errors thrown while rendering or loading a route. */
export function RouteError() {
  const error = useRouteError();
  usePageTitle("Something went wrong");
  if (isRouteErrorResponse(error) && error.status === 404) {
    return (
      <AuthLayout>
        <NotFoundPage />
      </AuthLayout>
    );
  }
  const stale = isChunkLoadError(error);
  return (
    <AuthLayout>
      <h1 className="sw-auth__title" tabIndex={-1} data-page-heading="">
        {stale ? "Stockwright was updated" : "Something went wrong"}
      </h1>
      <Alert tone={stale ? "info" : "danger"} live>
        {stale
          ? "A newer version is available. Reload the page to continue."
          : "This page hit an unexpected error. Reloading usually fixes it; your data is safe."}
      </Alert>
      <Button variant="primary" onClick={() => window.location.reload()}>
        Reload
      </Button>
    </AuthLayout>
  );
}
