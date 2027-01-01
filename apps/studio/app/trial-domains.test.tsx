// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TrialDomains } from "./trial-domains";

vi.mock("./api", () => ({ control: () => "http://127.0.0.1:8123" }));

const quote = {
  requestId: "request-1",
  domain: "atelier.test",
  siteId: "founder-a",
  provider: "google",
  amount: 27000,
  renewal: 15000,
  years: 2,
  validUntil: Math.floor(Date.now() / 1000) + 600,
  status: "quoted",
};
const base = "http://127.0.0.1:8123/v1/sites/founder-a/trial-domains";
const response = (data: unknown, status = 200) => ({ ok: status < 400, status, json: async () => data });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps the monthly address separate and checks a missing reply by the original ID", async () => {
  const mock = vi.fn()
    .mockResolvedValueOnce(response([]))
    .mockResolvedValueOnce(response(quote, 201))
    .mockResolvedValueOnce(response({ detail: "RECEIPT_UNKNOWN" }, 504))
    .mockResolvedValueOnce(response({ ...quote, status: "registered" }));
  vi.stubGlobal("fetch", mock);
  render(<TrialDomains siteId="founder-a" />);
  await screen.findByText(/월 요금 미확정/);
  fireEvent.change(await screen.findByRole("textbox", { name: "시험 도메인" }), { target: { value: "atelier.test" } });
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "2" } });
  fireEvent.click(screen.getByRole("button", { name: "비용 확인" }));
  await screen.findByText(/등록 원가 27,000원/);
  const submit = screen.getByRole("button", { name: "시험 등록 신청" }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  fireEvent.click(screen.getByRole("checkbox", { name: /계정 명의/ }));
  expect(submit.disabled).toBe(true);
  fireEvent.click(screen.getByRole("checkbox", { name: /기간과 금액/ }));
  fireEvent.click(screen.getByRole("checkbox", { name: /응답이 끊기는/ }));
  fireEvent.click(submit);
  fireEvent.click(submit);
  await screen.findByText(/등록 결과 확인 필요/);
  expect(screen.queryByRole("button", { name: "시험 등록 신청" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "등록 결과 다시 확인" }));
  await screen.findByText(/시험 등록 완료/);
  expect(mock.mock.calls.map(([url]) => url)).toEqual([
    base, base + "/quotes", base + "/request-1/register", base + "/request-1/check"
  ]);
  expect(mock.mock.calls[2][1].headers["Idempotency-Key"]).toBe("request-1");
  expect(JSON.parse(mock.mock.calls[2][1].body)).toEqual({
    domain: "atelier.test", years: 2, amount: 27000, renewal: 15000,
    ownerConfirmed: true, approved: true, loseResponse: true,
  });
});

it("restores an unresolved order after a reload without placing another one", async () => {
  const mock = vi.fn().mockResolvedValueOnce(response([{ ...quote, status: "checking" }]))
    .mockResolvedValueOnce(response({ ...quote, status: "review" }));
  vi.stubGlobal("fetch", mock);
  render(<TrialDomains siteId="founder-a" />);
  fireEvent.click(await screen.findByRole("button", { name: "등록 결과 다시 확인" }));
  await screen.findByText(/등록 정보 불일치/);
  expect(mock.mock.calls[1][0]).toBe(base + "/request-1/check");
  expect(mock).toHaveBeenCalledTimes(2);
});
