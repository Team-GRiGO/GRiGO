import { expect, test } from "@playwright/test";

// 빌드와 시험 모두 NEXT_PUBLIC_DOMAIN_PUBLISH=1로 실행한다.
// 일반 빌드에는 추가 페이지 편집기가 없다.
if (process.env.NEXT_PUBLIC_DOMAIN_PUBLISH === "1") {
  test("추가 페이지를 쓰던 중 닫거나 저장이 실패하면 묻고 다시 저장하면 묻지 않는다", async ({ page, baseURL }) => {
    const studio = baseURL ?? "http://127.0.0.1:3000";
    const spec = { schemaVersion: 1, blocks: [{ id: "title", type: "heading", text: "첫 제목" }] };
    const draft = { jobId: "home", revision: 1, version: 1, spec, savedAt: new Date().toISOString() };
    const extra = {
      title: "행사 안내", path: "events",
      spec: { ...spec, blocks: [{ id: "title", type: "heading", text: "행사 제목" }] },
    };
    const writes: { pages: (typeof extra)[]; version: number }[] = [];
    let release!: () => void;
    const pending = new Promise<void>((resolve) => { release = resolve; });
    await page.route("**/v1/auth/me", (route) => route.fulfill({ json: {
      userId: "test", provider: "google", name: "창업자", siteId: "founder-a", profileImageUrl: null,
    } }));
    await page.route("**/sites/founder-a/draft", (route) => route.fulfill({ json: draft }));
    await page.route("**/sites/founder-a/generations/home", (route) =>
      route.fulfill({ json: { ...draft, status: "succeeded" } }));
    await page.route("**/sites/founder-a/publication", (route) =>
      route.fulfill({ json: { status: "never", reopenUntil: null } }));
    await page.route("**/sites/founder-a/collect", (route) => route.fulfill({ json: { collect: false } }));
    await page.route("**/sites/founder-a/releases", (route) => route.fulfill({ json: [] }));
    await page.route("**/sites/founder-a/pages", async (route) => {
      if (route.request().method() === "GET")
        return route.fulfill({ json: { pages: [extra], version: 7, changed: true } });
      const body = route.request().postDataJSON();
      writes.push(body);
      if (writes.length === 1) {
        await pending;
        return route.fulfill({ status: 503 });
      }
      return route.fulfill({ json: { pages: body.pages, version: 8, changed: true } });
    });
    await page.goto(studio + "/#make");
    await page.locator(".g-pages-btn").click();
    await page.getByText("행사 안내", { exact: true }).click();
    await page.getByText("행사 제목", { exact: true }).dblclick();
    await page.getByLabel("제목", { exact: true }).fill("닫기 직전 문구");
    async function stay() {
      const asking = page.waitForEvent("dialog");
      await page.close({ runBeforeUnload: true });
      const dialog = await asking;
      expect(dialog.type()).toBe("beforeunload");
      await dialog.dismiss();
    }
    await stay();
    await expect.poll(() => writes.length).toBe(1);
    expect(writes[0].version).toBe(7);
    expect(writes[0].pages[0].spec.blocks[0].text).toBe("닫기 직전 문구");
    await stay();
    release();
    const retry = page.getByRole("button", { name: "다시 저장" });
    await expect(retry).toBeVisible();
    await stay();
    await retry.click();
    await expect(retry).toBeHidden();
    expect(writes).toEqual([writes[0], writes[0]]);
    const prompts: string[] = [];
    page.on("dialog", (dialog) => { prompts.push(dialog.type()); return dialog.accept(); });
    const closed = page.waitForEvent("close");
    await page.close({ runBeforeUnload: true });
    await closed;
    expect(prompts).toEqual([]);
  });
}
