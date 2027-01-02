// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TrialPayments } from "./trial-payments";

vi.mock("./api", () => ({
  control: () => "http://127.0.0.1:8000",
  addressOf: () => "http://127.0.0.1:3001/?site=founder-a",
}));

const base = "http://127.0.0.1:8000/v1/sites/founder-a/trial-payments";
const oid = "1".repeat(32);
const newer = "2".repeat(32);
const first = {
  orderId: oid,
  merchant: "test-1",
  amount: 24000,
  refunded: 0,
  label: "시험 상품",
  quantity: 2,
  state: "UNKNOWN",
};
const paid = { ...first, state: "PAID" };
const detail = base + "?orderId=" + oid;
function page(orders: object[], nextCursor: string | null = null) {
  return Response.json({
    connection: { enabled: true, merchant: "test-2" },
    orders,
    nextCursor,
  });
}
function click(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}
function open(fetcher: ReturnType<typeof vi.fn>) {
  vi.stubGlobal("fetch", fetcher);
  render(<TrialPayments site="founder-a" />);
  click("시험 결제 거래 확인");
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("과거 주문을 재조회하고 원래 가맹점으로 환불한 뒤 읽던 목록으로 돌아간다", async () => {
  const fetcher = vi.fn();
  const cancelled = { ...paid, state: "CANCELLED", refunded: 24000 };
  fetcher
    .mockResolvedValueOnce(page([{ ...paid, orderId: newer }], newer))
    .mockResolvedValueOnce(page([first]))
    .mockResolvedValueOnce(Response.json(paid))
    .mockResolvedValueOnce(page([paid]))
    .mockResolvedValueOnce(Response.json(cancelled))
    .mockResolvedValueOnce(page([cancelled]))
    .mockResolvedValueOnce(page([cancelled]))
    .mockResolvedValueOnce(page([{ ...paid, orderId: newer }], newer));
  open(fetcher);
  await screen.findByText("1쪽");
  click("다음 목록");
  await screen.findByText(/확인 필요 · 시험 상품/);
  expect(screen.getByText("주문번호 " + oid + " · 가맹점 1")).toBeTruthy();
  click("원거래 조회");
  await screen.findByText(/승인 완료 · 시험 상품/);
  click("전액 취소");
  await screen.findByText(/전액 취소 · 시험 상품/);
  expect(screen.getByText(/잔액 0원/)).toBeTruthy();
  click("거래 목록으로");
  await screen.findByText("2쪽");
  click("이전 목록");
  await screen.findByText("1쪽");
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
    base + "?limit=10",
    base + "?limit=10&before=" + newer,
    base + "/" + oid + "/reconcile",
    detail,
    base + "/" + oid + "/refund",
    detail,
    base + "?limit=10&before=" + newer,
    base + "?limit=10",
  ]);
  const refund = fetcher.mock.calls[4][1];
  expect(refund.headers["Idempotency-Key"]).toBeTruthy();
  expect(JSON.parse(refund.body)).toEqual({
    amount: 24000,
    expectedRefunded: 0,
    lostResponse: false,
  });
});

it("확인 필요 목록에서 조회 응답과 상세 읽기를 잃어도 다시 불러오기는 그 주문만 읽는다", async () => {
  const fetcher = vi.fn();
  fetcher
    .mockResolvedValueOnce(page([]))
    .mockResolvedValueOnce(page([first]))
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce(Response.json({}, { status: 503 }))
    .mockResolvedValueOnce(page([paid]))
    .mockResolvedValueOnce(page([]));
  open(fetcher);
  await screen.findByText("아직 시험 주문이 없어요.");
  click("확인 필요만 보기");
  await screen.findByText(/확인 필요 · 시험 상품/);
  click("원거래 조회");
  await screen.findByText(/거래를 불러오지 못했어요/);
  expect(screen.queryByRole("article")).toBeNull();
  click("다시 불러오기");
  await screen.findByText(/승인 완료 · 시험 상품/);
  click("거래 목록으로");
  await screen.findByText("확인이 필요한 거래가 없어요.");
  expect(fetcher.mock.calls.map(([url, init]) => [url, init.method])).toEqual([
    [base + "?limit=10", "GET"],
    [base + "?limit=10&unknownOnly=true", "GET"],
    [base + "/" + oid + "/reconcile", "POST"],
    [detail, "GET"],
    [detail, "GET"],
    [base + "?limit=10&unknownOnly=true", "GET"],
  ]);
});
