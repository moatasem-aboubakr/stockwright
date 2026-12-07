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

/** One line of a form's error summary. `targetId` is the control to focus, or null when it isn't shown. */
export interface ErrorSummaryItem {
  label: string;
  message: string;
  targetId: string | null;
}

function collapseSpace(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

function visibleText(element: Element): string {
  const copy = element.cloneNode(true) as Element;
  for (const extra of copy.querySelectorAll(".sw-field__optional")) extra.remove();
  return collapseSpace(copy.textContent);
}

const CONTROLS = "input:not([type=hidden]), select, textarea";

/**
 * The summary of a form's errors, read from what is actually rendered: every inline field error (in page
 * order, linked to its control and named by the control's label), then any flagged field the form doesn't
 * render (named after the API's field name, with no link).
 */
export function collectErrorSummary(
  form: HTMLElement,
  flagged: readonly (readonly [field: string, message: string])[],
): ErrorSummaryItem[] {
  const owners = new Map<string, HTMLElement>();
  for (const element of form.querySelectorAll<HTMLElement>("[aria-describedby]")) {
    for (const id of (element.getAttribute("aria-describedby") ?? "").split(/\s+/)) {
      if (id && !owners.has(id)) owners.set(id, element);
    }
  }
  const remaining = [...flagged];
  const items: ErrorSummaryItem[] = [];
  for (const error of form.querySelectorAll<HTMLElement>(".sw-field__error[id]")) {
    const message = visibleText(error);
    const owner = owners.get(error.id);
    let control: HTMLElement | null = null;
    let label = "";
    if (owner instanceof HTMLFieldSetElement) {
      control = owner.querySelector<HTMLElement>(CONTROLS);
      label = visibleText(owner.querySelector("legend") ?? owner);
    } else if (owner) {
      control = owner;
      const labels = (owner as HTMLInputElement).labels;
      label = labels?.[0] ? visibleText(labels[0]) : (owner.getAttribute("aria-label") ?? "");
    }
    // The inline text is read back with whitespace collapsed; compare the API's message the same way.
    const matched = remaining.findIndex(
      ([, flaggedMessage]) => collapseSpace(flaggedMessage) === message,
    );
    const [field] = matched >= 0 ? (remaining.splice(matched, 1)[0] ?? []) : [];
    items.push({
      label: label || (field ? fieldLabel(field) : "This field"),
      message,
      targetId: control && control.id !== "" ? control.id : null,
    });
  }
  for (const [field, message] of remaining) {
    items.push({ label: fieldLabel(field), message, targetId: null });
  }
  return items;
}

/**
 * Error state for a form: per-field messages plus one form-level error, and focus management so the
 * person hears what to fix (WCAG 3.3.1):
 *   - one flagged field that is on screen: its inline error is shown and focus moves to the field;
 *   - several flagged fields, or any flagged field the form doesn't render (for example the token of an
 *     e-mail link, which is not an input): an error summary at the top of the form lists every one,
 *     linking to the fields that are on screen, and receives focus; the inline errors stay;
 *   - an error that isn't about a field: the form-level error (FormError) is shown and focused.
 *
 * Forms render `<ErrorSummary items={summary} />` as the first child of the form and `<FormError>` above
 * the submit button. A form that doesn't render the summary still never fails silently: errors for fields
 * it doesn't show then fall back to the form-level error.
 */
export function useFormErrors<Field extends string>() {
  const formRef = useRef<HTMLFormElement>(null);
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<Field, string>>>({});
  const [formError, setFormError] = useState<unknown>(null);
  const [summary, setSummary] = useState<ErrorSummaryItem[]>([]);
  const [version, setVersion] = useState(0);
  const [summaryVersion, setSummaryVersion] = useState(0);
  /** The flagged fields of the latest showErrors call, until the effect has placed them. */
  const flagged = useRef<[string, string][] | null>(null);
  /** The summary being shown, read by the effect that focuses it. */
  const shown = useRef<ErrorSummaryItem[]>([]);
  /** The API error behind the current field errors, for the form-level fallback. */
  const source = useRef<ApiError | null>(null);
  /** The fallback put errors at form level: focus that message rather than a field. */
  const preferFormError = useRef(false);

  useEffect(() => {
    if (version === 0) return;
    const form = formRef.current;
    const fields = flagged.current;
    flagged.current = null;
    if (form && fields && fields.length > 0) {
      const items = collectErrorSummary(form, fields);
      if (items.length > 1 || items.some((item) => item.targetId === null)) {
        shown.current = items;
        setSummary(items);
        setSummaryVersion((v) => v + 1);
        return;
      }
    }
    setSummary([]);
    const formLevel = preferFormError.current
      ? form?.querySelector<HTMLElement>("[data-form-error]")
      : null;
    preferFormError.current = false;
    const target =
      formLevel ??
      form?.querySelector<HTMLElement>('[aria-invalid="true"]') ??
      form
        ?.querySelector<HTMLElement>(".sw-field__error[id]")
        ?.closest("fieldset")
        ?.querySelector<HTMLElement>(CONTROLS) ??
      form?.querySelector<HTMLElement>("[data-form-error]");
    target?.focus();
  }, [version]);

  useEffect(() => {
    if (summaryVersion === 0) return;
    const form = formRef.current;
    const element = form?.querySelector<HTMLElement>("[data-error-summary]");
    if (element) {
      element.focus();
      return;
    }
    // This form doesn't render an ErrorSummary: restate errors for fields it doesn't show at form level.
    const unplaced = shown.current.filter((item) => item.targetId === null);
    if (unplaced.length > 0) {
      const base = source.current;
      setFormError(
        base
          ? unplacedValidationError(base)
          : new Error(unplaced.map((i) => `${i.label}: ${i.message}`).join(" ")),
      );
      setSummary([]);
      preferFormError.current = true;
      setVersion((v) => v + 1);
      return;
    }
    form?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [summaryVersion]);

  const showErrors = useCallback((fields: Partial<Record<Field, string>>, form: unknown = null) => {
    flagged.current = Object.entries(fields).filter(
      (entry): entry is [string, string] => typeof entry[1] === "string",
    );
    source.current = null;
    preferFormError.current = false;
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
      if (isApiError(error) && Object.keys(fields).length > 0) source.current = error;
    },
    [showErrors],
  );

  const clearErrors = useCallback(() => {
    flagged.current = null;
    source.current = null;
    setFieldErrors({});
    setFormError(null);
    setSummary([]);
  }, []);

  return { formRef, fieldErrors, formError, summary, showErrors, showApiError, clearErrors };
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
