import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests run against the production build served by `vite preview`, which sends the
 * production Content-Security-Policy (see vite.config.ts). API calls are mocked per test with
 * page.route unless STOCKWRIGHT_E2E_API is set (stage 3 adds full-stack journeys).
 */
const PORT = 4173;

export default defineConfig({
  testDir: ".",
  testMatch: "**/*.spec.ts",
  outputDir: "../test-results",
  fullyParallel: false,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI
    ? [["list"], ["html", { open: "never", outputFolder: "../playwright-report" }]]
    : "list",
  use: {
    baseURL: `http://localhost:${PORT}`,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: "npm run build && npx vite preview",
    cwd: "..",
    url: `http://localhost:${PORT}/sign-in`,
    reuseExistingServer: false,
    timeout: 120_000,
    stdout: "ignore",
    stderr: "pipe",
  },
});
