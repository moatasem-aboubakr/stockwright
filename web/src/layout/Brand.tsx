import { Link } from "react-router";

/** The wordmark: three ascending bars (stock levels) and the product name. */
export function Brand({ to = "/" }: { to?: string }) {
  return (
    <Link to={to} className="sw-brand">
      <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
        <rect className="sw-brand__bar" x="2" y="11" width="4" height="7" rx="1" />
        <rect className="sw-brand__bar" x="8" y="7" width="4" height="11" rx="1" />
        <rect
          className="sw-brand__bar sw-brand__bar--accent"
          x="14"
          y="2"
          width="4"
          height="16"
          rx="1"
        />
      </svg>
      <span className="sw-brand__name">Stockwright</span>
    </Link>
  );
}
