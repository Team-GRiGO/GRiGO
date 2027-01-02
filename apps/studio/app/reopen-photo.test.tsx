// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import demo from "../../../fixtures/demo.json";
import Page from "./page";

const publishing = vi.hoisted(() => ({ domain: false }));
vi.mock("./api", async (original) => ({
  ...await original<typeof import("./api")>(),
  get domainPublishing() { return publishing.domain; },
  hashOf: async () => "edited-draft",
}));

const scrollTo = HTMLElement.prototype.scrollTo;
const scrollIntoView = HTMLElement.prototype.scrollIntoView;
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  HTMLElement.prototype.scrollTo = scrollTo;
  HTMLElement.prototype.scrollIntoView = scrollIntoView;
  sessionStorage.clear();
  history.replaceState(null, "", "/");
});

const draft = { jobId: "job", revision: 1, spec: demo.a.spec };
const pages = [{ title: "안내", path: "about", spec: demo.a.spec }];
async function attempt(domain: boolean, status: number, detail: string) {
  publishing.domain = domain;
  vi.stubGlobal("React", React);
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  HTMLElement.prototype.scrollTo = vi.fn();
  HTMLElement.prototype.scrollIntoView = vi.fn();
  history.replaceState(null, "", "/#make");
  const releases = vi.fn((_body: unknown) =>
    Response.json({ status: "live", publicUrl: "https://example.test/", requestId: "new" }));
  const reopen = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    const path = new URL(url).pathname;
    if (path.endsWith("/auth/me")) return Response.json({ userId: "owner", siteId: "founder-a", name: "테스트" });
    if (path.endsWith("/draft")) return Response.json({ ...draft, version: 1 });
    if (path.endsWith("/generations/job")) return Response.json({ ...draft, status: "succeeded" });
    if (path.endsWith("/publication")) return Response.json({
      status: "unpublished", reopenUntil: new Date(Date.now() + 86_400_000).toISOString(),
    });
    if (path.endsWith("/domains")) return Response.json({ primary: "example", slugs: ["example"] });
    if (path.endsWith("/domains/example")) return Response.json({ available: true });
    if (path.endsWith("/pages")) return Response.json({ version: 3, pages, changed: false });
    if (path.endsWith("/collect")) return Response.json({ collect: false });
    if (path.endsWith("/reopen")) {
      reopen();
      return Response.json({ detail }, { status });
    }
    if (path.endsWith("/releases")) {
      if (init.method !== "POST") return Response.json([{ generation: 1, specHash: "old" }]);
      return releases(JSON.parse(String(init.body)));
    }
    return Response.json({}, { status: 404 });
  }));
  render(<Page />);
  await screen.findByText(/첫 화면이 완성됐어요/);
  fireEvent.click(await screen.findByRole("button", { name: "다시 열기" }));
  if (domain) {
    await screen.findByText("현재 사용하는 주소입니다.");
    fireEvent.click(within(screen.getByRole("main")).getByRole("button", { name: "다시 열기" }));
  }
  await waitFor(() => expect(reopen).toHaveBeenCalledOnce());
  return { releases, reopen };
}

it.each([
  ["메인 페이지", false, "STOCK_PHOTO_UNAVAILABLE"],
  ["/about 페이지 1, 3번째 섹션", true, "STOCK_PHOTO_UNAVAILABLE:about:1,3"],
] as const)("%s의 보류 사진으로 다시 열기가 거절되면 현재 초안을 확인한 뒤에만 새로 공개한다", async (where, domain, detail) => {
  const { releases, reopen } = await attempt(domain, 409, detail);
  expect((await screen.findByText(/이전 공개본의.*사용할 수 없는 공용 사진/)).textContent).toContain(where);
  expect(screen.getByText(/초안을 바꿔도 이전 공개본은 그대로/)).toBeTruthy();
  expect(screen.queryByText(/기한이 지났어요/)).toBeNull();
  if (domain) expect(screen.getByRole("navigation", { name: "페이지 이동" }).textContent).toContain("안내");
  fireEvent.click(screen.getByRole("button", { name: "공개하기" }));
  if (domain) await screen.findByText("현재 사용하는 주소입니다.");
  const publish = within(screen.getByRole("main")).getByRole("button", { name: "공개하기" }) as HTMLButtonElement;
  expect(publish.disabled).toBe(true);
  expect(releases).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText("내용을 모두 확인했어요"));
  fireEvent.click(publish);
  await waitFor(() => expect(releases).toHaveBeenCalledOnce());
  expect(releases).toHaveBeenCalledWith(expect.objectContaining(domain
    ? { ...draft, slug: "example", pagesVersion: 3, pages } : draft));
  expect(reopen).toHaveBeenCalledOnce();
  expect(await screen.findByRole("button", { name: "공개 내리기" })).toBeTruthy();
});

it("현재 초안에도 보류 사진이 남았다면 새 공개도 거절한 채 편집으로 돌아간다", async () => {
  const { releases, reopen } = await attempt(false, 409, "STOCK_PHOTO_UNAVAILABLE");
  releases.mockReturnValueOnce(Response.json({ detail: "STOCK_PHOTO_UNAVAILABLE" }, { status: 409 }));
  fireEvent.click(await screen.findByRole("button", { name: "공개하기" }));
  fireEvent.click(screen.getByLabelText("내용을 모두 확인했어요"));
  fireEvent.click(within(screen.getByRole("main")).getByRole("button", { name: "공개하기" }));
  expect(await screen.findByText(/공개하지 못했어요.*색과 사진 바꾸기/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "더 고치기" }));
  expect(screen.getByRole("button", { name: "공개하기" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "공개 내리기" })).toBeNull();
  expect(releases).toHaveBeenCalledOnce();
  expect(reopen).toHaveBeenCalledOnce();
});

it("사진 확인이 일시 실패하면 기존 다시 열기를 유지한다", async () => {
  const { releases } = await attempt(false, 503, "STOCK_PHOTO_CHECK_FAILED");
  expect(await screen.findByText(/공용 사진을 확인하지 못했어요/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "다시 열기" })).toBeTruthy();
  expect(releases).not.toHaveBeenCalled();
});
