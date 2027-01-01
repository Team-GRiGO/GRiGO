// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SupportRequests } from "./support-requests";

vi.mock("./api", () => ({ control: () => "https://control.example" }));

const url = "https://control.example/v1/support/requests";
const saved = {
  id: "request",
  message: "게시 상태를 확인해 주세요.",
  replies: [],
  status: "open",
  createdAt: "2026-12-31T00:00:00Z",
};

function response(data: unknown) {
  return { ok: true, json: async () => data };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("명시 접수만 보내고 중복 클릭과 응답 유실 뒤 재시도를 처리한다", async () => {
  let finish!: (value: unknown) => void;
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(response([]))
    .mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }))
    .mockResolvedValueOnce(response(saved));
  vi.stubGlobal("fetch", fetchMock);
  const randomUUID = vi.fn(() => "10000000-0000-4000-8000-000000000000");
  vi.stubGlobal("crypto", { randomUUID });
  render(<SupportRequests />);

  await screen.findByText("접수한 지원 요청이 없어요.");
  expect(fetchMock).toHaveBeenCalledWith(url, expect.objectContaining({ credentials: "include" }));
  const field = screen.getByRole("textbox", { name: "문의 내용" });
  fireEvent.change(field, { target: { value: saved.message } });
  expect(fetchMock).toHaveBeenCalledTimes(1);
  const submit = screen.getByRole("button", { name: "문의 접수하기" });
  fireEvent.click(submit);
  fireEvent.click(submit);
  expect(fetchMock).toHaveBeenCalledTimes(2);
  finish({ ok: false, status: 500 });

  await screen.findByRole("alert");
  fireEvent.click(submit);
  await screen.findByText(saved.message);
  expect(fetchMock.mock.calls[1]).toEqual([url, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message: saved.message, requestId: randomUUID.mock.results[0].value }),
  }]);
  expect(fetchMock.mock.calls[2]).toEqual(fetchMock.mock.calls[1]);
  expect(randomUUID).toHaveBeenCalledTimes(1);
});

it("하루 접수 한도를 넘으면 쓴 내용을 두고 내일 보내도록 안내한다", async () => {
  vi.stubGlobal("fetch", vi.fn()
    .mockResolvedValueOnce(response([]))
    .mockResolvedValueOnce({ ok: false, status: 429 }));
  render(<SupportRequests />);
  const field = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: "문의 내용" });
  fireEvent.change(field, { target: { value: saved.message } });
  fireEvent.click(screen.getByRole("button", { name: "문의 접수하기" }));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "오늘 보낼 수 있는 문의를 모두 보냈어요. 내일 다시 보내주세요.",
  );
  expect(field.value).toBe(saved.message);
});

it("조회 실패 후 다시 불러오면 요청과 답변을 표시한다", async () => {
  const reply = "게시 상태를 확인했어요.";
  const fetchMock = vi.fn()
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce(response([{ ...saved, replies: [reply], status: "resolved" }]));
  vi.stubGlobal("fetch", fetchMock);
  render(<SupportRequests />);
  await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button", { name: "다시 불러오기" }));
  await screen.findByText(reply);
  expect(screen.getByText(/처리 완료/)).toBeTruthy();
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

it("세션이 만료되면 문의 입력창을 표시하지 않는다", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 401 }));
  render(<SupportRequests />);
  await screen.findByText("로그인이 풀렸어요. 다시 로그인해 주세요.");
  expect(screen.queryByRole("textbox")).toBeNull();
});
