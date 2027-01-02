// @vitest-environment jsdom
import React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Ordering } from "./ordering";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const reply = (body: unknown, status = 200) => Response.json(body, { status });
const open = () => fireEvent.click(screen.getByText("주문 설정과 재고 보기"));

it("사이트 전환 후 이전 상품과 입력값을 제거하고 늦은 응답도 무시한다", async () => {
  let late: ((response: Response) => void) | undefined;
  const fetcher = vi.fn(async (url: string) => {
    const old = url.includes("founder-a/");
    if (url.endsWith("/ordering")) return reply({ open: old });
    if (url.endsWith("/stock")) return reply([{ itemId: "one", left: old ? 7 : 2 }]);
    if (old && fetcher.mock.calls.length > 3) {
      return new Promise<Response>(resolve => { late = resolve; });
    }
    return reply([{ itemId: "one", name: old ? "꽃" : "사진", visible: true }]);
  });
  vi.stubGlobal("fetch", fetcher);
  const view = render(<Ordering siteId="founder-a" />);
  open();
  const field = await screen.findByLabelText("꽃 판매 가능 수량");
  fireEvent.change(field, { target: { value: "19" } });
  fireEvent.click(screen.getByText("다시 조회"));
  await waitFor(() => expect(late).toBeDefined());
  view.rerender(<Ordering siteId="founder-b" />);
  expect(screen.queryByText("꽃")).toBeNull();
  open();
  expect((await screen.findByLabelText("사진 판매 가능 수량") as HTMLInputElement).value).toBe("2");
  await act(async () => late!(reply([{ itemId: "one", name: "꽃", visible: true }])));
  expect(screen.queryByText("꽃")).toBeNull();
  expect(screen.getByText("주문 접수가 꺼져 있어요.")).toBeTruthy();
});

it("재고 충돌 시 최신 수량을 다시 읽고 이전 수량을 덮어쓰지 않는다", async () => {
  let left = 5;
  const fetcher = vi.fn(async (url: string, init: RequestInit) => {
    if (init.method === "POST") {
      expect(JSON.parse(String(init.body))).toEqual({ left: 8, was: 5 });
      left = 4;
      return reply({ detail: "STOCK_CHANGED" }, 409);
    }
    if (url.endsWith("/ordering")) return reply({ open: true });
    if (url.endsWith("/stock")) return reply([{ itemId: "one", left }]);
    return reply([{ itemId: "one", name: "꽃", visible: true }]);
  });
  vi.stubGlobal("fetch", fetcher);
  render(<Ordering siteId="founder-a" />);
  open();
  fireEvent.change(await screen.findByLabelText("꽃 판매 가능 수량"), { target: { value: "8" } });
  fireEvent.click(screen.getByText("재고 저장"));
  await screen.findByText("남은 수량 4개");
  expect(screen.getByRole("alert").textContent).toContain("재고가 바뀌었어요");
  expect(fetcher.mock.calls.filter(([, init]) => init.method === "POST")).toHaveLength(1);
});

it("응답 유실 후 같은 요청 키로 재시도하고 서버 상태를 다시 확인한다", async () => {
  const keys: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    if (init.method === "POST") {
      keys.push(new Headers(init.headers).get("Idempotency-Key")!);
      if (keys.length === 1) throw new TypeError("lost");
      return reply({ open: true });
    }
    return reply(url.endsWith("/ordering") ? { open: keys.length > 0 } : []);
  }));
  render(<Ordering siteId="founder-a" />);
  open();
  fireEvent.click(await screen.findByText("주문 접수 켜기"));
  fireEvent.click(await screen.findByText("같은 요청 다시 보내기"));
  await screen.findByText("주문을 받고 있어요.");
  expect(keys).toHaveLength(2);
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
});

it.each(["lost", "busy"])("재고 저장 실패(%s) 후 수량을 다시 읽고 이전 요청을 재전송하지 않는다", async failure => {
  let left = 5;
  let writes = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    if (init.method === "POST") {
      writes++;
      if (failure === "busy") return reply({ detail: "DATABASE_BUSY" }, 503);
      // 저장 직후 주문이 들어와 이전과 같은 판매 가능 수량이 됐다.
      left = 8 - 3;
      throw new TypeError("lost");
    }
    if (url.endsWith("/ordering")) return reply({ open: true });
    if (url.endsWith("/stock")) return reply([{ itemId: "one", left }]);
    return reply([{ itemId: "one", name: "꽃", visible: true }]);
  }));
  render(<Ordering siteId="founder-a" />);
  open();
  fireEvent.change(await screen.findByLabelText("꽃 판매 가능 수량"), { target: { value: "8" } });
  fireEvent.click(screen.getByText("재고 저장"));
  expect((await screen.findByRole("alert")).textContent).toContain("재고 저장 결과");
  expect(screen.queryByText("같은 요청 다시 보내기")).toBeNull();
  expect(screen.getByText("남은 수량 5개")).toBeTruthy();
  expect(writes).toBe(1);
});
