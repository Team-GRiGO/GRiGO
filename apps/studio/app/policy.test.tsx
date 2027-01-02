// @vitest-environment jsdom
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Home } from "./home";
import { Login } from "./login";
import { privacy, terms } from "./policy-text";
import PrivacyPage from "./privacy/page";
import TermsPage from "./terms/page";

vi.mock("next/dynamic", () => ({ default: () => () => null }));
beforeEach(() => vi.stubGlobal("React", React));
afterEach(() => vi.unstubAllGlobals());

function html(view: React.ReactElement) {
  return new DOMParser().parseFromString(renderToStaticMarkup(view), "text/html");
}

it.each(["0", "1"])("네이버 로그인 설정(%s)에 맞춰 두 문서의 제공자를 표시한다", async (flag) => {
  vi.stubEnv("NEXT_PUBLIC_ENABLE_NAVER", flag);
  try {
    vi.resetModules();
    const policies = await import("./policy-text");
    for (const policy of [policies.privacy, policies.terms]) {
      const text = policy.sections.flatMap((section) => section.body).join(" ");
      expect(text).toContain("Google");
      expect(text).toContain("카카오");
      expect(text.includes("네이버")).toBe(flag === "1");
    }
  } finally {
    vi.unstubAllEnvs();
    vi.resetModules();
  }
});

it("비로그인 홈과 로그인 화면에서 개인 정보와 약관을 직접 연다", () => {
  const home = <Home session="ready" founder={null} busy={false} finding="" hasDraft={false}
    onRetry={vi.fn()} onLogin={vi.fn()} onLogout={vi.fn()} onMySite={vi.fn()}
    onAccount={vi.fn()} onStart={vi.fn()} />;
  for (const view of [home, <Login failed={false} onLogin={vi.fn()} />]) {
    const links = html(view).querySelectorAll('nav[aria-label="이용 안내"] a');
    expect([...links].map((a) => [a.textContent, a.getAttribute("href")]))
      .toEqual([[privacy.title, "/privacy"], [terms.title, "/terms"]]);
  }
});

it.each([
  { path: "/privacy", View: PrivacyPage, text: privacy },
  { path: "/terms", View: TermsPage, text: terms },
])("$path 정적 HTML에 검토 문구와 본문, 키보드로 이동할 목차가 있다", ({ path, View, text }) => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const doc = html(<View />);
  expect(doc.querySelector("h1")?.textContent).toBe(text.title);
  expect(doc.querySelector('a[aria-current="page"]')?.getAttribute("href")).toBe(path);
  expect(doc.body.textContent).toContain("검토용 초안");
  expect(doc.body.textContent).toContain("정식 고지 전");
  expect(doc.querySelector("time")?.getAttribute("datetime")).toBe("2027-01-02");
  const links = [...doc.querySelectorAll('nav[aria-label="목차"] a')];
  expect(links).toHaveLength(text.sections.length);
  links.forEach((link, i) => {
    const node = doc.querySelector(link.getAttribute("href")!);
    expect(node?.getAttribute("tabindex")).toBe("-1");
    expect(node?.querySelector("h2")?.textContent).toContain(text.sections[i].title);
    for (const p of text.sections[i].body) expect(node?.textContent).toContain(p);
  });
  expect(fetch).not.toHaveBeenCalled();
});
