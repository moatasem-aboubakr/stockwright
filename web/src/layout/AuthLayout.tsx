import type { ReactNode } from "react";

import { Brand } from "./Brand";
import { SkipLink } from "./AppShell";

/** The layout for signed-out flows: brand, one narrow card, and secondary links under it. */
export function AuthLayout({ children, footer }: { children: ReactNode; footer?: ReactNode }) {
  return (
    <div className="sw-auth">
      <SkipLink />
      <header className="sw-auth__header">
        <Brand />
      </header>
      <main id="main" className="sw-auth__main" tabIndex={-1}>
        <div className="sw-auth__card">{children}</div>
        {footer && <div className="sw-auth__footer">{footer}</div>}
      </main>
    </div>
  );
}
