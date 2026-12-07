import { useEffect, useId, useRef, useState } from "react";

import { cx } from "../lib/cx";
import { Button } from "./Button";
import { Icon } from "./Icon";

/**
 * A read-only value with a Copy button (API keys, secrets). The result of copying is announced. If the
 * clipboard is unavailable the value is selected so the person can copy it with the keyboard.
 */
export function CopyField({
  label,
  value,
  description,
  monospace = true,
  className,
}: {
  label: string;
  value: string;
  description?: string;
  monospace?: boolean;
  className?: string;
}) {
  const id = `copy${useId()}`;
  const inputRef = useRef<HTMLInputElement>(null);
  const [message, setMessage] = useState("");

  useEffect(() => {
    if (!message) return undefined;
    const timer = window.setTimeout(() => setMessage(""), 4000);
    return () => window.clearTimeout(timer);
  }, [message]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setMessage("Copied to the clipboard.");
    } catch {
      inputRef.current?.select();
      setMessage("Copying isn't available here. The value is selected; press Ctrl+C or ⌘C.");
    }
  }

  return (
    <div className={cx("sw-field sw-copy", className)}>
      <label className="sw-field__label" htmlFor={id}>
        {label}
      </label>
      {description && (
        <p className="sw-field__description" id={`${id}-description`}>
          {description}
        </p>
      )}
      <div className="sw-copy__row">
        <input
          ref={inputRef}
          id={id}
          className={cx("sw-input", monospace && "sw-mono")}
          value={value}
          readOnly
          aria-describedby={description ? `${id}-description` : undefined}
          onFocus={(event) => event.currentTarget.select()}
          spellCheck={false}
        />
        <Button onClick={copy} icon={<Icon name="copy" />}>
          Copy <span className="sw-visually-hidden">{label}</span>
        </Button>
      </div>
      <p className="sw-copy__status" role="status">
        {message}
      </p>
    </div>
  );
}
