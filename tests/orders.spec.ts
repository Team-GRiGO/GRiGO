import { expect, test } from "@playwright/test";

const visitor = "http://127.0.0.1:3001/?site=founder-b";
const control = "http://127.0.0.1:8000/v1/sites/founder-b/";
const owner = { Authorization: "Bearer dev-b" };

test("주문 · 담고 로그인해 주문하면 재고가 줄고, 취소하면 돌아온다", async ({ page, request }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  const post = async (path: string, data: object) => {
    const res = await request.post(control + path, { headers: { ...owner, "Idempotency-Key": crypto.randomUUID() }, data });
    expect(res.ok(), await res.text()).toBe(true);
    return res;
  };
  const narrow = () => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
  const { itemId } = await (await post("catalog/items", { name: "도자기 컵", price: 22000 })).json();
  try {
    await post("ordering/stock/" + itemId, { left: 2, was: null });
    await post("ordering", { open: true });
    await page.goto(visitor + "&products=" + itemId);
    await page.getByRole("combobox", { name: "수량" }).selectOption("2");
    await page.getByRole("button", { name: "장바구니에 담기" }).click();
    await expect(page.getByText("장바구니에 담았어요.")).toBeVisible();
    expect(await narrow()).toBe(true);
    await page.getByRole("link", { name: "장바구니 보기" }).click();
    await expect(page.getByRole("heading", { name: "장바구니" })).toBeVisible();

    // 로그인하고 돌아와도 장바구니가 그대로 열린다.
    await page.getByRole("button", { name: "로그인하고 주문하기" }).click();
    await page.getByRole("button", { name: "카카오 로그인" }).click();
    await expect(page.getByRole("heading", { name: "장바구니" })).toBeVisible();
    expect(await narrow()).toBe(true);
    await page.getByRole("button", { name: "주문하기", exact: true }).click();
    const form = page.getByRole("dialog", { name: "주문하기" });
    await form.getByLabel("이름").fill("김방문");
    await form.getByLabel("연락처").fill("010-1234-5678");
    await form.getByLabel("개인정보 수집·이용에 동의해요").check();
    // 저장된 뒤 응답만 끊겨도 다시 누르면 한 건만 주문한다.
    let cut = true;
    await page.route("**/sites/founder-b/orders", async (route) => {
      if (!cut || route.request().method() !== "POST") return route.fallback();
      cut = false;
      await route.fetch();
      return route.abort();
    });
    const send = form.getByRole("button", { name: "44,000원 주문하기" });
    await send.click();
    await expect(form.getByText("주문을 보내지 못했어요.")).toBeVisible();
    await send.click();

    await expect(page.getByRole("heading", { name: "내 주문" })).toBeVisible();
    await expect(page.getByText("주문했어요.")).toBeVisible();
    const cancel = page.getByRole("button", { name: /도자기 컵 .* 주문 취소/ });
    await expect(cancel).toHaveCount(1);
    expect(await narrow()).toBe(true);
    await page.getByRole("link", { name: "장바구니" }).click();
    await expect(page.getByText("장바구니가 비어 있어요.")).toBeVisible();
    await page.goto(visitor + "&products=" + itemId);
    await expect(page.getByText("품절됐어요.")).toBeVisible();

    await page.getByRole("link", { name: "내 주문" }).click();
    await cancel.click();
    await page.getByRole("button", { name: "취소하기" }).click();
    await expect(page.getByText("주문을 취소했어요.")).toBeVisible();
    // 로그아웃하면 본인 주문이 화면에 남지 않는다.
    await page.getByRole("button", { name: "로그아웃" }).click();
    await expect(page.getByText("주문을 보려면 먼저 로그인해 주세요.")).toBeVisible();
    await expect(page.getByText("도자기 컵")).toHaveCount(0);
    await page.goto(visitor + "&products=" + itemId);
    await expect(page.getByRole("button", { name: "장바구니에 담기" })).toBeVisible();
  } finally {
    // 다른 시험이 같은 사이트의 메뉴를 본다.
    await post("ordering", { open: false });
    await request.post(`${control}catalog/items/${itemId}/remove`, { headers: owner });
  }
});
