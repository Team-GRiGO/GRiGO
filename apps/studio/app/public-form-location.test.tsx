// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("@grigo/renderer", () => ({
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
  history.replaceState({}, "", "/");
});

it("추가 페이지의 신청 버튼은 접수 종료 대신 홈에서 신청하도록 안내한다", async () => {
  vi.stubEnv("NEXT_PUBLIC_STATIC_PUBLISH", "1");
  vi.stubGlobal("React", React);
  history.replaceState({}, "", "/about");
  const spec = { siteName: "사이트", form: { title: "신청" } };
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({
    siteId: "site", spec, formVersion: "v1", pages: [{ path: "about", title: "소개", spec }],
  })));
  const { default: Runtime } = await import("../../runtime-web/app/page");
  render(<Runtime />);
  fireEvent.click(await screen.findByRole("button", { name: "신청하기" }));
  expect(await screen.findByText("신청은 홈에서 할 수 있어요. 페이지 이동 메뉴의 홈을 눌러 주세요.")).toBeTruthy();
  expect(screen.getByRole("link", { name: "홈" }).getAttribute("href")).toBe("/");
});
