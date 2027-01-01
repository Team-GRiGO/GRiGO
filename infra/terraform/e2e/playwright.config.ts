import { defineConfig } from "@playwright/test";
import { viewerState } from "./viewer";

const viewer = viewerState(process.env.GRIGO_E2E_TARGET_ORIGIN, process.env.GRIGO_E2E_VIEWER);
const worker = process.env.TEST_WORKER_INDEX !== undefined;
if (viewer) {
  if (process.env.DEBUG || process.env.NODE_DEBUG || process.env.PWDEBUG ||
      process.env.PW_TEST_CONNECT_WS_ENDPOINT || process.env.PLAYWRIGHT_DASHBOARD ||
      process.argv.some(arg => /^--(trace|debug|ui|headed)(=|$)/.test(arg))) {
    throw new Error("Diagnostic or remote sessions are disabled for the signed smoke");
  }
  // Validate during discovery too, but never serialize signed values in the
  // coordinator config or pass the raw environment secret to Chrome.
  process.env.PLAYWRIGHT_NO_COPY_PROMPT = "1";
  if (worker) delete process.env.GRIGO_E2E_VIEWER;
}

export default defineConfig({
  testDir: ".",
  testMatch: "aws-smoke.spec.ts",
  workers: 1,
  timeout: 30000,
  preserveOutput: "never",
  use: {
    channel: "chrome", headless: true, trace: "off", screenshot: "off", video: "off",
    ...(viewer && worker ? { storageState: viewer, serviceWorkers: "block" as const } : {}),
  },
});
