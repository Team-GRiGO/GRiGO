import { test, expect } from "@playwright/test";

const origin = new URL(process.env.GRIGO_E2E_TARGET_ORIGIN ?? "");
const sha = process.env.GRIGO_E2E_SHA;
if (origin.protocol !== "https:" || origin.username || origin.password
  || origin.pathname !== "/" || origin.search || origin.hash
  || ["grigo.site", "www.grigo.site"].includes(origin.hostname)
  || !sha || !/^[a-f0-9]{40}$/.test(sha)) {
  throw new Error("An isolated HTTPS deployment origin and exact commit SHA are required");
}

test("격리 AWS 배포 커밋과 Studio 화면", async ({ page, request }) => {
  const marker = new URL("/release.txt", origin);
  marker.searchParams.set("e2e", process.env.GRIGO_E2E_RUN ?? "smoke");
  const release = await request.get(marker.href, { headers: { "Cache-Control": "no-cache" }, maxRedirects: 0 });
  expect(release.ok()).toBeTruthy();
  expect((await release.text()).trim().split(/\s+/)[0]).toBe(sha);
  const response = await page.goto(origin.href);
  expect(response?.ok()).toBeTruthy();
  expect(new URL(page.url()).origin).toBe(origin.origin);
  await expect(page).toHaveTitle("GRiGO");
  await expect(page.getByPlaceholder("어떤 홈페이지를 만들고 싶으세요?")).toBeVisible();
  const after = await request.get(marker.href, { headers: { "Cache-Control": "no-cache" }, maxRedirects: 0 });
  expect(after.ok()).toBeTruthy();
  expect((await after.text()).trim().split(/\s+/)[0]).toBe(sha);
});
