// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { contentOf, type Spec } from "@grigo/renderer";
import type { ExtraPage } from "./api";
import { linkWarning, PageSettings } from "./page-links";
import { AddPage } from "./workspaces";
import { buttonHref, PageMenu, type PublicRoutes, readPage } from "../../runtime-web/app/page-links";

const home: Spec = {
  schemaVersion: 1,
  blocks: [{ id: "heading", type: "heading", text: "행사 안내" }],
};
const old: ExtraPage = { path: "sale", title: "판매", spec: home };
const detail: ExtraPage = { ...old, title: "제품 상세", path: "detail", pageId: "p_detail", kind: "detail" };
const all: PublicRoutes & { releaseId: string } = {
  siteId: "founder-a", releaseId: "v3", spec: home, formVersion: "v1",
  pages: [old, detail],
  items: [{ id: "product", name: "안내 책자", price: 8000, image: "https://outside.invalid/never" }],
};
const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
function change(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}
beforeEach(() => {
  vi.stubGlobal("React", React);
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("서버에서 새 형식 저장을 켜기 전에는 예전 세 필드만 전송한다", () => {
  const onAdd = vi.fn();
  const props = { spec: home, pages: [], onAdd, disabled: false };
  const { rerender } = render(<AddPage {...props} />);
  click("＋ 페이지");
  expect(screen.queryByRole("combobox", { name: "페이지 종류" })).toBeNull();
  change("페이지 이름", "강좌 안내");
  change("주소 경로", "course");
  click("추가");
  expect(onAdd.mock.calls[0][0]).toEqual({ title: "강좌 안내", path: "course", spec: home });

  rerender(<AddPage {...props} linksEnabled />);
  click("＋ 페이지");
  change("페이지 이름", "강좌 안내");
  change("주소 경로", "course");
  change("페이지 종류", "feature");
  click("추가");
  expect(onAdd.mock.calls[1][0]).toMatchObject({ pageId: expect.stringMatching(/^p_[a-f0-9]{32}$/), kind: "feature" });
});

it("구형 추가 페이지를 열기만 하면 저장하지 않고 연결한 페이지에만 ID를 부여한다", () => {
  const save = vi.fn();
  const untouched = { ...old, title: "안내", path: "about" };
  render(<PageSettings home={home} pages={[old, untouched]} index={-1}
    save={save} remove={vi.fn()} disabled={false} />);
  click("페이지 설정");
  click("취소");
  expect(save).not.toHaveBeenCalled();
  click("페이지 설정");
  click("＋ 이동 버튼 추가");
  change("버튼 이름", "판매 목록");
  click("저장");
  const [pages, edited] = save.mock.calls[0] as [ExtraPage[], Spec];
  expect(pages[0].pageId).toMatch(/^p_[a-z0-9]+$/);
  expect(pages[1]).toBe(untouched);
  expect(contentOf(edited)).not.toBe(contentOf(home));
  expect(edited.links?.[0].target).toEqual({ kind: "page", pageId: pages[0].pageId });
  const { id, target, label } = edited.links![0];
  expect(contentOf({ ...home, links: [{ target, id, label }] })).toBe(contentOf(edited));
  expect(linkWarning(edited, pages)).toBe("");
  expect(linkWarning(edited, [untouched])).toContain("판매 목록");
});

it("추가 페이지의 이름과 경로를 바꿔도 기존 ID로 새 주소를 찾는다", () => {
  const save = vi.fn();
  const before = { ...old, pageId: "p_books", kind: "article" as const };
  render(<PageSettings home={home} pages={[before, detail]} index={0}
    save={save} remove={vi.fn()} disabled={false} />);
  click("페이지 설정");
  change("페이지 이름", "안내 책자");
  change("주소 경로", "detail");
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "저장" }).disabled).toBe(true);
  change("주소 경로", "books");
  change("페이지 종류", "list");
  click("저장");
  const [pages] = save.mock.calls[0] as [ExtraPage[]];
  expect(pages[0]).toMatchObject({ pageId: "p_books", kind: "list", title: "안내 책자", path: "books" });
  const target = { kind: "page", pageId: "p_books" } as const;
  expect(buttonHref({ ...all, pages }, target, true)).toBe("/books");
  expect(buttonHref({ ...all, pages }, target, false)).toBe("/?site=founder-a&page=books");
  expect(buttonHref({ ...all, pages: [{ ...pages[0], path: "//bad.invalid" }] }, target, true)).toBeUndefined();
});

it("없는 주소와 API가 본문을 빠뜨린 경우를 구분한다", () => {
  expect(readPage(all, "missing", null)).toBeUndefined();
  expect(() => readPage({ siteId: "founder-b" } as PublicRoutes, "", null)).toThrow();
  expect(() => readPage({ ...all, pages: [{ path: "sale", title: "판매" }] }, "sale", null)).toThrow();
});

it("상세 틀은 공개된 항목만 읽고 가격을 보여 주며 외부 주소는 사용하지 않는다", () => {
  const target = { kind: "item", pageId: "p_detail", itemId: "product" } as const;
  expect(buttonHref(all, target, true)).toBe("/detail?item=product");
  expect(buttonHref(all, { ...target, itemId: "secret" }, true)).toBeUndefined();
  expect(readPage(all, "detail", null)).toBeUndefined();
  expect(readPage(all, "detail", "secret")).toBeUndefined();
  const selected = readPage(all, "detail", "product")!;
  expect(selected.formVersion).toBeUndefined();
  const { container } = render(<PageMenu site={selected} published feature={vi.fn()} />);
  expect(screen.getByText("안내 책자")).toBeTruthy();
  expect(screen.getByText("8,000원")).toBeTruthy();
  expect(container.querySelector("img")).toBeNull();
  expect(screen.queryByRole("link", { name: "제품 상세" })).toBeNull();
});

it("기존 홈과 이전 주소를 보존하며 추가 페이지에서 홈의 신청·예약으로 연결한다", () => {
  expect(readPage(all, "", null)).toBe(all);
  expect(readPage(all, "sale", null)?.current).toBe("sale");
  expect(buttonHref(all, { kind: "feature", feature: "apply" }, true)).toBe("/?feature=apply");
  expect(buttonHref(all, { kind: "feature", feature: "booking" }, false)).toBe("/?site=founder-a&feature=booking");
  const spec: Spec = { ...home, links: [
    { id: "cta", label: "신청서 열기", target: { kind: "feature", feature: "apply" } },
    { id: "info", label: "꼭 읽어 주세요", target: { kind: "section", sectionId: "absent" } },
  ] };
  expect(linkWarning(spec, [])).toContain("꼭 읽어 주세요");
  const feature = vi.fn();
  render(<PageMenu site={{ ...all, spec }} published feature={feature} />);
  click("신청서 열기");
  expect(feature).toHaveBeenCalledWith("apply");
});
