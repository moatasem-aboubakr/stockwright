import { useId, useRef, useState, type SubmitEvent, type ReactNode } from "react";

import { reportAuthError } from "../api/authEvents";
import { userMessage } from "../api/errors";
import { Alert } from "./Alert";
import { Button } from "./Button";
import { Dialog } from "./Dialog";

export interface ConfirmDialogProps {
  open: boolean;
  onClose: () => void;
  /**
   * Runs the action; the dialog closes when it resolves and shows the error when it rejects. A 401
   * (session expired, or MFA pending) is routed to the auth handler, which sends the user to sign-in.
   */
  onConfirm: () => Promise<unknown>;
  title: ReactNode;
  children?: ReactNode;
  confirmLabel: string;
  tone?: "danger" | "primary";
  /**
   * For irreversible actions: the exact text the person must type to enable the confirm button
   * (for example the organisation's slug).
   */
  confirmText?: string;
  confirmTextLabel?: ReactNode;
}

/**
 * Confirmation for consequential actions. Focus starts on Cancel for destructive actions, so pressing
 * Enter by habit never destroys anything.
 */
export function ConfirmDialog(props: ConfirmDialogProps) {
  if (!props.open) return null;
  return <OpenConfirmDialog {...props} />;
}

function OpenConfirmDialog({
  onClose,
  onConfirm,
  title,
  children,
  confirmLabel,
  tone = "danger",
  confirmText,
  confirmTextLabel,
}: ConfirmDialogProps) {
  const id = useId();
  const cancelRef = useRef<HTMLButtonElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [typed, setTyped] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const matches = confirmText === undefined || typed.trim() === confirmText;

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!matches || pending) return;
    setPending(true);
    setError(null);
    try {
      await onConfirm();
      onClose();
    } catch (caught) {
      // An expired session goes to sign-in (and back here afterwards), like any failed query would;
      // the action may call the API directly rather than through React Query.
      reportAuthError(caught);
      setError(caught);
      setPending(false);
    }
  }

  const formId = `confirm${id}`;
  return (
    <Dialog
      open
      onClose={onClose}
      title={title}
      size="sm"
      role="alertdialog"
      dismissible={!pending}
      initialFocusRef={
        confirmText !== undefined ? inputRef : tone === "danger" ? cancelRef : undefined
      }
      footer={
        <>
          <Button ref={cancelRef} onClick={onClose} disabled={pending}>
            Cancel
          </Button>
          <Button
            type="submit"
            form={formId}
            variant={tone === "danger" ? "danger" : "primary"}
            loading={pending}
            disabled={!matches}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={submit} noValidate className="sw-stack">
        {children}
        {confirmText !== undefined && (
          <div className="sw-field">
            <label className="sw-field__label" htmlFor={`${formId}-text`}>
              {confirmTextLabel ?? (
                <>
                  Type <strong className="sw-mono">{confirmText}</strong> to confirm
                </>
              )}
            </label>
            <input
              ref={inputRef}
              id={`${formId}-text`}
              className="sw-input"
              value={typed}
              onChange={(event) => setTyped(event.target.value)}
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
            />
          </div>
        )}
        {error !== null && (
          <Alert tone="danger" live>
            {userMessage(error)}
          </Alert>
        )}
      </form>
    </Dialog>
  );
}
