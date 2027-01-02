// @vitest-environment jsdom
import React from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import demo from "../../../fixtures/demo.json";
import Page from "./page";
import { imageMessages } from "./api";

const scrollTo = HTMLElement.prototype.scrollTo;
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  HTMLElement.prototype.scrollTo = scrollTo;
  sessionStorage.clear();
  history.replaceState(null, "", "/");
});
it("실제 제작 화면에서 실패한 첨부 A와 대기 중 첨부 B를 다른 fileId로 다시 보낸다", async () => {
  vi.stubGlobal("React", React);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  HTMLElement.prototype.scrollTo = vi.fn();
  history.replaceState(null, "", "/#make");
  const a = new File(["A"], "same.txt", { lastModified: 1 });
  const b = new File(["B"], "same.txt", { lastModified: 1 });
  const uploads: unknown[] = [],
    requests: { fileIds: string[] }[] = [];
  let rejectFirst!: (response: Response) => void;
  const first = new Promise<Response>((resolve) => {
    rejectFirst = resolve;
  });
  const draft = { jobId: "job", revision: 1, spec: demo.a.spec };
  const rejected = () =>
    Response.json({ detail: "SITE_IMAGE_LIMIT" }, { status: 409 });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = new URL(url).pathname;
      if (path.endsWith("/auth/me"))
        return Response.json({
          userId: "owner",
          siteId: "founder-a",
          name: "테스트",
        });
      if (path.endsWith("/draft"))
        return Response.json({ ...draft, version: 1 });
      if (path.endsWith("/generations/job"))
        return Response.json({ ...draft, status: "succeeded" });
      if (path.endsWith("/files")) {
        uploads.push(init?.body);
        return Response.json({
          fileId: `file-${uploads.length}`,
          name: "same.txt",
          kind: "text",
          size: 1,
        });
      }
      if (path.endsWith("/generations/job/edits")) {
        requests.push(JSON.parse(init!.body as string));
        return requests.length === 1 ? first : rejected();
      }
      if (path.endsWith("/releases")) return Response.json([]);
      if (path.endsWith("/publication"))
        return Response.json({ status: "never", reopenUntil: null });
      if (path.endsWith("/pages"))
        return Response.json({ version: 0, pages: [], changed: false });
      if (path.endsWith("/collect")) return Response.json({ collect: false });
      return Response.json({}, { status: 404 });
    }),
  );
  const { container } = render(<Page />);
  const chat = await screen.findByRole("region", { name: "채팅" });
  await screen.findByText(/첫 화면이 완성됐어요/);
  const input = screen.getByLabelText("바꾸고 싶은 점");
  const pick = (files: File[]) =>
    fireEvent.change(container.querySelector('input[type="file"]')!, {
      target: { files },
    });
  pick([a]);
  fireEvent.change(input, { target: { value: "제목을 짧게 바꿔줘" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requests[0].fileIds).toEqual(["file-1"]);
  pick([b]);
  await act(async () => rejectFirst(rejected()));
  await within(chat).findByText(imageMessages.SITE_IMAGE_LIMIT);
  expect(
    within(screen.getByRole("list", { name: "첨부한 파일" })).getAllByRole(
      "listitem",
    ),
  ).toHaveLength(2);
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(requests).toHaveLength(2));
  expect(requests[1].fileIds).toEqual(["file-1", "file-2"]);
  expect(uploads).toEqual([a, b]);
});
