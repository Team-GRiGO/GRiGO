// @vitest-environment jsdom
import React, { createRef } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Booking } from "../../runtime-web/app/booking";

vi.mock("@grigo/renderer", async () => ({
  Apply: (await import("../../../packages/renderer/apply")).Apply,
  actionColors: () => ({}),
  when: () => "예약 시간",
  moment: () => "예약 시간",
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal");
});

beforeEach(() => {
  vi.stubGlobal("React", React);
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
    configurable: true,
    value(this: HTMLDialogElement) { this.setAttribute("open", ""); },
  });
});

it("응답 유실은 같은 키로 확인하고 취소된 예약이면 성공 표시 없이 새 키로 예약한다", async () => {
  const keys: string[] = [];
  const fetchMock = vi.fn(async (_url: string, options?: RequestInit) => {
    if (options?.method === "POST") {
      keys.push((options.headers as Record<string, string>)["Idempotency-Key"]);
      if (keys.length === 1) throw Error("response lost after booking");
      return Response.json({ status: keys.length === 2 ? "cancelled" : "confirmed" }, { status: 201 });
    }
    return Response.json(_url.endsWith("/bookings") ? { items: [] } : {
      open: true,
      sessions: [{ sessionId: "session", sessionVersion: "v1", title: "체험", left: 1,
        startsAt: "2099-01-02T01:00:00Z", endsAt: "2099-01-02T03:00:00Z", cancelUntil: "2099-01-01T01:00:00Z" }],
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  const { container } = render(<Booking api="/v1" site="site" asked={1} pop={createRef()} onLogin={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: /체험/ }));
  const form = container.querySelector("form")!;
  fireEvent.change(form.querySelector('[name="name"]')!, { target: { value: "방문자" } });
  fireEvent.change(form.querySelector('[name="phone"]')!, { target: { value: "01012345678" } });
  fireEvent.click(form.querySelector('[name="consent"]')!);
  fireEvent.submit(form);
  await screen.findByRole("alert");
  fireEvent.submit(form);
  await screen.findByText("이전 예약은 취소됐어요. 다시 예약하려면 내용을 확인하고 동의해 주세요.");
  expect(container.querySelector(".apply-done")).toBeNull();
  expect((form.querySelector('[name="consent"]') as HTMLInputElement).checked).toBe(false);
  expect(keys[1]).toBe(keys[0]);
  fireEvent.click(form.querySelector('[name="consent"]')!);
  fireEvent.submit(form);
  await waitFor(() => expect(container.querySelector(".apply-done b")?.textContent).toBe("예약했어요"));
  expect(keys[2]).not.toBe(keys[1]);
});

it("51번째 기록의 확정 예약도 확인해 같은 회차를 다시 고르지 못하게 한다", async () => {
  const fetchMock = vi.fn(async (url: string) => Response.json(
    url.includes("?before=") ? { items: [{ sessionId: "session", status: "confirmed" }], next: null }
      : url.endsWith("/bookings") ? {
        items: Array.from({ length: 50 }, () => ({ sessionId: "other", status: "cancelled" })), next: "older",
      } : { open: true, sessions: [{ sessionId: "session", title: "체험", left: 1 }] },
  ));
  vi.stubGlobal("fetch", fetchMock);
  render(<Booking api="/v1" site="site" asked={1} pop={createRef()} onLogin={() => {}} />);
  const button = await screen.findByRole<HTMLButtonElement>("button", { name: /체험/ });
  expect(button.disabled).toBe(true);
  expect(fetchMock).toHaveBeenCalledWith("/v1/sites/site/bookings?before=older", expect.objectContaining({ credentials: "include" }));
});

it.each([
  ["2000-01-01T00:00:00Z", "지금 예약하면 취소할 수 없어요."],
  ["2099-01-01T00:00:00Z", "예약 시간까지 취소할 수 있어요."],
])("예약 전 취소 조건 %s을 표시한다", async (cancelUntil, notice) => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(
    url.endsWith("/bookings") ? { items: [], next: null }
      : { open: true, sessions: [{ sessionId: "session", title: "체험", left: 1, cancelUntil }] },
  )));
  render(<Booking api="/v1" site="site" asked={1} pop={createRef()} onLogin={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: /체험/ }));
  expect(await screen.findByText(`예약 시간 · ${notice}`)).toBeTruthy();
});
