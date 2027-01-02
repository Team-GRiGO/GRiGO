import { expect, test, type Page } from "@playwright/test";

// 빌드와 시험 모두 NEXT_PUBLIC_DOMAIN_PUBLISH=1로 실행한다.
// 일반 빌드에는 추가 페이지 편집기가 없다.
if (process.env.NEXT_PUBLIC_DOMAIN_PUBLISH === "1") {
  const spec = { schemaVersion: 1, pageType: "landing", blocks: [{ id: "title", type: "heading", text: "첫 제목" }] };
  const extra = {
    title: "행사 안내", path: "events",
    spec: { ...spec, blocks: [{ id: "title", type: "heading", text: "행사 제목" }] },
  };
  async function setup(page: Page, home = spec) {
    const draft = { jobId: "home", revision: 1, version: 1, spec: home, savedAt: new Date().toISOString() };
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
  }

  test("추가 페이지를 쓰던 중 닫거나 저장이 실패하면 묻고 다시 저장하면 묻지 않는다", async ({ page, baseURL }) => {
    const studio = baseURL ?? "http://127.0.0.1:3000";
    const writes: { pages: (typeof extra)[]; version: number }[] = [];
    let release!: () => void;
    const pending = new Promise<void>((resolve) => { release = resolve; });
    await setup(page);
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

  test("이름 변경으로 메인·추가 페이지 저장이 겹쳐도 두 요청이 모두 서버에 닿는다", async ({ page, baseURL }) => {
    // 페이지당 20개 블록, 문구당 400자 이내인 상태에서도 세 페이지가 64KiB를 넘는다.
    const large = {
      ...spec,
      blocks: [...spec.blocks, ...Array.from({ length: 19 }, (_, i) =>
        ({ id: "copy" + i, type: "text", text: "이용안내".repeat(100) }))],
    };
    const pages = [{ ...extra, spec: large }, { title: "오시는 길", path: "map", spec: large }];
    await setup(page, large);
    let release!: () => void;
    const pending = new Promise<void>((resolve) => { release = resolve; });
    const writes: { path: string; bytes: number; name: string }[] = [];
    await page.route("**/sites/founder-a/{draft,pages}", async (route) => {
      const request = route.request();
      const isPages = request.url().endsWith("/pages");
      if (request.method() === "GET")
        return isPages
          ? route.fulfill({ json: { pages, version: 7, changed: false } })
          : route.fallback();
      const body = request.postDataJSON();
      writes.push({
        path: isPages ? "pages" : "draft",
        bytes: request.postDataBuffer()!.length,
        name: (isPages ? body.pages[0] : body).spec.siteName,
      });
      if (isPages) await pending;
      return route.fulfill({ json: { ...body, version: body.version + 1, changed: true } });
    });
    await page.goto((baseURL ?? "http://127.0.0.1:3000") + "/#make");
    await page.getByRole("button", { name: "사이트 이름 변경" }).click();
    const rename = page.getByRole("dialog", { name: "사이트 이름 변경" });
    await rename.getByRole("textbox").fill("새 이름");
    await rename.getByRole("button", { name: "저장" }).click();
    try {
      await expect.poll(() => writes.map((write) => write.path)).toEqual(["pages", "draft"]);
      expect(writes[0].bytes + writes[1].bytes).toBeGreaterThan(65536);
      expect(writes.every((write) => write.bytes < 60_000 && write.name === "새 이름")).toBe(true);
    } finally {
      release();
    }
    await expect(page.getByRole("button", { name: "사이트 이름 변경" })).toBeEnabled();
  });
}
