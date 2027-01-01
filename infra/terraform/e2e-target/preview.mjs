// Local anonymous preview only. The browser has no network and no signed cookies.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";
import { chromium, expect } from "@playwright/test";

const sha = process.argv[2];
if (!/^[0-9a-f]{40}$/.test(sha)) throw Error("Supply the full reviewed commit");
const root = new URL(`./.review/${sha}/`, import.meta.url);
const manifest = JSON.parse(readFileSync(new URL("manifest.json", root), "utf8"));
execFileSync("python", [
  "-I", fileURLToPath(new URL("prepare.py", import.meta.url)),
  "--check", "--sha", sha, "--origin", manifest.origin,
], { stdio: "inherit" });
const csp = [
  "default-src 'none'", "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'",
  "script-src 'self' " + manifest.scripts.map((hash) => `'sha256-${hash}'`).join(" "),
  "style-src 'self' 'unsafe-inline'", "img-src 'self' data:", "font-src 'self' data:",
  "connect-src 'self'", "worker-src 'none'",
].join("; ");
const browser = await chromium.launch({ channel: "chrome", headless: true });
try {
  const context = await browser.newContext({ offline: true, serviceWorkers: "block" });
  const seen = new Set();
  let failures = 0;
  await context.route("**/*", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const key = url.pathname === "/" ? "index.html" : url.pathname.slice(1);
    if (url.origin !== manifest.origin || request.method() !== "GET" || !Object.hasOwn(manifest.files, key)) {
      failures++;
      return route.abort();
    }
    seen.add(key);
    const headers = {
      "Content-Security-Policy": csp, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    };
    if (key === "v1/auth/me") headers["Content-Type"] = "application/json";
    return route.fulfill({ headers, path: fileURLToPath(new URL("files/" + key, root)) });
  });
  const page = await context.newPage();
  page.on("pageerror", () => failures++);
  for (const width of [1280, 360]) {
    seen.clear();
    await page.setViewportSize({ width, height: 800 });
    await page.goto(manifest.origin);
    await expect(page).toHaveTitle("GRiGO");
    const prompt = page.getByPlaceholder("어떤 홈페이지를 만들고 싶으세요?");
    await expect(prompt).toBeVisible();
    await expect(page.getByRole("button", { name: "로그인", exact: true })).toBeVisible();
    await expect(prompt).toHaveAttribute("readonly", "");
    expect(seen.has("v1/auth/me")).toBe(true);
    expect(failures).toBe(0);
    await page.screenshot({ path: fileURLToPath(new URL(`preview-${width}.png`, root)), animations: "disabled" });
    console.log(`Offline Studio ${width}px | guest OK | unexpected requests and errors 0`);
  }
} finally {
  await browser.close();
}
