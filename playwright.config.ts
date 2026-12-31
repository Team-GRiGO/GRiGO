import { defineConfig } from "@playwright/test";
const python =
  process.platform === "win32"
    ? ".venv\\Scripts\\python.exe"
    : ".venv/bin/python";
const env = {
  GRIGO_DATA: ".local-data/e2e-" + Date.now(),
  GRIGO_DELAY: "1",
  GRIGO_ROLE: "all",
  // Never inherit real modes from the shell or .env.
  GRIGO_AI_MODE: "mock",
  GRIGO_AUTH_MODE: "mock",
  GRIGO_FOUNDER_AUTH_MODE: "mock",
};
export default defineConfig({
  testDir: "tests",
  testMatch: "**/*.spec.ts",
  workers: 1,
  fullyParallel: true,
  timeout: 60000,
  use: { channel: process.env.BROWSER_CHANNEL || undefined, headless: true },
  webServer: [
    {
      timeout: 120000,
      command:
        python +
        " -m http.server 3000 --bind 127.0.0.1 --directory apps/studio/out",
      url: "http://127.0.0.1:3000",
    },
    {
      timeout: 120000,
      command:
        python +
        " -m http.server 3001 --bind 127.0.0.1 --directory apps/runtime-web/out",
      url: "http://127.0.0.1:3001",
    },
    {
      timeout: 120000,
      command:
        python + " -m uvicorn main:app --app-dir apps/control-api --port 8000",
      url: "http://127.0.0.1:8000/health",
      env,
    },
    {
      timeout: 120000,
      command:
        python +
        " -m uvicorn runtime:app --app-dir apps/runtime-api --port 8001",
      url: "http://127.0.0.1:8001/health",
      env,
    },
  ],
});
