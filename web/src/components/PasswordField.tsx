import { useState, type ComponentPropsWithRef } from "react";

import { Field } from "./Field";

/** A password input with a Show/Hide toggle (helps people with motor or cognitive impairments). */
export function PasswordField({
  label,
  description,
  error,
  autoComplete,
  ...input
}: Omit<ComponentPropsWithRef<"input">, "type" | "id"> & {
  label: string;
  description?: string;
  error?: string | null | undefined;
  autoComplete: "current-password" | "new-password";
}) {
  const [visible, setVisible] = useState(false);
  return (
    <Field label={label} description={description} error={error}>
      {(control) => (
        <div className="sw-password">
          <input
            className="sw-input"
            type={visible ? "text" : "password"}
            autoComplete={autoComplete}
            spellCheck={false}
            autoCapitalize="off"
            {...input}
            {...control}
          />
          <button
            type="button"
            className="sw-password__toggle"
            aria-controls={control.id}
            onClick={() => setVisible((v) => !v)}
          >
            {visible ? "Hide" : "Show"} <span className="sw-visually-hidden">password</span>
          </button>
        </div>
      )}
    </Field>
  );
}
