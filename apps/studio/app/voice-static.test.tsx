// @vitest-environment jsdom
import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("@grigo/renderer", async (original) => ({
  ...await original<typeof import("@grigo/renderer")>(),
  offline: false,
  isSections: () => false,
  Landing: () => <p>본문</p>,
}));
vi.mock("../../runtime-web/app/collect", () => ({ markOwner: () => {}, useCollect: () => {} }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.resetModules();
});

const config = {
  review: { enabled: true, prompt: "", tags: [], requireComment: false },
  survey: { enabled: false, title: "", questions: [] },
  consentPurpose: "안내 개선",
};
async function open(staticPublish: string) {
  vi.stubEnv("NEXT_PUBLIC_STATIC_PUBLISH", staticPublish);
  vi.stubGlobal("React", React);
  const asked = vi.fn(async (url: string) => Response.json(
    url.endsWith("/voice")
      ? { open: true, voiceVersion: "v", config }
      : { siteId: "founder-a", releaseId: "v1", formsApi: "https://api.example.com", spec: { siteName: "사이트", blocks: [] } },
  ));
  vi.stubGlobal("fetch", asked);
  const { default: Runtime } = await import("../../runtime-web/app/page");
  history.replaceState(null, "", "/?site=founder-a");
  render(<Runtime />);
  await screen.findByText("본문");
  return () => asked.mock.calls.filter(([url]) => url.includes("/voice"));
}

it("API가 그리는 공개 페이지에는 의견 버튼이 나온다", async () => {
  const voice = await open("0");
  expect(await screen.findByText("리뷰 쓰기", { selector: ".voice button" })).toBeTruthy();
  expect(voice()).toHaveLength(1);
});

it("정적 공개본에는 신청 API 주소가 있어도 의견 버튼과 조회가 없다", async () => {
  const voice = await open("1");
  await new Promise((done) => setTimeout(done, 50));
  expect(screen.queryByText("이용해 보셨나요?")).toBeNull();
  expect(voice()).toEqual([]);
});
