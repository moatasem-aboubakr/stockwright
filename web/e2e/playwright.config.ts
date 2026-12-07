import { defineConfig, devices } from "@playwright/test";

/**
 * Two ways to run:
 *
 * - Default (no base URL): the production build is served by `vite preview`, which sends the production
 *   Content-Security-Policy (see vite.config.ts), on STOCKWRIGHT_E2E_PORT (default 4173). Only the
 *   `mocked` project runs: every API call is answered per test with page.route.
 *
 * - Against a running deployment: set PLAYWRIGHT_BASE_URL (or STOCKWRIGHT_E2E_BASE_URL), for example
 *   http://localhost:8080 for the compose stack's web proxy. No server is started. The `mocked` project
 *   runs against that server (its own SPA build and headers, API still mocked per test), and the
 *   `fullstack` project runs the specs under e2e/fullstack/ against the real API and worker. Select one
 *   with --project=mocked or --project=fullstack.
 */
/** An empty variable counts as unset. */
function envValue(name: string): string | null {
  const value = process.env[name]?.trim();
  return value === undefined || value === "" ? null : value;
}

const externalBaseUrl = envValue("PLAYWRIGHT_BASE_URL") ?? envValue("STOCKWRIGHT_E2E_BASE_URL");
const port = Number(envValue("STOCKWRIGHT_E2E_PORT") ?? 4173);
const baseURL = externalBaseUrl ?? `http://localhost:${port}`;

const FULLSTACK = "fullstack/**/*.spec.ts";

export default defineConfig({
  testDir: ".",
  outputDir: "../test-results",
  fullyParallel: false,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI
    ? [["list"], ["html", { open: "never", outputFolder: "../playwright-report" }]]
    : "list",
  use: {
    baseURL,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "mocked",
      testMatch: "**/*.spec.ts",
      testIgnore: FULLSTACK,
      use: { ...devices["Desktop Chrome"] },
    },
    ...(externalBaseUrl
      ? [
          {
            name: "fullstack",
            testMatch: FULLSTACK,
            use: { ...devices["Desktop Chrome"] },
          },
        ]
      : []),
  ],
  ...(externalBaseUrl
    ? {}
    : {
        webServer: {
          command: `npm run build && npx vite preview --port ${port} --strictPort`,
          cwd: "..",
          url: `http://localhost:${port}/sign-in`,
          reuseExistingServer: false,
          timeout: 120_000,
          stdout: "ignore" as const,
          stderr: "pipe" as const,
        },
      }),
});
