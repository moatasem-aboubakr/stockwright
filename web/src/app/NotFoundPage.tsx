import { ButtonLink } from "../components/Button";
import { PageHeader, usePageTitle } from "../components/Page";

export function NotFoundPage() {
  usePageTitle("Page not found");
  return (
    <div className="sw-stack">
      <PageHeader
        title="Page not found"
        description="The address may be mistyped, or the page may have moved."
      />
      <div>
        <ButtonLink to="/" variant="primary">
          Go to Stockwright
        </ButtonLink>
      </div>
    </div>
  );
}
