// Proves that the page checker can start its browser. Opens no page.
// Keep the launch options the same as in workers/checks/browser.mjs.
import { chromium } from "@playwright/test";

const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || undefined,
  headless: true,
  timeout: 10000,
});
await browser.close();
console.log("BROWSER_OK");
