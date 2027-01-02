// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Catalog } from "../../runtime-web/app/catalog";
import { PageMenu, type PublicRoutes } from "../../runtime-web/app/page-links";

const item = (n: number) => ({
  itemId: "item_" + n, name: "상품 " + n, description: "설명", price: n * 1000, category: "수업", image: null,
});
const page = (over = {}) => ({ items: [item(1)], total: 1, next: null, categories: ["수업", "소품"], ...over });
const answer = (status: number, body: unknown = {}) => ({ ok: status === 200, status, json: async () => body });
const load = vi.fn();
const show = (search: string) => {
  history.replaceState(null, "", "/?site=founder-a&" + search);
  return render(<Catalog api="http://api" site="founder-a" photo={(id) => "/photo/" + id} />);
};
beforeEach(() => {
  vi.stubGlobal("React", React);
  vi.stubGlobal("fetch", load);
  load.mockReset();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("주소의 조건을 함께 보내고 잘못된 값은 버린다", async () => {
  load.mockResolvedValue(answer(200, page()));
  show("products=1&q=도자기&category=수업&minPrice=-5&maxPrice=30000&sort=hack");
  await screen.findByText("상품 1");
  const sent = new URL(load.mock.calls[0][0]);
  expect(sent.pathname).toBe("/sites/founder-a/catalog");
  expect(Object.fromEntries(sent.searchParams)).toEqual({
    q: "도자기", category: "수업", maxPrice: "30000", sort: "new", offset: "0",
  });
  expect(screen.getByLabelText<HTMLSelectElement>("분류").value).toBe("수업");
  expect(screen.getByRole("link", { name: /상품 1/ }).getAttribute("href")).toBe("/?site=founder-a&products=item_1");
});

it("공백이 이어진 분류도 저장된 값 그대로 보낸다", async () => {
  load.mockResolvedValue(answer(200, page({ categories: ["주말  수업"] })));
  show("products=1");
  await screen.findByText("상품 1");
  expect(screen.getByRole<HTMLOptionElement>("option", { name: /주말/ }).value).toBe("주말  수업");
});

it("값이 빈 상품 주소는 목록으로 연다", async () => {
  load.mockResolvedValue(answer(200, page()));
  show("products=");
  await screen.findByText("상품 1");
  expect(new URL(load.mock.calls[0][0]).pathname).toBe("/sites/founder-a/catalog");
});

it("결과가 없으면 조건을 지울 수 있고 상품이 없는 사이트와 구분한다", async () => {
  load.mockResolvedValue(answer(200, page({ items: [], total: 0 })));
  show("products=1&q=없음");
  await screen.findByText("조건에 맞는 상품이 없어요.");
  expect(screen.getByRole("link", { name: "조건 지우고 모두 보기" }).getAttribute("href")).toBe("/?site=founder-a&products=1");
  cleanup();
  show("products=1");
  await screen.findByText("아직 올라온 상품이 없어요.");
  expect(screen.queryByRole("link", { name: "조건 지우고 모두 보기" })).toBeNull();
});

it("더 보기가 실패하면 보던 상품을 두고 같은 곳부터 다시 읽는다", async () => {
  load.mockResolvedValueOnce(answer(200, page({ total: 2, next: 24 })))
    .mockResolvedValueOnce(answer(503))
    // 그사이 새 상품이 생겨 첫 상품이 한 번 더 왔다.
    .mockResolvedValueOnce(answer(200, page({ items: [item(1), item(2)], total: 3 })));
  show("products=1");
  fireEvent.click(await screen.findByRole("button", { name: "더 보기" }));
  fireEvent.click(await screen.findByRole("button", { name: "다시 불러오기" }));
  await screen.findByText("상품 2");
  expect(screen.getAllByText("상품 1")).toHaveLength(1);
  expect(load.mock.calls.slice(1).map(([url]) => new URL(url).searchParams.get("offset"))).toEqual(["24", "24"]);
});

it("숨긴 상품의 주소와 일시적인 실패를 구분한다", async () => {
  load.mockResolvedValueOnce(answer(404));
  show("products=item_1");
  await screen.findByText("지금은 볼 수 없는 상품이에요.");
  expect(screen.queryByRole("button", { name: "다시 불러오기" })).toBeNull();
  cleanup();
  load.mockResolvedValueOnce(answer(503)).mockResolvedValueOnce(answer(200, item(1)));
  show("products=item_1");
  fireEvent.click(await screen.findByRole("button", { name: "다시 불러오기" }));
  await screen.findByRole("heading", { name: "상품 1" });
});

it("보이는 상품이 있을 때만 메뉴에 나오고 상품 화면에서는 섹션 버튼을 숨긴다", () => {
  const site: PublicRoutes = {
    siteId: "founder-a",
    spec: { schemaVersion: 1, blocks: [], links: [{ id: "a", label: "문의하기", target: { kind: "feature", feature: "apply" } }] },
  };
  const menu = (over: object, products = false) =>
    <PageMenu site={{ ...site, ...over }} published={false} feature={vi.fn()} products={products} />;
  const { rerender } = render(menu({}));
  expect(screen.queryByRole("link", { name: "상품·서비스" })).toBeNull();
  rerender(menu({ catalog: true }));
  expect(screen.getByRole("link", { name: "상품·서비스" }).getAttribute("href")).toBe("/?site=founder-a&products=1");
  expect(screen.getByRole("button", { name: "문의하기" })).toBeTruthy();
  rerender(menu({ catalog: true }, true));
  expect(screen.queryByRole("button", { name: "문의하기" })).toBeNull();
  expect(screen.getByRole("link", { name: "상품·서비스" }).getAttribute("aria-current")).toBe("page");
});
