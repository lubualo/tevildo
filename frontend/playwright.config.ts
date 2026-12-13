import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests for critical user flows only (see CLAUDE.md test pyramid).
 *
 * Run with `make e2e`: an isolated stack (tevildo_e2e database, its own
 * backend and frontend) is started by docker compose, never the dev data.
 */
export default defineConfig({
  testDir: "./e2e",
  // Flows share one database: run serially for deterministic state.
  workers: 1,
  fullyParallel: false,
  forbidOnly: true,
  retries: 0,
  // First hits compile pages in `next dev`, so allow generous timeouts.
  timeout: 90_000,
  expect: { timeout: 20_000 },
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  outputDir: "test-results",
  use: {
    baseURL: process.env.BASE_URL ?? "http://localhost:3000",
    navigationTimeout: 60_000,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
