import { useEffect, type ReactNode } from "react";

import { cx } from "../lib/cx";

const APP_NAME = "Stockwright";

/** Sets the document title ("Members · Acme · Stockwright"); WCAG 2.4.2. */
export function usePageTitle(...parts: (string | null | undefined)[]): void {
  const title = [...parts.filter(Boolean), APP_NAME].join(" · ");
  useEffect(() => {
    document.title = title;
  }, [title]);
}

/** The page's single <h1>, with an optional description and actions. */
export function PageHeader({
  title,
  description,
  actions,
  eyebrow,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  eyebrow?: ReactNode;
}) {
  return (
    <div className="sw-page-header">
      <div className="sw-page-header__text">
        {eyebrow && <p className="sw-page-header__eyebrow">{eyebrow}</p>}
        <h1 className="sw-page-header__title" tabIndex={-1} data-page-heading="">
          {title}
        </h1>
        {description && <p className="sw-page-header__description">{description}</p>}
      </div>
      {actions && <div className="sw-page-header__actions">{actions}</div>}
    </div>
  );
}

/** A titled section of a page (an <section> labelled by its <h2>). */
export function Panel({
  title,
  description,
  actions,
  children,
  className,
  headingLevel = 2,
  tone,
}: {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  headingLevel?: 2 | 3;
  tone?: "danger";
}) {
  const Heading = headingLevel === 2 ? "h2" : "h3";
  return (
    <section className={cx("sw-panel", tone && `sw-panel--${tone}`, className)}>
      {(title ?? actions) && (
        <div className="sw-panel__header">
          <div>
            {title && <Heading className="sw-panel__title">{title}</Heading>}
            {description && <p className="sw-panel__description">{description}</p>}
          </div>
          {actions && <div className="sw-panel__actions">{actions}</div>}
        </div>
      )}
      <div className="sw-panel__body">{children}</div>
    </section>
  );
}

/** Key/value pairs (organisation details, job status). */
export function DescriptionList({
  items,
}: {
  items: readonly { term: ReactNode; detail: ReactNode }[];
}) {
  return (
    <dl className="sw-dl">
      {items.map((item, index) => (
        <div className="sw-dl__row" key={index}>
          <dt>{item.term}</dt>
          <dd>{item.detail}</dd>
        </div>
      ))}
    </dl>
  );
}
