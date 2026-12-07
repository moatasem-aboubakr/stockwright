import { useEffect, useState } from "react";

import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";

/** Shows single-use recovery codes once, with copy and download (a local text file). */
export function RecoveryCodes({ codes, email }: { codes: readonly string[]; email: string }) {
  const [message, setMessage] = useState("");
  const text = [
    "Stockwright recovery codes",
    `Account: ${email}`,
    "Each code can be used once to sign in without your authenticator app.",
    "",
    ...codes,
    "",
  ].join("\n");

  useEffect(() => {
    if (!message) return undefined;
    const timer = window.setTimeout(() => setMessage(""), 4000);
    return () => window.clearTimeout(timer);
  }, [message]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setMessage("Recovery codes copied to the clipboard.");
    } catch {
      setMessage("Copying isn't available here; download the codes instead.");
    }
  }

  function download() {
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "stockwright-recovery-codes.txt";
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
    setMessage("Recovery codes downloaded.");
  }

  return (
    <div className="sw-stack">
      <Alert tone="warning" title="Save these codes now">
        They are shown only once. If you lose your authenticator, each code lets you sign in one
        time. Generating new codes invalidates these.
      </Alert>
      <ol className="sw-recovery-codes" aria-label="Recovery codes">
        {codes.map((code) => (
          <li key={code} className="sw-mono">
            {code}
          </li>
        ))}
      </ol>
      <div className="sw-inline">
        <Button onClick={copy} icon={<Icon name="copy" />}>
          Copy codes
        </Button>
        <Button onClick={download} icon={<Icon name="download" />}>
          Download as text
        </Button>
      </div>
      <p className="sw-copy__status" role="status">
        {message}
      </p>
    </div>
  );
}
