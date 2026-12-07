import { userMessage } from "../api/errors";
import { Alert } from "./Alert";

/** The form-level error under a form's fields; focusable so useFormErrors can move focus to it. */
export function FormError({ error, title }: { error: unknown; title?: string }) {
  if (error === null || error === undefined) return null;
  return (
    <div data-form-error="" tabIndex={-1} className="sw-form-error">
      <Alert tone="danger" title={title} live>
        {userMessage(error)}
      </Alert>
    </div>
  );
}
