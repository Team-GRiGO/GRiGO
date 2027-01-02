import { expect, test, type APIRequestContext } from "@playwright/test";

const visitor = "http://127.0.0.1:3001/?site=founder-b";
const items = "http://127.0.0.1:8000/v1/sites/founder-b/catalog/items";
const owner = { Authorization: "Bearer dev-b" };

async function add(request: APIRequestContext, data: object) {
  const res = await request.post(items, { headers: { ...owner, "Idempotency-Key": crypto.randomUUID() }, data });
  expect(res.status(), await res.text()).toBe(201);
  return (await res.json()) as { itemId: string };
}

test("상품 · 검색과 필터를 함께 쓰고 숨긴 상품은 직접 주소로도 볼 수 없다", async ({ page, request }) => {
  await page.setViewportSize({ width: 375, height: 720 });
  const made = [
    await add(request, { name: "도자기 컵", price: 22000, category: "소품" }),
    await add(request, { name: "도자기 수업", price: 45000, category: "수업", description: "첫 줄\n둘째 줄" }),
    await add(request, { name: "도자기 정규반", price: 180000, category: "수업" }),
  ];
  const hidden = await add(request, { name: "도자기 비밀", price: 1, visible: false });
  try {
    await page.goto(visitor + "&products=1");
    const cards = page.getByRole("main").getByRole("listitem");
    await expect(cards).toHaveCount(3);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);

    await page.getByRole("searchbox", { name: "검색어" }).fill("도자기");
    await page.getByText("분류·가격·정렬").click();
    await page.getByRole("combobox", { name: "분류" }).selectOption("수업");
    await page.getByLabel("최대 가격(원)").fill("100000");
    await page.getByRole("button", { name: "적용" }).click();
    await expect(cards).toHaveCount(1);
    await expect(page.getByRole("combobox", { name: "분류" })).toHaveValue("수업");

    await cards.getByRole("link").click();
    await expect(page.getByRole("heading", { name: "도자기 수업" })).toBeVisible();
    await expect(page.getByText("45,000원")).toBeVisible();
    await page.goBack();
    await expect(cards).toHaveCount(1);
    await page.getByRole("link", { name: "조건 지우고 모두 보기" }).click();
    await expect(cards).toHaveCount(3);

    await page.goto(visitor + "&products=" + hidden.itemId);
    await expect(page.getByText("지금은 볼 수 없는 상품이에요.")).toBeVisible();
    await expect(page.getByText("도자기 비밀")).toHaveCount(0);
  } finally {
    // 다른 시험이 같은 사이트의 메뉴를 본다.
    for (const { itemId } of [...made, hidden])
      await request.post(`${items}/${itemId}/remove`, { headers: owner });
  }
});
