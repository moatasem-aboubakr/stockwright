import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

/** The API (stockwright api) in development; the browser only ever talks to the Vite origin. */
const API_TARGET = process.env.STOCKWRIGHT_API_URL ?? "http://127.0.0.1:8000";

/**
 * The production Content-Security-Policy of ARCHITECTURE §7 for the SPA. `vite preview` serves the built
 * app with it so the end-to-end smoke test fails if the bundle ever needs inline scripts or styles.
 */
export const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "frame-ancestors 'none'",
  "base-uri 'none'",
  "form-action 'self'",
  "object-src 'none'",
].join("; ");

const apiProxy = {
  "/api": {
    target: API_TARGET,
    // Keep the browser's Origin header: the API checks it against APP_ORIGIN (http://localhost:5173).
    changeOrigin: false,
    secure: false,
  },
};

export default defineConfig({
  plugins: [react()],
  server: {
    host: "localhost",
    port: 5173,
    strictPort: true,
    proxy: apiProxy,
  },
  preview: {
    host: "localhost",
    port: 4173,
    strictPort: true,
    proxy: apiProxy,
    headers: {
      "Content-Security-Policy": CONTENT_SECURITY_POLICY,
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    },
  },
  build: {
    target: "es2022",
    // data: URIs would be blocked by `default-src 'self'`; always emit assets as files.
    assetsInlineLimit: 0,
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("node_modules/d3-") || id.includes("node_modules/internmap"))
            return "charts";
          if (id.includes("node_modules/qrcode-generator")) return "qr";
          if (
            id.includes("node_modules/react") ||
            id.includes("node_modules/scheduler") ||
            id.includes("node_modules/@tanstack") ||
            id.includes("node_modules/openapi-fetch")
          ) {
            return "vendor";
          }
          return undefined;
        },
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
    // CSS is not processed in unit tests, except the token file the contrast test reads.
    css: { include: [/tokens\.css/] },
    // At most two workers: the build machine is shared.
    pool: "threads",
    maxWorkers: 2,
    fileParallelism: true,
    // `npm run test:coverage`: line and branch coverage of the application source (V8).
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.test.{ts,tsx}", "src/test/**", "src/api/schema.d.ts", "src/main.tsx"],
      reporter: ["text-summary", "json-summary"],
      reportsDirectory: "coverage",
    },
  },
});
