// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Catalog } from "../../runtime-web/app/catalog";
import { keepPlace, placeToReturn, readCart } from "../../runtime-web/app/orders";

// 서로 다른 업종의 상품이 같은 구조를 쓴다.
const CUP = "item_" + "a".repeat(32), CUT = "item_" + "b".repeat(32), CART = "grigo-cart-founder-a";
const item = (itemId: string, name: string, price: number) => ({ itemId, name, price, description: "", category: null, image: null });
const order = (over = {}) => ({
  orderId: "o1", orderedAt: "2027-01-02T01:00:00Z", // 기기 시계가 서버보다 빨라도 서버가 알려준 상태를 따른다.
  expiresAt: "2020-01-01T00:30:00Z",
  status: "waiting", cancelledAt: null, items: [{ itemId: CUP, name: "컵", price: 22000, quantity: 2 }],
  total: 44000, name: "김방문", phone: "010-1234-5678", ...over,
});
const answer = (status: number, body: unknown = {}) =>
  ({ ok: status < 300, status, json: async () => body, clone() { return this; } });
type Answer = ReturnType<typeof answer>;
// 시험마다 바꾸는 서버의 대답
let server: Record<string, (init?: RequestInit) => Answer | Promise<Answer>>;
const sent: { path: string; init?: RequestInit }[] = [];
const go = vi.fn();
const show = (view: string, login = true) => {
  history.replaceState(null, "", "/?site=founder-a&products=" + view);
  return render(<Catalog api="http://api" site="founder-a" photo={(id) => id} login={login} onLogin={go} />);
};
const fill = (...kept: [string, number][]) =>
  localStorage.setItem(CART, JSON.stringify(kept.map(([itemId, quantity]) => ({ itemId, quantity }))));
beforeEach(() => {
  vi.stubGlobal("React", React);
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  localStorage.clear();
  sessionStorage.clear();
  sent.length = 0;
  go.mockReset();
  server = {
    "GET /ordering": () => answer(200, { open: true, items: [{ itemId: CUP, left: 3 }, { itemId: CUT, left: 1 }] }),
    ["GET /catalog/" + CUP]: () => answer(200, item(CUP, "컵", 22000)),
    ["GET /catalog/" + CUT]: () => answer(200, item(CUT, "커트", 25000)),
    "GET /orders": () => answer(200, { items: [], next: null }),
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const path = new URL(url).pathname.replace("/sites/founder-a", "");
    sent.push({ path, init });
    return server[(init?.method ?? "GET") + " " + path]?.(init) ?? answer(404);
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("상품을 담으면 수량이 더해지고 남은 수량을 넘지 않는다", async () => {
  show(CUP);
  fireEvent.change(await screen.findByLabelText("수량"), { target: { value: "2" } });
  const add = screen.getByRole("button", { name: "장바구니에 담기" });
  fireEvent.click(add);
  expect(readCart("founder-a")).toEqual([{ itemId: CUP, quantity: 2 }]);
  expect(screen.getByRole("link", { name: "장바구니 1" }).getAttribute("href")).toBe("/?site=founder-a&products=cart");
  fireEvent.click(add);
  expect(screen.getByText(/이미 2개 담았어요. 모두 3개까지/)).toBeTruthy();
  expect(readCart("founder-a")).toEqual([{ itemId: CUP, quantity: 2 }]);
});

it.each([
  ["품절", { open: true, items: [{ itemId: CUP, left: 0 }] }, "품절됐어요."],
  ["팔지 않는 상품", { open: true, items: [] }, ""],
  ["주문을 받지 않음", { open: false, items: [] }, ""],
])("담을 수 없으면 버튼이 없다 (%s)", async (_, ordering, text) => {
  server["GET /ordering"] = () => answer(200, ordering);
  show(CUP);
  await screen.findByRole("heading", { name: "컵" });
  await waitFor(() => expect(sent.some((s) => s.path === "/ordering")).toBe(true));
  if (text) await screen.findByText(text);
  expect(screen.queryByRole("button", { name: "장바구니에 담기" })).toBeNull();
});

it("로그인을 받지 않는 사이트는 주문을 묻지 않는다", async () => {
  show(CUP, false);
  await screen.findByRole("heading", { name: "컵" });
  expect(sent.map((s) => s.path)).toEqual(["/catalog/" + CUP]);
});

it("망가진 장바구니는 비어 있는 것으로 본다", async () => {
  localStorage.setItem(CART, '[{"itemId":"../x","quantity":1},{"itemId":"' + CUP + '","quantity":1.5},null]');
  expect(readCart("founder-a")).toEqual([]);
  localStorage.setItem(CART, "{");
  show("cart");
  await screen.findByText("장바구니가 비어 있어요.");
});

it("살 수 없거나 모자란 상품이 있으면 고칠 때까지 주문할 수 없다", async () => {
  const gone = "item_" + "c".repeat(32);
  fill([CUP, 5], [CUT, 1], [gone, 1]);
  show("cart");
  await screen.findByText("3개만 남았어요. 수량을 줄여 주세요.");
  await screen.findByText("지금은 살 수 없는 상품이에요. 빼고 주문해 주세요.");
  const buy = screen.getByRole<HTMLButtonElement>("button", { name: "주문하기" });
  expect(buy.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("컵 수량"), { target: { value: "2" } });
  fireEvent.click(screen.getByRole("button", { name: "볼 수 없는 상품 빼기" }));
  expect(buy.disabled).toBe(false);
  expect(screen.getByText("69,000원")).toBeTruthy();
  expect(readCart("founder-a")).toEqual([{ itemId: CUP, quantity: 2 }, { itemId: CUT, quantity: 1 }]);
});

it("수량을 바꾸거나 빼도 다른 탭에서 담은 상품은 남는다", async () => {
  fill([CUP, 1]);
  show("cart");
  const quantity = await screen.findByLabelText("컵 수량");
  fill([CUP, 1], [CUT, 1]);
  fireEvent.change(quantity, { target: { value: "2" } });
  expect(readCart("founder-a")).toEqual([{ itemId: CUP, quantity: 2 }, { itemId: CUT, quantity: 1 }]);
  fireEvent.click(screen.getByRole("button", { name: "컵 빼기" }));
  expect(readCart("founder-a")).toEqual([{ itemId: CUT, quantity: 1 }]);
});

it("주문하는 사이 상품이 사라지면 무료로 보이지 않고 까닭을 다시 알린다", async () => {
  fill([CUP, 1]);
  server["GET /orders"] = () => answer(200, { items: [order({ status: "expired" })], next: null });
  // 서버처럼 가격이 없는 요청은 422로 거절한다.
  server["POST /orders"] = (init) => JSON.parse(init!.body as string).items[0].price === undefined
    ? answer(422, { detail: [] }) : answer(409, { detail: "ITEM_UNAVAILABLE" });
  show("cart");
  fireEvent.click(await screen.findByRole("button", { name: "주문하기" }));
  delete server["GET /catalog/" + CUP];
  const agree = () => fireEvent.click(screen.getByLabelText("개인정보 수집·이용에 동의해요"));
  agree();
  fireEvent.click(screen.getByRole("button", { name: "22,000원 주문하기", hidden: true }));
  await screen.findByText(/살 수 없는 상품이 있어요/);
  await screen.findByText("볼 수 없는 상품");
  expect(screen.queryByText(/무료 주문하기/)).toBeNull();
  agree();
  fireEvent.click(document.querySelector(".apply-send")!);
  await waitFor(() => expect(sent.filter((s) => s.init?.method === "POST")).toHaveLength(2));
  await screen.findByText(/살 수 없는 상품이 있어요/);
});

it("로그인하지 않았으면 로그인을 먼저 연다", async () => {
  fill([CUP, 1]);
  server["GET /orders"] = () => answer(401);
  show("cart");
  fireEvent.click(await screen.findByRole("button", { name: "로그인하고 주문하기" }));
  expect(go).toHaveBeenCalledOnce();
});

it("응답이 끊겨 다시 보내면 같은 번호를 쓰고, 가격이 바뀌면 새 가격을 보여주고 새 번호를 쓴다", async () => {
  fill([CUP, 2]);
  server["GET /orders"] = () => answer(200, { items: [order({ status: "cancelled" })], next: null });
  const posts = () => sent.filter((s) => s.init?.method === "POST");
  const key = (n: number) => (posts()[n].init!.headers as Record<string, string>)["Idempotency-Key"];
  show("cart");
  fireEvent.click(await screen.findByRole("button", { name: "주문하기" }));
  // 지난 주문의 연락처가 채워져 있다.
  expect(screen.getByLabelText<HTMLInputElement>("이름").value).toBe("김방문");
  const send = async (label: string) => {
    fireEvent.click(screen.getByLabelText("개인정보 수집·이용에 동의해요"));
    fireEvent.click(screen.getByRole("button", { name: label, hidden: true }));
  };
  server["POST /orders"] = () => Promise.reject(Error("끊김"));
  await send("44,000원 주문하기");
  await screen.findByText(/주문을 보내지 못했어요/);
  server["POST /orders"] = () => answer(409, { detail: "PRICE_CHANGED" });
  server["GET /catalog/" + CUP] = () => answer(200, item(CUP, "컵", 23000));
  fireEvent.click(screen.getByRole("button", { name: "44,000원 주문하기", hidden: true }));
  await screen.findByText(/가격이 바뀌었어요/);
  expect(key(0)).toBe(key(1));
  await screen.findByRole("button", { name: "46,000원 주문하기", hidden: true });
  await send("46,000원 주문하기");
  await waitFor(() => expect(posts()).toHaveLength(3));
  expect(key(2)).not.toBe(key(1));
  expect(JSON.parse(posts()[2].init!.body as string)).toEqual({
    items: [{ itemId: CUP, quantity: 2, price: 23000 }],
    answers: { name: "김방문", phone: "010-1234-5678" }, consent: true,
  });
  expect(readCart("founder-a")).toHaveLength(1);
});

it("주문한 수량만 장바구니에서 빼고, 그사이 다른 탭에서 더 담은 것은 남긴다", async () => {
  fill([CUP, 1]);
  server["GET /orders"] = () => answer(200, { items: [order({ status: "expired" })], next: null });
  show("cart");
  fireEvent.click(await screen.findByRole("button", { name: "주문하기" }));
  fireEvent.click(screen.getByLabelText("개인정보 수집·이용에 동의해요"));
  const send = () => fireEvent.click(screen.getByRole("button", { name: "22,000원 주문하기", hidden: true }));
  // 첫 응답은 끊기고, 다시 보내기 전에 다른 탭에서 같은 상품과 다른 상품을 더 담는다.
  server["POST /orders"] = () => {
    fill([CUP, 3], [CUT, 1]);
    return Promise.reject(Error("끊김"));
  };
  send();
  await screen.findByText(/주문을 보내지 못했어요/);
  expect(readCart("founder-a")).toHaveLength(2);
  server["POST /orders"] = () => answer(201, order());
  send();
  await screen.findByText("주문했어요");
  const keys = sent.filter((s) => s.init?.method === "POST")
    .map((s) => (s.init!.headers as Record<string, string>)["Idempotency-Key"]);
  expect(keys[0]).toBe(keys[1]);
  expect(readCart("founder-a")).toEqual([{ itemId: CUP, quantity: 2 }, { itemId: CUT, quantity: 1 }]);
});

it("주문하는 사이 로그인이 끝나도 창과 적은 내용이 남는다", async () => {
  fill([CUP, 1]);
  show("cart");
  fireEvent.click(await screen.findByRole("button", { name: "주문하기" }));
  fireEvent.change(screen.getByLabelText("이름"), { target: { value: "박손님" } });
  fireEvent.change(screen.getByLabelText("연락처"), { target: { value: "010-0000-0000" } });
  fireEvent.click(screen.getByLabelText("개인정보 수집·이용에 동의해요"));
  server["GET /orders"] = server["POST /orders"] = () => answer(401);
  fireEvent.click(screen.getByRole("button", { name: "22,000원 주문하기", hidden: true }));
  await screen.findByText(/로그인이 끝났어요/);
  await screen.findByRole("button", { name: "로그인하고 주문하기" });
  expect(screen.getByLabelText<HTMLInputElement>("이름").value).toBe("박손님");
});

it("주문했다는 안내는 새로고침하면 다시 나오지 않는다", async () => {
  show("orders&placed=1");
  await screen.findByText("아직 주문이 없어요.");
  expect(screen.getByText("주문했어요.")).toBeTruthy();
  expect(location.search).toBe("?site=founder-a&products=orders");
});

it("내 주문은 상태를 구분하고, 취소 응답이 끊기면 다시 누를 수 있다", async () => {
  server["GET /orders"] = () => answer(200, { next: null, items: [
    order(), order({ orderId: "o2", status: "expired" }), order({ orderId: "o3", status: "cancelled" }),
  ] });
  show("orders");
  await screen.findByText(/결제를 기다리고 있어요/);
  screen.getByText("결제 시간이 지나 취소됐어요");
  screen.getByText("취소했어요");
  const ask = () => fireEvent.click(screen.getByRole("button", { name: /주문 취소$/ }));
  server["POST /orders/o1/cancel"] = () => Promise.reject(Error("끊김"));
  ask();
  fireEvent.click(screen.getByRole("button", { name: "취소하기" }));
  await screen.findByText(/취소됐는지 확인하지 못했어요/);
  expect(document.activeElement).toBe(screen.getByRole("button", { name: /주문 취소$/ }));
  server["POST /orders/o1/cancel"] = () => answer(200, order({ status: "cancelled" }));
  ask();
  fireEvent.click(screen.getByRole("button", { name: "취소하기" }));
  await screen.findByText("주문을 취소했어요.");
  expect(screen.queryByRole("button", { name: /주문 취소$/ })).toBeNull();
});

it("로그인하고 홈으로 오면 보던 상품 화면으로 한 번만 돌아간다", () => {
  const at = (search: string) => history.replaceState(null, "", "/" + search);
  const leave = () => { at("?site=founder-a&products=cart"); keepPlace(); };
  leave();
  at("?site=founder-a");
  expect(placeToReturn("founder-a")).toBe("/?site=founder-a&products=cart");
  expect(placeToReturn("founder-a")).toBe("");
  for (const here of ["?site=founder-a&denied=1", "?site=founder-a&loginError=1", "?site=founder-a&products=1"]) {
    leave();
    at(here);
    expect(placeToReturn("founder-a")).toBe("");
  }
  leave();
  at("?site=founder-b");
  expect(placeToReturn("founder-b")).toBe("");
});
