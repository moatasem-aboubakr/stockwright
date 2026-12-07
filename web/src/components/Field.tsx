/**
 * Form fields. Every control has a visible label; descriptions and errors are linked with
 * aria-describedby, and an error sets aria-invalid. Errors are text, never colour alone.
 */
import { useId, type ComponentPropsWithRef, type ReactNode } from "react";

import { cx } from "../lib/cx";
import { Icon } from "./Icon";

export interface ControlProps {
  id: string;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
  required?: boolean;
}

export interface FieldProps {
  label: ReactNode;
  description?: ReactNode;
  error?: string | null | undefined;
  required?: boolean;
  /** Marks the field "Optional" next to its label (prefer this over marking required fields). */
  optional?: boolean;
  id?: string;
  className?: string;
  children: (control: ControlProps) => ReactNode;
}

export function Field({
  label,
  description,
  error,
  required,
  optional,
  id,
  className,
  children,
}: FieldProps) {
  const generated = useId();
  const controlId = id ?? `field${generated}`;
  const descriptionId = description ? `${controlId}-description` : undefined;
  const errorId = error ? `${controlId}-error` : undefined;
  const describedBy = [descriptionId, errorId].filter(Boolean).join(" ") || undefined;
  return (
    <div className={cx("sw-field", error && "sw-field--invalid", className)}>
      <label className="sw-field__label" htmlFor={controlId}>
        {label}
        {optional && <span className="sw-field__optional"> (optional)</span>}
      </label>
      {description && (
        <p className="sw-field__description" id={descriptionId}>
          {description}
        </p>
      )}
      {children({
        id: controlId,
        ...(describedBy ? { "aria-describedby": describedBy } : {}),
        ...(error ? { "aria-invalid": true as const } : {}),
        ...(required ? { required: true } : {}),
      })}
      {error && (
        <p className="sw-field__error" id={errorId}>
          <Icon name="error" size={14} />
          <span>{error}</span>
        </p>
      )}
    </div>
  );
}

type FieldChrome = Omit<FieldProps, "children">;

export type TextFieldProps = FieldChrome & Omit<ComponentPropsWithRef<"input">, "id">;

export function TextField({
  label,
  description,
  error,
  required,
  optional,
  id,
  className,
  ...input
}: TextFieldProps) {
  return (
    <Field
      label={label}
      description={description}
      error={error}
      required={required}
      optional={optional}
      id={id}
      className={className}
    >
      {(control) => <input className="sw-input" type="text" {...input} {...control} />}
    </Field>
  );
}

export type TextareaFieldProps = FieldChrome & Omit<ComponentPropsWithRef<"textarea">, "id">;

export function TextareaField({
  label,
  description,
  error,
  required,
  optional,
  id,
  className,
  ...textarea
}: TextareaFieldProps) {
  return (
    <Field
      label={label}
      description={description}
      error={error}
      required={required}
      optional={optional}
      id={id}
      className={className}
    >
      {(control) => <textarea className="sw-input sw-textarea" {...textarea} {...control} />}
    </Field>
  );
}

export interface SelectOption<V extends string = string> {
  value: V;
  label: string;
  disabled?: boolean;
}

export type SelectFieldProps<V extends string = string> = FieldChrome &
  Omit<ComponentPropsWithRef<"select">, "id" | "children"> & {
    options: readonly SelectOption<V>[];
  };

export function SelectField<V extends string = string>({
  label,
  description,
  error,
  required,
  optional,
  id,
  className,
  options,
  ...select
}: SelectFieldProps<V>) {
  return (
    <Field
      label={label}
      description={description}
      error={error}
      required={required}
      optional={optional}
      id={id}
      className={className}
    >
      {(control) => <Select options={options} {...select} {...control} />}
    </Field>
  );
}

/** A bare select (for table cells and toolbars); give it an accessible name with aria-label. */
export function Select<V extends string = string>({
  options,
  className,
  ...select
}: Omit<ComponentPropsWithRef<"select">, "children"> & { options: readonly SelectOption<V>[] }) {
  return (
    <span className={cx("sw-select", className)}>
      <select className="sw-input sw-select__control" {...select}>
        {options.map((option) => (
          <option key={option.value} value={option.value} disabled={option.disabled}>
            {option.label}
          </option>
        ))}
      </select>
      <Icon name="chevronDown" className="sw-select__chevron" />
    </span>
  );
}

export type CheckboxProps = Omit<ComponentPropsWithRef<"input">, "type" | "id"> & {
  label: ReactNode;
  description?: ReactNode;
  error?: string | null | undefined;
  id?: string;
};

export function Checkbox({ label, description, error, id, className, ...input }: CheckboxProps) {
  const generated = useId();
  const controlId = id ?? `checkbox${generated}`;
  const descriptionId = description ? `${controlId}-description` : undefined;
  const errorId = error ? `${controlId}-error` : undefined;
  const describedBy = [descriptionId, errorId].filter(Boolean).join(" ") || undefined;
  return (
    <div className={cx("sw-checkbox", error && "sw-field--invalid", className)}>
      <input
        className="sw-checkbox__input"
        type="checkbox"
        id={controlId}
        aria-describedby={describedBy}
        aria-invalid={error ? true : undefined}
        {...input}
      />
      <div className="sw-checkbox__text">
        <label className="sw-checkbox__label" htmlFor={controlId}>
          {label}
        </label>
        {description && (
          <p className="sw-field__description" id={descriptionId}>
            {description}
          </p>
        )}
        {error && (
          <p className="sw-field__error" id={errorId}>
            <Icon name="error" size={14} />
            <span>{error}</span>
          </p>
        )}
      </div>
    </div>
  );
}

/** A group of related checkboxes or radios with a legend. */
export function Fieldset({
  legend,
  description,
  error,
  children,
  className,
}: {
  legend: ReactNode;
  description?: ReactNode;
  error?: string | null | undefined;
  children: ReactNode;
  className?: string;
}) {
  const id = useId();
  const descriptionId = description ? `fieldset${id}-description` : undefined;
  const errorId = error ? `fieldset${id}-error` : undefined;
  return (
    <fieldset
      className={cx("sw-fieldset", className)}
      aria-describedby={[descriptionId, errorId].filter(Boolean).join(" ") || undefined}
    >
      <legend className="sw-field__label">{legend}</legend>
      {description && (
        <p className="sw-field__description" id={descriptionId}>
          {description}
        </p>
      )}
      <div className="sw-fieldset__items">{children}</div>
      {error && (
        <p className="sw-field__error" id={errorId}>
          <Icon name="error" size={14} />
          <span>{error}</span>
        </p>
      )}
    </fieldset>
  );
}
