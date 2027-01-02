// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TrialHosting } from "./trial-hosting";

vi.mock("@grigo/renderer", () => ({ offline: false }));
vi.mock("./api", () => ({ control: () => process.env.NEXT_PUBLIC_CONTROL_API }));

const api = "http://127.0.0.1:8123";
const base = api + "/v1/sites/founder-a/trial-hosting";
const day = 86_400;
const shared = {
  mode: "trial", state: "shared", version: 0, now: 10, dataId: "sample_one", provisionCount: 0,
  host: null, feature: null, monthlyCost: 0, currency: "KRW", serverId: null, dbAccess: false,
  dbRole: null, reclaimAt: null, quote: null,
};
const quote = {
  requestId: "request-one", slug: "small-shop", host: "small-shop.hosting.test", feature: "booking",
  monthlyCost: 12000, currency: "KRW", validUntil: shared.now + 600,
};
const active = {
  ...shared, state: "active", version: 2, serverId: "trial_one", host: quote.host,
  feature: quote.feature, monthlyCost: quote.monthlyCost, dbAccess: true, dbRole: "role_one", provisionCount: 1,
};
const paused = { ...active, state: "paused", version: 3, reclaimAt: active.now + 7 * day };
const reclaimed = {
  ...paused, state: "reclaimed", version: 4, now: paused.reclaimAt, monthlyCost: 0,
  serverId: null, dbAccess: false, reclaimAt: null,
};
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
const click = (name: string) => fireEvent.click(button(name));
const mount = () => render(<TrialHosting siteId="founder-a" />);
const failed = (detail: string, status = 409) => Response.json({ detail }, { status });

function replies(...data: object[]) {
  const fetcher = vi.fn();
  for (const value of data) fetcher.mockResolvedValueOnce(value instanceof Response ? value : Response.json(value));
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_TRIAL_HOSTING", "1");
  vi.stubEnv("NEXT_PUBLIC_AUTH_MODE", "mock");
  vi.stubEnv("NEXT_PUBLIC_FOUNDER_AUTH_MODE", "mock");
  vi.stubEnv("NEXT_PUBLIC_CONTROL_API", api);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

it.each([
  ["NEXT_PUBLIC_TRIAL_HOSTING", ""], ["NEXT_PUBLIC_AUTH_MODE", "oauth"],
  ["NEXT_PUBLIC_FOUNDER_AUTH_MODE", ""], ["NEXT_PUBLIC_CONTROL_API", "https://public.invalid"],
])("%s 조건이 맞지 않으면 연습 UI와 요청이 모두 없다", (name, value) => {
  vi.stubEnv(name, value);
  const fetcher = replies();
  expect(mount().container.childElementCount).toBe(0);
  expect(fetcher).not.toHaveBeenCalled();
});

it("주소와 비용을 확인하고 같은 승인을 세 번 보내도 한 세트만 준비한다", async () => {
  const fetcher = replies(shared, { ...shared, version: 1, quote }, active, active, active, active);
  mount();
  fireEvent.change(await screen.findByRole("textbox", { name: "시험 주소 이름" }), { target: { value: "Small-Shop" } });
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "booking" } });
  click("시험 비용 확인");
  await screen.findByText("예약 받기 · 월 12,000원");
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(fetcher.mock.calls[1][0]).toBe(base + "/quotes");
  expect(JSON.parse(fetcher.mock.calls[1][1].body)).toEqual({ version: 0, slug: quote.slug, feature: "booking" });
  expect(button("시험 승인하기").disabled).toBe(true);
  fireEvent.click(screen.getByLabelText(/월 비용을 확인/));
  fireEvent.click(screen.getByLabelText(/3번 보내/));
  click("시험 승인하기");
  await screen.findByText(/1세트만 늘었어요/);
  expect(screen.getByText("1세트")).toBeTruthy();
  for (const [url, init] of fetcher.mock.calls.slice(2)) {
    expect(url).toBe(base + "/request-one/approve");
    expect(init.headers["Idempotency-Key"]).toBe(quote.requestId);
    expect(JSON.parse(init.body)).toEqual({
      approved: true, ownerConfirmed: true, slug: quote.slug, feature: quote.feature, monthlyCost: 12000,
    });
  }
  expect(fetcher).toHaveBeenCalledTimes(5);
  click("시험 주소 연결 확인");
  await screen.findByText(/기능에 연결돼 있어요/);
  expect(fetcher.mock.calls[5][0]).toBe(base + "/route?host=" + quote.host);
  expect(screen.queryByRole("link")).toBeNull();
});

it("6일 뒤에는 그대로 재개하고 7일 뒤에는 주소·자료를 보존한 채 재승인한다", async () => {
  const pausedAgain = { ...paused, version: 6, now: active.now + 6 * day, reclaimAt: active.now + 13 * day };
  const gone = { ...reclaimed, now: pausedAgain.reclaimAt, version: 7 };
  const fetcher = replies(active, paused, { ...paused, version: 4, now: active.now + 6 * day },
    { ...active, version: 5 }, pausedAgain, gone, failed("ROUTE_NOT_FOUND", 404),
    { ...gone, version: 8, quote: { ...quote, requestId: "new", validUntil: gone.now + 600 } },
    { ...active, serverId: "trial_two", provisionCount: 2, version: 9 });
  mount();
  await screen.findByText("전용 사용 중");
  click("연습 공개 내리기");
  await screen.findByText("서버 회수까지 7일");
  click("6일 경과");
  await screen.findByText("서버 회수까지 1일");
  click("공개 재개");
  await screen.findByText("전용 사용 중");
  expect(screen.getByText("trial_one")).toBeTruthy();
  expect(screen.getByText("1세트")).toBeTruthy();
  click("연습 공개 내리기");
  await screen.findByText("서버 회수까지 7일");
  click("7일 경과");
  await screen.findByText("보존 · 접근 중지");
  expect(screen.queryByText("trial_one")).toBeNull();
  expect(screen.getByText("월 0원")).toBeTruthy();
  expect(screen.getByText("sample_one")).toBeTruthy();
  expect(screen.getByText(quote.host)).toBeTruthy();
  click("시험 주소 연결 확인");
  await screen.findByText(/방문자 연결은 꺼져/);
  click("재개 비용 확인");
  await screen.findByText("예약 받기 · 월 12,000원");
  expect(button("다시 승인하기").disabled).toBe(true);
  fireEvent.click(screen.getByLabelText(/월 비용을 확인/));
  click("다시 승인하기");
  await screen.findByText("trial_two");
  expect(screen.getByText("sample_one")).toBeTruthy();
  expect(screen.getByText("2세트")).toBeTruthy();
  expect(fetcher.mock.calls.map(([url]) => url.slice(base.length))).toEqual([
    "", "/unpublish", "/advance", "/resume", "/unpublish", "/advance",
    "/route?host=" + quote.host, "/resume", "/new/approve",
  ]);
  expect(JSON.parse(fetcher.mock.calls[2][1].body)).toEqual({ version: 3, days: 6 });
  expect(JSON.parse(fetcher.mock.calls[5][1].body)).toEqual({ version: 6, days: 7 });
});

it("가상 시각으로 만료를 판단하고, 승인 응답을 잃으면 재전송 전에 상태를 읽는다", async () => {
  const fetcher = replies({ ...shared, now: quote.validUntil, quote }, { ...shared, quote });
  fetcher.mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce(Response.json(active));
  mount();
  await screen.findByDisplayValue(quote.slug);
  expect(screen.queryByText("시험 승인하기")).toBeNull();
  click("시험 비용 확인");
  fireEvent.click(await screen.findByLabelText(/월 비용을 확인/));
  click("시험 승인하기");
  await screen.findByRole("alert");
  expect(screen.queryByText("시험 승인하기")).toBeNull();
  click("상태 다시 확인");
  await waitFor(() => expect(screen.getByText("전용 사용 중")).toBeTruthy());
  expect(fetcher.mock.calls.map(([, init]) => init.method)).toEqual(["GET", "POST", "POST", "GET"]);
});

it("모의 주소가 아닌 응답은 노출하지 않고 승인도 막는다", async () => {
  const fetcher = replies({ ...shared, quote: { ...quote, host: "public.invalid" } });
  mount();
  await screen.findByRole("alert");
  expect(screen.queryByText("public.invalid")).toBeNull();
  expect(screen.queryByText("시험 승인하기")).toBeNull();
  expect(fetcher).toHaveBeenCalledOnce();
});
