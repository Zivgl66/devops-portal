import { defineConfig, devices } from "@playwright/test";

// Runs against a live stack (default: docker compose on :3030, which uses dev sign-in).
export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3030",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    // the UI animates (src/styles.css "Motion"); reduced motion makes that instant in tests
    contextOptions: { reducedMotion: "reduce" },
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
