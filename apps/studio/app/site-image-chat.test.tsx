// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import demo from "../../../fixtures/demo.json";
import { imageMessages } from "./api";
import Page from "./page";
import { FIX_CHOICE } from "./talk";

const scrollTo = HTMLElement.prototype.scrollTo;
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  HTMLElement.prototype.scrollTo = scrollTo;
  sessionStorage.clear();
  history.replaceState(null, "", "/");
});

it.each([
  [409, "SITE_IMAGE_LIMIT", imageMessages.SITE_IMAGE_LIMIT],
  [409, "SITE_IMAGE_STORAGE_LIMIT", imageMessages.SITE_IMAGE_STORAGE_LIMIT],
  [409, "SITE_IMAGE_UNAVAILABLE", imageMessages.SITE_IMAGE_UNAVAILABLE],
  [422, "UNKNOWN_SITE_IMAGE", imageMessages.UNKNOWN_SITE_IMAGE],
  [409, "invalid job or revision", FIX_CHOICE],
] as const)("수정 채팅에서 %s %s의 해결 방법과 보낸 문장을 보여 준다", async (status, detail, message) => {
  vi.stubGlobal("React", React);
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  HTMLElement.prototype.scrollTo = vi.fn();
  history.replaceState(null, "", "/#make");
  const draft = { jobId: "job", revision: 1, spec: demo.a.spec };
  let polls = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const path = new URL(url).pathname;
    if (path.endsWith("/auth/me")) return Response.json({ userId: "owner", siteId: "founder-a", name: "테스트" });
    if (path.endsWith("/draft")) return Response.json({ ...draft, version: 1 });
    if (path.endsWith("/generations/job")) {
      polls++;
      return Response.json({ ...draft, status: "succeeded", conflict: polls > 1 ? { releaseId: "new" } : undefined });
    }
    if (path.endsWith("/generations/job/edits")) return Response.json({ detail }, { status });
    if (path.endsWith("/releases")) return Response.json([]);
    if (path.endsWith("/publication")) return Response.json({ status: "never", reopenUntil: null });
    if (path.endsWith("/pages")) return Response.json({ version: 0, pages: [], changed: false });
    if (path.endsWith("/collect")) return Response.json({ collect: false });
    return Response.json({}, { status: 404 });
  }));
  render(<Page />);
  const chat = await screen.findByRole("region", { name: "채팅" });
  await screen.findByText(/첫 화면이 완성됐어요/);
  const input = screen.getByLabelText("바꾸고 싶은 점") as HTMLTextAreaElement;
  const text = "제목을 짧게 바꿔줘";
  fireEvent.change(input, { target: { value: text } });
  fireEvent.keyDown(input, { key: "Enter" });
  await within(chat).findByText(message);
  expect(input.value).toBe(text);
  expect(polls).toBe(message === FIX_CHOICE ? 2 : 1);
});
