import { defineConfig } from "@playwright/test";

// Needs the whole system running: docker compose up --build
export default defineConfig({
  testDir: ".",
  // The tests share one city, so two at once could take each other's ambulances.
  workers: 1,
  timeout: 120_000,
  expect: { timeout: 10_000 },
  use: {
    baseURL: process.env.BASE_URL ?? "http://localhost:5173",
    actionTimeout: 15_000,
    trace: "retain-on-failure",
  },
});
