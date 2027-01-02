// Checks one public page like a visitor, without sending anything.
// stdin: {url, siteId, releaseId, blocks: [{id, text|null}], cta: [{id, form}]}
// stdout: one line {ok, reasons}. Any other ending means the checker itself failed.
// All waits together stay under the 60 seconds main.py allows.
import { chromium } from "@playwright/test";
import { text as read } from "node:stream/consumers";

const SAFE = new Set(["GET", "HEAD", "OPTIONS"]);

// Runs in the page. IDs of expected blocks that do not show anything.
function missing(root, blocks) {
  const plain = (s) => s.replace(/\s+/g, " ").trim();
  const shown = (e) => {
    const { width, height } = e.getBoundingClientRect();
    return width > 0 && height > 0 && e.checkVisibility({ visibilityProperty: true });
  };
  const all = [...root.querySelectorAll("[data-block]")];
  return blocks.filter(({ id, text }) =>
    !all.some((block) =>
      block.dataset.block === id &&
      [block, ...block.querySelectorAll("*")].some(shown) &&
      (text === null
        ? plain(block.textContent) || block.querySelector("img,picture,svg,video,canvas")
        : plain(block.textContent).includes(plain(text)))));
}

async function inspect(page, job) {
  const answer = page.waitForResponse(
    (r) => {
      const { pathname } = new URL(r.url());
      // A site with its own address reads a published file instead of the API.
      return r.request().method() === "GET" &&
        (pathname === "/__published.json" || pathname.endsWith("/sites/" + job.siteId));
    },
    { timeout: 20000 },
  );
  answer.catch(() => {}); // navigation can fail first
  let site;
  try {
    const document = await page.goto(job.url, { waitUntil: "domcontentloaded", timeout: 15000 });
    if (!document?.ok()) return ["PAGE_UNAVAILABLE"];
    const response = await answer;
    if (!response.ok()) return ["PAGE_UNAVAILABLE"];
    site = await response.json();
  } catch {
    return ["PAGE_UNAVAILABLE"];
  }
  if (site?.releaseId !== job.releaseId) return ["WRONG_VERSION"];

  const sections = job.blocks.some((b) => b.text === null);
  const view = sections ? page.frameLocator("iframe.section-page") : page;
  const until = Date.now() + 10000;
  let absent = true;
  while (absent && Date.now() < until) {
    absent = await view.locator(":root").evaluate(missing, job.blocks, { timeout: 2000 })
      .then((ids) => ids.length > 0, () => true);
    if (absent) await page.waitForTimeout(250);
  }
  const reasons = absent ? ["BLOCK_MISSING"] : [];

  try {
    for (const { id, form } of job.cta) {
      const button = view
        // A banner can be one link, with both marks on the same element.
        // Carousels keep the other slides in the page, but inert.
        .locator(sections
          ? `:is([data-block="${id}"] a, a[data-block="${id}"])[data-action]:not([inert] *)`
          : `[data-block="${id}"] button`)
        .filter({ visible: true })
        .first();
      await button.click({ trial: true, timeout: 3000 });
      // Without formVersion the form is closed, and the button only shows a message.
      if (!form || !site.formVersion) continue;
      await button.click({ timeout: 3000 });
      const dialog = page.locator("dialog[open]");
      await dialog.waitFor({ timeout: 3000 });
      await dialog.evaluate((e) => e.close());
    }
  } catch {
    reasons.push("CTA_BROKEN");
  }
  return reasons;
}

const job = JSON.parse(await read(process.stdin));
const token = process.env.GRIGO_INTERNAL_TOKEN;
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || undefined,
  headless: true,
  timeout: 10000,
});
try {
  const context = await browser.newContext({ serviceWorkers: "block", reducedMotion: "reduce" });
  // Nothing may be submitted, and the check must not count as a visit.
  await context.route("**/*", (route) =>
    !SAFE.has(route.request().method()) ? route.abort()
      // Keeps the check out of the traffic counts. Another origin could refuse the extra header.
      : route.continue(token && new URL(route.request().url()).origin === new URL(job.url).origin
        ? { headers: { ...route.request().headers(), "x-grigo-internal": token } } : {}));
  const page = await context.newPage();
  let crashed = false;
  page.on("crash", () => { crashed = true; });
  const reasons = await inspect(page, job);
  // A browser or page process that died, for example without memory, is not a broken page.
  if (crashed || !browser.isConnected()) throw new Error("browser closed");
  console.log(JSON.stringify({ ok: !reasons.length, reasons }));
} finally {
  await browser.close();
}
