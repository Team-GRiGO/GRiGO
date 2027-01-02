import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

const releases = "http://127.0.0.1:8000/v1/sites/founder-b/releases";
const url = "http://127.0.0.1:8001/sites/founder-b";

test("공개 이력 · 모바일 미리보기와 승인 후 같은 주소의 새 버전 확인", async ({ page, request }) => {
  page.setDefaultTimeout(8000);
  const headers = { Authorization: "Bearer dev-b" };
  const history = async () => (await request.get(releases, { headers })).json();
  const current = async () => (await request.get(url)).json();
  const first = (await history()).at(-1);
  if ((await history()).length === 1) {
    const { publishB } = JSON.parse(readFileSync("fixtures/requests.json", "utf8"));
    const result = await request.post(releases, {
      headers: { ...headers, "Idempotency-Key": "history-test" },
      data: publishB,
    });
    expect(result.status()).toBe(202);
    await expect.poll(async () => (await history()).length).toBe(2);
  }
  const before = await current();
  const generation = (await history())[0].generation;
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("http://127.0.0.1:8000/v1/auth/kakao/start");
  await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  await page.goto("http://127.0.0.1:3000/#view");
  await page.getByRole("button", { name: "대시보드", exact: true }).click();
  await page.getByRole("button", { name: "공개 이력 보기" }).click();
  const preview = page.waitForResponse(response => response.url().includes("/1/preview?"));
  await page.getByRole("button", { name: "1번 버전 미리보기", exact: true }).click();
  expect((await preview).status()).toBe(200);
  await page.getByRole("button", { name: "이 버전으로 복원" }).click();
  await expect(page.getByRole("button", { name: "복원 승인" })).toBeVisible();
  expect(await current()).toEqual(before);
  expect((await history())[0].generation).toBe(generation);
  await page.getByRole("button", { name: "복원 승인" }).click();
  await expect(page.getByText("1번 버전에서 복원", { exact: true }).first()).toBeVisible();
  const next = (await history())[0];
  expect(next).toMatchObject({ generation: generation + 1, restoredFrom: 1, specHash: first.specHash });
  expect((await current()).releaseId).toBe(next.releaseId);
  await expect(page.getByRole("link", { name: "공개 사이트 보기" })).toHaveAttribute("href", /owner=1/);
  await expect(page.getByRole("banner").getByRole("button", { name: "공개하기", exact: true })).toBeDisabled();
});

test("공개 이력 · 오래된 승인 거절 후 유실된 응답은 같은 요청으로 확인", async ({ page }) => {
  page.setDefaultTimeout(8000);
  await page.goto("http://127.0.0.1:8000/v1/auth/kakao/start");
  await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  await page.goto("http://127.0.0.1:3000/#make");
  const entries = [1, 2, 3].map(generation => ({
    generation, specHash: String(generation).repeat(64), releaseId: "v" + generation,
  }));
  const keys: string[] = [];
  const alert = page.getByRole("region", { name: "공개 이력" }).getByRole("alert");
  let latest = 2;
  await page.route(releases, route => {
    const request = route.request();
    if (request.method() === "GET")
      return route.fulfill({ json: entries.slice(0, latest).reverse() });
    keys.push(request.headers()["idempotency-key"]);
    if (request.postDataJSON().expectedGeneration !== latest)
      return route.fulfill({ status: 409, json: { detail: "stale generation" } });
    if (keys.length === 2)
      return route.fulfill({ status: 503, json: { detail: "Publishing is paused by operators" } });
    if (keys.length === 3)
      return route.fulfill({ status: 409, json: { detail: "draft changed elsewhere" } });
    if (keys.length === 4) return route.abort();
    return route.fulfill({ json: { status: "live", requestId: "retry", publicUrl: url } });
  });
  await page.route("**/releases/1/preview?*", route => route.fulfill({
    json: { spec: { schemaVersion: 1, blocks: [{id: "intro", type: "text", text: "이전 화면"}] }, pages: [] },
  }));
  await page.getByRole("button", { name: "대시보드", exact: true }).click();
  await page.getByRole("button", { name: "공개 이력 보기" }).click();
  const approve = async () => {
    await page.getByRole("button", { name: "1번 버전 미리보기", exact: true }).click();
    await page.getByRole("button", { name: "이 버전으로 복원" }).click();
    await page.getByRole("button", { name: "복원 승인" }).click();
  };
  await expect(page.getByText("2번 버전", {exact: true})).toBeVisible();
  latest = 3;
  await approve();
  await expect(alert).toContainText("공개 상태가 바뀌어");
  await expect(page.getByText("3번 버전", {exact: true})).toBeVisible();
  await approve();
  await expect(alert).toContainText("게시가 일시 중지");
  await approve();
  await expect(alert).toContainText("다른 창에서 초안을 변경");
  await approve();
  await expect(alert).toContainText("결과를 확인하지 못했어요");
  await expect(page.getByRole("button", { name: "목록으로" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "취소", exact: true })).toBeDisabled();
  await page.goto("http://127.0.0.1:3000/#");
  await expect(page).toHaveURL(/#view$/);
  await page.getByRole("button", { name: "같은 요청 다시 확인" }).click();
  await expect(page.getByRole("link", { name: "공개 사이트 보기" })).toBeVisible();
  expect(keys[3]).toBeTruthy();
  expect(keys[4]).toBe(keys[3]);
});

test("다른 창에서 복원한 뒤 저장된 초안을 다시 열 수 있다", async ({ page }) => {
  page.setDefaultTimeout(8000);
  const spec = (text: string) => ({
    schemaVersion: 1, pageType: "landing", blocks: [{ id: "title", type: "heading", text }],
  });
  const old = { jobId: "old", revision: 1, version: 1, spec: spec("이 창의 초안") };
  const saved = { ...old, jobId: "new", version: 2, spec: spec("서버에 저장한 초안") };
  let server = old;
  await page.route("**/founder-a/draft", route => route.fulfill({ json: server }));
  await page.route("**/founder-a/generations/old", route => route.fulfill({
    json: { ...old, status: "succeeded", restoredBase: "restored" },
  }));
  await page.goto("http://127.0.0.1:8000/v1/auth/google/start");
  await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  await page.goto("http://127.0.0.1:3000/#make");
  const choice = page.getByRole("alertdialog", { name: "다른 창에서 이전 버전을 복원했어요" });
  await expect(choice).toBeVisible();
  server = saved;
  await choice.getByRole("button", { name: "저장된 초안 불러오기" }).click();
  const title = page.locator('[data-block="title"]');
  await expect(title).toContainText("서버에 저장한 초안");
  await expect(choice).toBeHidden();
  const write = page.waitForRequest(r => r.url().endsWith("/founder-a/draft") && r.method() === "POST");
  await title.dblclick();
  await page.getByLabel("제목", { exact: true }).fill("복원 후 수정");
  await page.keyboard.press("Enter");
  expect((await write).postDataJSON()).toMatchObject({ jobId: "new", baseRelease: "restored" });
});
