import { randomUUID } from "node:crypto";
import { test, expect, type APIRequestContext, type Page } from "@playwright/test";

const CONTROL = "http://127.0.0.1:8000/v1/sites/founder-b/";
const OWNER = { Authorization: "Bearer dev-b" };
const PUBLIC = "http://127.0.0.1:8001/sites/founder-b/";
// 업종이 달라도 같은 화면으로 쓸 수 있는지 두 가지로 확인한다. 공개본이 있는 B 사이트를 함께 쓴다.
const TRADES = [
  {
    name: "도예 공방", ask: "수업은 어떠셨나요?", tags: ["설명이 쉬워요", "재료가 좋아요"],
    question: "어떻게 알고 오셨나요?", options: ["지인 소개", "검색"],
    comment: "그릇 두 개를 완성했어요. 010-0000-0000으로 연락 주세요.",
  },
  {
    name: "자전거 수리점", ask: "수리는 만족스러우셨나요?", tags: ["빨라요", "가격이 적당해요"],
    question: "어떤 일로 오셨나요?", options: ["점검", "펑크"],
    comment: "브레이크를 그날 고쳐 주셨어요. 010-0000-0000으로 연락 주세요.",
  },
];

async function openVoice(page: Page, provider: "google" | "kakao") {
  await page.goto(`http://127.0.0.1:8000/v1/auth/${provider}/start`);
  await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  await page.goto("http://127.0.0.1:3000/#view");
  await page.getByRole("button", { name: "의견", exact: true }).click();
}
async function submit(request: APIRequestContext, body: object) {
  const { voiceVersion } = await (await request.get(PUBLIC + "voice")).json();
  const sent = await request.post(PUBLIC + "voice/entries", {
    headers: { "Idempotency-Key": randomUUID() },
    data: { voiceVersion, consent: true, ...body },
  });
  expect(sent.status()).toBe(201);
}

test("의견 · 처음에는 설정만 보이고 저장한 뒤 접수를 켠다", async ({ page }) => {
  await openVoice(page, "google");
  const view = page.getByLabel("미리보기", { exact: true });
  await expect(view.getByRole("heading", { name: "의견 받기" })).toBeVisible();
  await expect(view.getByRole("switch", { name: "의견 접수" })).toHaveCount(0);
  await view.getByRole("button", { name: "저장하기" }).click();
  const intake = view.getByRole("switch", { name: "의견 접수" });
  await expect(intake).not.toBeChecked();
  await intake.focus();
  await page.keyboard.press("Space");
  await expect(intake).toBeChecked();
  await view.getByRole("button", { name: "집계" }).click();
  await expect(view.getByText("아직 집계에 넣은 의견이 없어요")).toBeVisible();
});

for (const trade of TRADES)
  test(`의견 · ${trade.name}의 질문을 저장해 받고 집계에 넣은 숫자를 키보드로 확인한다`, async ({ page, request }) => {
    await openVoice(page, "kakao");
    const view = page.getByLabel("미리보기", { exact: true });
    const setup = view.getByRole("button", { name: "받기 설정" });
    const ask = view.getByRole("textbox", { name: "방문자에게 묻는 말" });
    const openSetup = async () => {
      await expect(setup.or(ask)).toBeVisible();
      if (await setup.isVisible()) await setup.click();
    };
    await openSetup();
    await ask.fill(trade.ask);
    await view.getByLabel(/‘해당하는 점’에서 고를 항목/).fill(trade.tags.join("\n"));
    const survey = view.getByRole("switch", { name: "설문" });
    if (!(await survey.isChecked())) await survey.click();
    await view.getByLabel("2번 질문").fill(trade.question);
    await view.getByLabel("2번 형식").selectOption("choice");
    await view.getByLabel("2번 보기").fill(trade.options.join("\n"));
    // 저장하지 않은 내용은 위의 탭을 옮겨도 남는다.
    await page.getByRole("button", { name: "분석", exact: true }).click();
    await page.getByRole("button", { name: "의견", exact: true }).click();
    await openSetup();
    await expect(ask).toHaveValue(trade.ask);
    await view.getByRole("button", { name: "저장하기" }).click();
    await expect(view.getByText(/^저장했어요/)).toBeVisible();
    const intake = view.getByRole("switch", { name: "의견 접수" });
    if (!(await intake.isChecked())) await intake.click();
    await expect(intake).toBeChecked();

    await submit(request, { kind: "review", rating: 4, comment: trade.comment, tags: [trade.tags[1]] });
    await submit(request, { kind: "survey", answers: { q1: 5, q2: trade.options[1] } });

    await view.getByRole("button", { name: "집계", exact: true }).focus();
    await page.keyboard.press("Enter");
    const waiting = view.getByRole("listitem").filter({ hasText: "확인 전" });
    await expect(waiting).toContainText("2건");
    // 고르는 화면은 아직 없어 관리 API로 집계에 넣는다.
    const { items } = await (await request.get(CONTROL + "voice/entries?moderation=pending", { headers: OWNER })).json();
    for (const { entryId } of items)
      expect((await request.post(CONTROL + "voice/entries/" + entryId, {
        headers: OWNER, data: { moderation: "approved" },
      })).status()).toBe(200);
    const again = view.getByRole("button", { name: "새로 확인" });
    await again.focus();
    await page.keyboard.press("Enter");
    await expect(waiting).toContainText("0건");
    await expect(again).toBeFocused();
    await expect(view.getByRole("heading", { name: /설문 1건/ })).toBeVisible();
    await expect(view.getByRole("heading", { name: trade.question })).toBeVisible();
    await expect(view.getByRole("listitem").filter({ hasText: trade.options[1] })).toContainText("1");
    await expect(view).not.toContainText(trade.comment);
  });

test("의견 · 다른 창업자는 읽거나 바꿀 수 없다", async ({ request }) => {
  const headers = { Authorization: "Bearer dev-a" };
  for (const path of ["voice", "voice/entries", "voice/summary"])
    expect((await request.get(CONTROL + path, { headers })).status()).toBe(403);
  const changed = await request.post(CONTROL + "voice/open", { headers, data: { open: false } });
  expect(changed.status()).toBe(403);
});

test("의견 · 375px에서 가로로 넘치지 않고 누르는 곳이 44px 이상이다", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await openVoice(page, "kakao");
  const view = page.getByLabel("미리보기", { exact: true });
  for (const place of ["집계", "받기 설정"]) {
    await view.getByRole("button", { name: place, exact: true }).click();
    await expect(view.locator(".g-voice-nums:visible, .g-voice-box:visible").first()).toBeVisible();
    expect(await view.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375);
    const heights = await view.locator(".g-voice").locator("button:visible, select:visible").evaluateAll((all) =>
      all.map((el) => el.getBoundingClientRect().height));
    expect(Math.min(...heights)).toBeGreaterThanOrEqual(44);
  }
  // 띄어쓰기 없는 긴 질문과 큰 숫자도 넘치지 않는다.
  await page.route("**/voice", async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const config = {
      review: { enabled: true, prompt: "어땠나요?", tags: ["가".repeat(30)], requireComment: false },
      survey: {
        enabled: true,
        title: "설문",
        questions: [{ id: "q1", type: "rating", label: "W".repeat(80), required: true, options: null }],
      },
      consentPurpose: "안내 개선",
    };
    await route.fulfill({ json: { open: true, voiceVersion: "v1", config } });
  });
  await page.route("**/voice/summary", (route) =>
    route.fulfill({
      json: {
        approvedCount: 123456789, pendingCount: 123456789, hiddenCount: 123456789,
        reviews: { count: 1, averageRating: 5, ratingDistribution: { 5: 1 }, tagCounts: { ["가".repeat(30)]: 1 } },
        surveys: { count: 123456788, questionCounts: { q1: { 5: 123456788 } } },
      },
    }));
  await view.getByRole("button", { name: "집계", exact: true }).click();
  await expect(view.getByRole("heading", { name: "W".repeat(80) })).toBeVisible();
  expect(await view.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
});
