import { expect, test } from "@playwright/test";

const studio = process.env.SUPPORT_TEST_URL ?? "http://127.0.0.1:3000/";

test.describe("고객지원 챗봇 위젯", () => {
  test.beforeEach(async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto(studio, { waitUntil: "domcontentloaded" });
  });

  test("우측 하단 버튼 클릭으로 열고 바로 FAQ 시나리오를 탐색할 수 있다", async ({
    page,
  }) => {
    const launcher = page.getByTestId("support-chat-launcher");
    await expect(launcher).toBeVisible();

    await launcher.click();
    const panel = page.getByTestId("support-chat-panel");
    await expect(panel).toBeVisible();

    // 언어·설정 탭 없이 바로 채팅 선택지가 보여야 한다
    await expect(
      page.getByRole("button", { name: "GRiGO는 처음이에요" }),
    ).toBeVisible();
    await expect(page.getByText("메시지 번역 표시")).toHaveCount(0);

    // 1단계 -> 2단계 선택
    await page.getByRole("button", { name: "공개·도메인·관리" }).click();
    await page.getByRole("button", { name: "공개 / 공개 내리기 방법" }).click();
    await expect(panel).toContainText("공개하기");

    // 처음으로 초기화
    await page.getByRole("button", { name: "처음으로" }).click();
    await expect(
      page.getByRole("button", { name: "계정·로그인 도움" }),
    ).toBeVisible();

    // ESC 키로 닫기
    await page.keyboard.press("Escape");
    await expect(panel).toBeHidden();
  });

  test("자유 질문 입력 시 답변을 반환한다", async ({ page }) => {
    await page.getByTestId("support-chat-launcher").click();

    const input = page.getByTestId("support-chat-input");
    await input.fill("로그인이 안 돼요");
    const response = page.waitForResponse(
      (r) =>
        r.url().endsWith("/v1/support/chat") && r.request().method() === "POST",
    );
    await page.getByTestId("support-chat-send").click();
    expect((await response).status()).toBe(200);
    await expect(page.getByTestId("support-chat-messages")).toContainText(
      "Google",
    );

    const messages = page.getByTestId("support-chat-messages");
    await expect(messages).toContainText("로그인이 안 돼요");
    await expect(messages.locator('[data-role="bot"]')).toHaveCount(2);
  });

  test("모바일 뷰포트에서도 화면 밖으로 넘치지 않고 열린다", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByTestId("support-chat-launcher").click();

    const panel = page.getByTestId("support-chat-panel");
    await expect(panel).toBeVisible();

    const box = await panel.boundingBox();
    expect(box).not.toBeNull();
    if (box) {
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(390);
    }
  });
});

test("로그인·제작 화면에서 숨기고 홈에서 다시 표시한다", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(studio, { waitUntil: "domcontentloaded" });
  const launcher = page.getByTestId("support-chat-launcher");
  await expect(launcher).toBeVisible();
  await page.getByRole("button", { name: "로그인", exact: true }).click();
  await expect(page).toHaveURL(/#login$/);
  await expect(launcher).toHaveCount(0);
  await page.getByRole("button", { name: "Google로 로그인" }).click();
  await expect(page.getByAltText("내 프로필")).toBeVisible();
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill("주말 코딩 수업을 소개하는 페이지를 만들어 주세요.");
  await prompt.press("Enter");
  // 서버에 저장한 초안이 열려 있으면 새로 만들기 전에 묻는다.
  await page.waitForFunction(() => location.hash === "#make" || !!document.querySelector("dialog[open]"));
  const renew = page.getByRole("alertdialog", { name: "새로 만들까요?" });
  if (await renew.isVisible()) await renew.getByRole("button", { name: "새로 만들기" }).click();
  await expect(page).toHaveURL(/#make$/);
  await expect(launcher).toHaveCount(0);
  await page.evaluate(() => {
    location.hash = "view";
  });
  await expect(launcher).toHaveCount(0);
  await page.evaluate(() => {
    location.hash = "";
  });
  await expect(launcher).toBeVisible();
});
