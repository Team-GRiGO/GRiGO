import { expect, test, type Page } from "@playwright/test";

const origin = "http://127.0.0.1:3001";
const home = origin + "/?site=founder-a";
const headers = { "access-control-allow-origin": origin, "access-control-allow-credentials": "true" };
const waiting = "예약 가능 여부를 확인하고 있어요.";
const closed = "지금은 예약을 받지 않아요.";
const dialog = (page: Page) => page.getByRole("dialog", { name: "예약하기" });

// 배경 조회만 보류한다. 창을 연 뒤에는 기존처럼 최신 회차와 내 예약을 다시 읽는다.
async function setup(page: Page, form = true) {
  const spec = {
    schemaVersion: 1,
    blocks: [{ id: "button", type: "button", text: "참여하기" }],
    links: [
      { id: "t", label: "시간 선택", target: { kind: "feature", feature: "booking" } },
      { id: "a", label: "문의하기", target: { kind: "feature", feature: "apply" } },
    ],
    form: form ? {
      title: "상담 신청", purpose: "상담 연락", submitLabel: "상담 신청하기", doneMessage: "연락드릴게요.",
      fields: [{ id: "name", type: "text", label: "이름", required: true }],
    } : undefined,
  };
  const site = { siteId: "founder-a", releaseId: "v1", login: true, spec, formVersion: form ? "1" : undefined };
  await page.route("**/sites/founder-a", (route) => route.fulfill({ headers, json: site }));
  await page.route("**/auth/me?*", (route) => route.fulfill({ headers, json: { provider: "google" } }));
  let answer!: (offer: { status: number; json: object }) => void;
  const first = new Promise<{ status: number; json: object }>((resolve) => { answer = resolve; });
  let checks = 0;
  let reads = 0;
  await page.route("**/sites/founder-a/booking", async (route) => {
    const result = checks++ === 0 ? await first : { status: 200, json: { open: true, sessions: [] } };
    await route.fulfill({ headers, ...result });
  });
  await page.route("**/sites/founder-a/bookings", (route) => {
    reads++;
    return route.fulfill({ headers, json: { items: [], next: null } });
  });
  return {
    reply: (open: boolean) => answer({ status: 200, json: { open, sessions: [] } }),
    fail: () => answer({ status: 503, json: { detail: "temporary" } }),
    reads: () => reads,
    checks: () => checks,
  };
}

for (const fallback of [false, true]) {
  const target = fallback ? "신청 폼 없는 본문 버튼을" : "예약 링크를";
  test("예약 경로 · " + target + " 응답 전에 눌러도 한 번만 연다", async ({ page }) => {
    const offer = await setup(page, !fallback);
    await page.goto(home);
    const button = page.getByRole("button", { name: fallback ? /참여하기/ : "시간 선택" });
    await button.click();
    await button.click();
    await expect(page.getByText(waiting)).toBeVisible();
    await expect(page.getByText(closed)).toHaveCount(0);
    await expect(dialog(page)).toHaveCount(0);
    offer.reply(true);
    await expect(dialog(page)).toContainText("지금 예약할 수 있는 시간이 없어요.");
    await expect(page.getByText(waiting)).toHaveCount(0);
    expect(offer.reads()).toBe(1);
  });
}

test("예약 경로 · 직접 들어온 주소에서 조회 실패 후 다시 확인한다", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 640 });
  const offer = await setup(page);
  await page.goto(home + "&feature=booking");
  await expect(page.getByText(waiting)).toBeVisible();
  offer.fail();
  await expect(page.getByRole("status")).toContainText("예약 가능 여부를 확인하지 못했어요.");
  await expect(page.getByText(closed)).toHaveCount(0);
  const retry = page.getByRole("button", { name: "다시 확인", exact: true });
  await expect(retry).toBeInViewport();
  await retry.press("Enter");
  await expect(dialog(page)).toContainText("지금 예약할 수 있는 시간이 없어요.");
  expect(offer.reads()).toBe(1);
  await expect(retry).toHaveCount(0);
});

test("예약 경로 · 실제로 접수가 끝난 경우에만 종료를 안내한다", async ({ page }) => {
  const offer = await setup(page);
  await page.goto(home);
  await page.getByRole("button", { name: "시간 선택" }).click();
  offer.reply(false);
  await expect(page.getByText(closed)).toBeVisible();
  await expect(dialog(page)).toHaveCount(0);
  expect(offer.reads()).toBe(0);
});

test("예약 경로 · 대기 중 신청을 선택하면 늦은 응답이 예약 창을 열지 않는다", async ({ page }) => {
  const offer = await setup(page);
  await page.goto(home + "&feature=booking");
  await expect(page.getByText(waiting)).toBeVisible();
  await page.getByRole("button", { name: "문의하기" }).click();
  const form = page.getByRole("dialog", { name: "상담 신청" });
  await expect(form).toBeVisible();
  await form.getByRole("button", { name: "닫기" }).click();
  offer.reply(true);
  await expect(page.getByRole("button", { name: "예약하기", exact: true })).toBeVisible();
  await expect(dialog(page)).toHaveCount(0);
  expect(offer.reads()).toBe(0);
});

test("예약 경로 · 주소를 바꾼 뒤에는 이전 링크의 응답으로 열지 않는다", async ({ page }) => {
  const offer = await setup(page);
  await page.goto(home + "&feature=booking");
  await expect(page.getByText(waiting)).toBeVisible();
  await page.evaluate(() => history.replaceState({}, "", "/?site=founder-a"));
  offer.reply(true);
  await expect(page.getByRole("button", { name: "예약하기", exact: true })).toBeVisible();
  await expect(dialog(page)).toHaveCount(0);
  expect(offer.reads()).toBe(0);
});

test("예약 경로 · 공개를 내린 사이트에서는 예약을 조회하지 않는다", async ({ page }) => {
  const offer = await setup(page);
  await page.route("**/sites/founder-a", (route) =>
    route.fulfill({ headers, status: 503, json: { errorCode: "SITE_UNPUBLISHED" } }));
  await page.goto(home + "&feature=booking");
  await expect(page.getByRole("heading", { name: "잠시 점검 중이에요" })).toBeVisible();
  expect(offer.checks()).toBe(0);
  await expect(dialog(page)).toHaveCount(0);
});
