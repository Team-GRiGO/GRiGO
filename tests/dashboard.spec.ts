import { expect, test } from "@playwright/test";

test("B manages independent pages without a demo card", async ({
  page,
}) => {
  await page.goto("http://127.0.0.1:8000/v1/auth/kakao/start");
  const directory = page.getByRole("link", { name: "내 페이지" });
  await directory.click();
  await expect(page.getByText("아직 만든 페이지가 없어요.")).toBeVisible();
  await expect(page.locator(".page-list li")).toHaveCount(0);
  await page.getByRole("button", { name: "새 페이지" }).click();
  await page.getByLabel("관리용 이름").fill("여름 특강");
  await page.getByRole("button", { name: "추가하기" }).click();
  await page.reload();
  await page.getByRole("button", { name: /공개 전/ }).click();
  await expect(page.getByRole("heading", {name: "주말 코딩 클래스"})).toBeHidden();
  await page.getByRole("searchbox").fill("특강");
  await page.getByRole("link", { name: "제작 시작" }).click();
  await page.getByRole("textbox").fill("여름 특강을 소개할 페이지를 만들어줘");
  await page.getByRole("textbox").press("Enter");
  await expect(
    page.getByRole("button", { name: "공개하기", exact: true }),
  ).toBeEnabled();
  await directory.click();
  await expect(page.getByText("초안 저장됨")).toBeVisible();
  await expect(page.locator(".page-preview .landing")).toHaveCount(1);
  await page.getByRole("button", { name: "새 페이지" }).click();
  await page.getByLabel("관리용 이름").fill("가을 독서 모임");
  await page.getByRole("button", { name: "추가하기" }).click();
  await page.getByRole("link", { name: "제작 시작" }).click();
  await expect(page.getByRole("button", { name: "공개하기", exact: true })).toBeDisabled();
  await directory.click();
  await page.getByRole("link", { name: "관리하기" }).click();
  await page
    .getByRole("banner")
    .getByRole("button", { name: "공개하기", exact: true })
    .click();
  const sheet = page.getByRole("region", { name: "미리보기" });
  await sheet.getByLabel("내용을 모두 확인했어요").check();
  await sheet.getByRole("button", { name: "공개하기", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "사이트를 공개했어요" }),
  ).toBeVisible();
  await directory.click();
  await expect(page.locator(".page-list li")).toHaveCount(2);
  await expect(page.getByText("주말 코딩 클래스")).toHaveCount(0);
  const heights = await page.locator(".page-list li").evaluateAll(
    (cards) => cards.map((card) => card.getBoundingClientRect().height),
  );
  expect(heights[0]).toBe(heights[1]);
  await expect(page.getByRole("button", { name: "공개 내리기" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: /공개 페이지/ })).toHaveCount(1);
  await expect(page.locator(".page-search svg")).toBeVisible();
  await page.getByRole("link", { name: "관리하기" }).click();
  await page.getByRole("banner").getByRole("button", { name: "공개 내리기" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "공개 내리기" }).click();
  await expect(page.getByRole("banner").getByRole("button", { name: "다시 열기" })).toBeVisible();
  await directory.click();
  await expect(page.getByText(/다시 열기 기한/)).toBeVisible();
  await page.getByRole("button", { name: "다시 열기" }).click();
  await expect(page.getByRole("link", { name: /공개 페이지/ })).toHaveCount(1);
});
