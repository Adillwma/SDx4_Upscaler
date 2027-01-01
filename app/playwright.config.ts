import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  timeout: 30_000,
  // The first job imports PyTorch, which takes a while on a busy machine.
  expect: { timeout: 15_000 },
  fullyParallel: true,
  workers: 3,
  use: { baseURL: "http://localhost:4173", viewport: { width: 1280, height: 800 } },
  webServer: { command: "npx vite preview --port 4173 --strictPort", port: 4173 },
});
