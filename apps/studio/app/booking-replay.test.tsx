// @vitest-environment jsdom
import React, { createRef } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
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

it("응답 유실은 같은 키로 확인하고 취소된 예약이면 성공 표시 없이 새 키로 예약한다", async () => {
  vi.stubGlobal("React", React);
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
    configurable: true,
    value(this: HTMLDialogElement) { this.setAttribute("open", ""); },
  });
  const keys: string[] = [];
  const fetchMock = vi.fn(async (_url: string, options?: RequestInit) => {
    if (options?.method === "POST") {
      keys.push((options.headers as Record<string, string>)["Idempotency-Key"]);
      if (keys.length === 1) throw Error("response lost after booking");
      return Response.json({ status: keys.length === 2 ? "cancelled" : "confirmed" }, { status: 201 });
    }
    return Response.json(_url.endsWith("/bookings") ? { items: [] } : {
      open: true,
      sessions: [{ sessionId: "session", sessionVersion: "v1", title: "체험", left: 1 }],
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
