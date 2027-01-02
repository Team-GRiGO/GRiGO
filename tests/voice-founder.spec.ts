import { randomUUID } from "node:crypto";
import { test, expect, type APIRequestContext, type Page } from "@playwright/test";

const CONTROL = "http://127.0.0.1:8000/v1/sites/founder-b/";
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
  await view.getByRole("button", { name: "받은 의견" }).click();
  await expect(view.getByText("방문자가 남긴 의견을 여기서 봐요")).toBeVisible();
});

for (const trade of TRADES)
  test(`의견 · ${trade.name}의 질문으로 받고 키보드로 집계에 넣는다`, async ({ page, request }) => {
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
    await view.getByLabel(/고를 수 있는 좋았던 점/).fill(trade.tags.join("\n"));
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

    await view.getByRole("button", { name: /^받은 의견/ }).click();
    const review = view.getByRole("listitem").filter({ hasText: trade.comment });
    const answer = view.getByRole("listitem").filter({ hasText: trade.question });
    await expect(review).toContainText("연락처처럼 보이는 내용이 있어요");
    await expect(answer).toContainText(trade.options[1]);
    await expect(view.getByRole("button", { name: "받은 의견 · 확인 전 2" })).toBeVisible();
    for (const card of [review, answer]) {
      await card.getByRole("button", { name: "집계에 넣기" }).focus();
      await page.keyboard.press("Enter");
      await expect(card).toContainText("집계에 넣음");
      await expect(card.getByRole("button", { name: "집계에서 빼기" })).toBeFocused();
    }
    await view.getByLabel("상태").selectOption("approved");
    await view.getByLabel("종류").selectOption("review");
    await expect(review).toBeVisible();
    await expect(answer).toHaveCount(0);
    // 창을 벗어나면 방문자가 쓴 내용이 사라진다.
    await page.evaluate(() => window.dispatchEvent(new Event("blur")));
    await expect(review).toHaveCount(0);

    await view.getByRole("button", { name: "집계", exact: true }).click();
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
  for (const place of [/^받은 의견/, "집계", "받기 설정"]) {
    await view.getByRole("button", { name: place, exact: true }).click();
    await expect(view.locator(".g-voice-list, .g-voice-nums, .g-voice-box").first()).toBeVisible();
    expect(await view.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375);
    const heights = await view.locator(".g-voice").locator("button:visible, select:visible").evaluateAll((all) =>
      all.map((el) => el.getBoundingClientRect().height));
    expect(Math.min(...heights)).toBeGreaterThanOrEqual(44);
  }
});
