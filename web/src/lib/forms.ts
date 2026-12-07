import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, isApiError } from "../api/errors";

function fieldLabel(name: string): string {
  const words = name.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/**
 * A 422 whose field messages could not be shown next to a field, restated as one form-level error that
 * names the fields (`userMessage` of the original would only say "Some fields need attention").
 */
export function unplacedValidationError(error: ApiError): ApiError {
  const messages = Object.entries(error.fieldErrors()).map(
    ([field, message]) => `${fieldLabel(field)}: ${message}`,
  );
  return new ApiError({
    status: error.status,
    code: error.code,
    message: [error.message, ...messages].join(" "),
    requestId: error.requestId,
    cause: error,
  });
}

/**
 * Error state for a form: per-field messages plus one form-level error. When errors are set, focus moves
 * to the first invalid field (or the form's alert), so the person hears what to fix (WCAG 3.3.1).
 *
 * A server validation error can name a field the form doesn't render (for example the token of an e-mail
 * link, which is not an input). If none of the flagged fields is on screen, the error is shown at form
 * level instead, so a failed submission is never silent.
 */
export function useFormErrors<Field extends string>() {
  const formRef = useRef<HTMLFormElement>(null);
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<Field, string>>>({});
  const [formError, setFormError] = useState<unknown>(null);
  const [version, setVersion] = useState(0);
  /** The API error behind the current field errors, until we know at least one of them is shown. */
  const unplaced = useRef<ApiError | null>(null);

  useEffect(() => {
    if (version === 0) return;
    const form = formRef.current;
    const invalid = form?.querySelector<HTMLElement>('[aria-invalid="true"]');
    const fallback = unplaced.current;
    unplaced.current = null;
    if (!invalid && fallback) {
      // Re-render with the error at form level; the next run of this effect focuses it.
      setFieldErrors({});
      setFormError(unplacedValidationError(fallback));
      setVersion((v) => v + 1);
      return;
    }
    const target = invalid ?? form?.querySelector<HTMLElement>("[data-form-error]");
    target?.focus();
  }, [version]);

  const showErrors = useCallback((fields: Partial<Record<Field, string>>, form: unknown = null) => {
    unplaced.current = null;
    setFieldErrors(fields);
    setFormError(form);
    setVersion((v) => v + 1);
  }, []);

  /** Map a thrown API error: 422 field messages go to their fields, everything else to the form. */
  const showApiError = useCallback(
    (error: unknown, fieldMap: Partial<Record<string, Field>> = {}) => {
      const fields: Partial<Record<Field, string>> = {};
      if (isApiError(error)) {
        for (const [name, message] of Object.entries(error.fieldErrors())) {
          const field = fieldMap[name] ?? (name as Field);
          fields[field] = message;
        }
      }
      showErrors(fields, Object.keys(fields).length > 0 ? null : error);
      if (isApiError(error) && Object.keys(fields).length > 0) unplaced.current = error;
    },
    [showErrors],
  );

  const clearErrors = useCallback(() => {
    unplaced.current = null;
    setFieldErrors({});
    setFormError(null);
  }, []);

  return { formRef, fieldErrors, formError, showErrors, showApiError, clearErrors };
}

export const PASSWORD_MIN_LENGTH = 12;
export const PASSWORD_MAX_LENGTH = 128;

/** The client-side part of the password policy (the API also checks common passwords). */
export function passwordProblem(password: string): string | null {
  // Count code points, as the API does (Python len after NFKC normalisation).
  const length = Array.from(password.normalize("NFKC")).length;
  if (length < PASSWORD_MIN_LENGTH) return `Use at least ${PASSWORD_MIN_LENGTH} characters.`;
  if (length > PASSWORD_MAX_LENGTH) return `Use at most ${PASSWORD_MAX_LENGTH} characters.`;
  return null;
}
