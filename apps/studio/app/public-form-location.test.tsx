// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("@grigo/renderer", async (original) => ({
  ...await original<typeof import("@grigo/renderer")>(),
  offline: false,
  isSections: () => false,
  Apply: () => null,
  Landing: ({ onApply }: { onApply: () => void }) => <button onClick={onApply}>신청하기</button>,
}));
vi.mock("../../runtime-web/app/collect", () => ({ markOwner: () => {}, useCollect: () => {} }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

it("추가 페이지의 신청 버튼은 홈으로 이동해 신청 창을 열게 한다", async () => {
  vi.stubEnv("NEXT_PUBLIC_STATIC_PUBLISH", "1");
  vi.stubGlobal("React", React);
  const assign = vi.fn();
  vi.stubGlobal("location", {
    pathname: "/about", search: "", hash: "", hostname: "localhost",
    origin: "http://localhost", href: "http://localhost/about", assign,
  });
  const spec = { siteName: "사이트", blocks: [], form: { title: "신청" } };
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({
    siteId: "site", spec, formVersion: "v1", pages: [{ path: "about", title: "소개", spec }],
  })));
  const { default: Runtime } = await import("../../runtime-web/app/page");
  render(<Runtime />);
  fireEvent.click(await screen.findByRole("button", { name: "신청하기" }));
  expect(assign).toHaveBeenCalledExactlyOnceWith("/?feature=apply");
  expect(screen.getByRole("link", { name: "홈" }).getAttribute("href")).toBe("/");
});
