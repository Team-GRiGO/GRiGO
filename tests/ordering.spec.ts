import { expect, test } from "@playwright/test";

test("주문 설정 · 모바일에서 접수와 판매 가능 수량을 저장하고 다시 확인한다", async ({ page, request }) => {
  const base = "http://127.0.0.1:8000/v1/sites/founder-a/";
  const headers = { Authorization: "Bearer dev-a" };
  const created = await request.post(base + "catalog/items", {
    headers: { ...headers, "Idempotency-Key": crypto.randomUUID() },
    data: { name: "주문 시험 상품", price: 1000 },
  });
  expect(created.status()).toBe(201);
  const { itemId } = await created.json();
  const login = await (await request.get(base + "customers", { headers })).json();
  const ordering = await (await request.get(base + "ordering", { headers })).json();
  try {
    await request.post(base + "customers", { headers, data: { open: true } });
    await request.post(base + "ordering", { headers, data: { open: false } });
    await page.setViewportSize({ width: 375, height: 800 });
    await page.goto("http://127.0.0.1:8000/v1/auth/google/start");
    await page.getByRole("button", { name: /계정 메뉴$/ }).click();
    await page.getByRole("button", { name: "계정", exact: true }).click();
    const panel = page.getByRole("region", { name: "주문 설정과 재고" });
    await panel.getByText("주문 설정과 재고 보기").click();
    const row = panel.locator("form").filter({ hasText: "주문 시험 상품" });
    await expect(row).toContainText("판매 전");
    await row.getByRole("spinbutton").fill("3");
    await row.getByText("재고 저장").click();
    await expect(row).toContainText("남은 수량 3개");
    await panel.getByText("주문 접수 켜기").click();
    await expect(panel).toContainText("주문을 받고 있어요.");
    await panel.getByText("주문 설정과 재고 닫기").click();
    await panel.getByText("주문 설정과 재고 보기").click();
    await expect(row).toContainText("남은 수량 3개");
    await panel.getByText("주문 접수 끄기").click();
    await expect(panel).toContainText("주문 접수가 꺼져 있어요.");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  } finally {
    await request.post(base + "ordering", { headers, data: ordering });
    await request.post(base + "customers", { headers, data: login });
    await request.post(base + "catalog/items/" + itemId + "/remove", { headers });
  }
});
