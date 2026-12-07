# Stockwright web app

React 19 + TypeScript (strict) single-page app, built with Vite and served as static files from the API
origin (ARCHITECTURE §9, ADR-0011). No UI kit: a design-token file plus component CSS.

## Commands

| Command             | What it does                                                                                                                         |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `npm ci`            | install exact dependencies                                                                                                           |
| `npm run dev`       | dev server on http://localhost:5173, proxying `/api` to `http://127.0.0.1:8000` (`STOCKWRIGHT_API_URL` overrides)                    |
| `npm run typecheck` | `tsc -b` for the app and the tooling configs                                                                                         |
| `npm run lint`      | ESLint (typescript-eslint strict, react-hooks, jsx-a11y strict) and Prettier                                                         |
| `npm run test`      | Vitest + Testing Library (jsdom)                                                                                                     |
| `npm run build`     | type-check, then emit `dist/` (static files, no inline scripts or styles)                                                            |
| `npm run e2e`       | Playwright (see "End-to-end tests" below); by default against `vite preview`, which serves the build with the production CSP         |
| `npm run gen:api`   | regenerate `src/api/schema.d.ts` from the API (`../scripts/export_openapi.py`; `STOCKWRIGHT_PYTHON` overrides `../.venv/bin/python`) |
| `npm run check:api` | fail if `src/api/schema.d.ts` is out of date (for CI)                                                                                |

## Layout

```
src/
  api/          typed client (openapi-fetch), CSRF, error envelope -> ApiError, query client, query keys
  auth/         session context (/auth/me), organisation context, roles and capabilities
  app/          router, route registry (routes.tsx), guards, org layout, error pages
  layout/       app shell (top bar, org switcher, user menu, navigation), signed-out layout
  components/   design system: Button, fields, Dialog, ConfirmDialog, toasts, DataTable, Tabs, Badge,
                Stat, Meter, Pagination, CopyField, Skeleton, QrCode, ...
  charts/       chart primitives on d3-scale/d3-shape: ChartFrame, axes, tooltip, legend, data table,
                focusable points with a roving tabindex (roving.ts)
  features/     screens: auth, orgs, settings (organisation), account (personal), and the product areas
                (onboarding, data, evidence, forecasts, orders, models; shared code in features/product)
  styles/       tokens.css (the only place colours and sizes are defined), base.css
e2e/            Playwright config and specs (mocked API); e2e/fullstack/ for specs against a real stack
```

## End-to-end tests

- `npm run e2e` with no base URL builds the app and serves it with `vite preview` on
  `STOCKWRIGHT_E2E_PORT` (default 4173), then runs the `mocked` project: every API call is answered per
  test with `page.route`, and axe checks run in both themes and at 360px.
- With `PLAYWRIGHT_BASE_URL` (or `STOCKWRIGHT_E2E_BASE_URL`) set, for example `http://localhost:8080` for
  the compose stack, no server is started. The `mocked` project runs against that server, and the
  `fullstack` project runs `e2e/fullstack/**/*.spec.ts` against the real API and worker (CI's compose job
  does this). Pick one with `--project=mocked` or `--project=fullstack`.

## Adding product screens

`src/app/routes.tsx` is the single registry. Each product area (onboarding, data, evidence, forecasts,
orders, models) is already listed there; it appears in the router and the navigation as soon as
`src/features/<area>/index.tsx` exists. That module default-exports the area's root component, mounted at
`/orgs/:orgId/<path>/*`; it can render nested `<Routes>` for sub-pages. Inside it:

- `useOrg()` gives the organisation, the member's role and `can(capability)` (UI only; the API decides).
- Call the API with `api.GET/POST/...` from `src/api/client.ts` and wrap the result in `unwrap()`; errors
  arrive as `ApiError` with a `kind`. Use `userMessage(error)` to show them. A 401 anywhere sends the user
  to sign-in automatically.
- Key queries under `["org", orgId, ...]` (see `src/api/queryKeys.ts`).
- Use the components and chart primitives; colours come from `--sw-*` tokens only. Interval bands use
  `sw-mark-fill--band-outer` / `--band-inner`, the median `sw-mark-stroke--median`, actuals
  `sw-mark-stroke--actual`. Give every chart a `description` and a `ChartDataTable`.
- Set the page title with `usePageTitle()` and render exactly one `PageHeader` (the `<h1>`).
- Forms use `useFormErrors()`: render `<ErrorSummary items={summary} />` first inside the form and
  `<FormError>` above the submit button. One invalid field gets focus; several, or any the form doesn't
  show, are listed in the summary, which gets focus and links to each field.
- Links to a SKU go through `productPath()` (each segment encoded once with `encodeURIComponent`); read it
  back with `useSkuParam()`, never with `useParams().sku` (react-router leaves `%2F` encoded, so "A/B" and
  a SKU literally containing "A%2FB" would be indistinguishable).
- Paginated tables: give each `Pagination` a unique `label` ("Uploads pagination").
- Interactive charts: `ChartPoint` with `useRovingPoints()` (one tab stop per chart; arrow keys, Home and
  End move between points; `series` groups points for Up/Down).

## Accessibility and security notes

- Target: WCAG 2.2 AA. `src/styles/tokens.test.ts` checks every colour pairing in both themes; the e2e
  specs run axe (WCAG 2.0–2.2 A/AA) in light and dark themes and at 360px.
- The CSP has no `unsafe-inline`: never inject HTML; React `style` props are applied through the CSSOM,
  which the policy permits, but prefer classes. Assets are never inlined as `data:` URIs.
- One-time tokens from e-mail links are read from the URL fragment and removed from the address bar.
