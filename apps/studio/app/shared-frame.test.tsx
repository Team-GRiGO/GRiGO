// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Sections, type Block, type Editor, type Spec } from "@grigo/renderer";
import type { ExtraPage } from "./api";
import { PublishCheck } from "./publish";
import { sharedFrame } from "./shared-frame";

const block = (id: string, type: string, title: string): Block => ({ id, type, props: { title }, text: "" });
const home: Spec = {
  schemaVersion: 2, theme: "warm-paper", siteName: "서가", brandColor: "#445566",
  blocks: [
    block("el_001", "SiteHeader", "새 메뉴"),
    block("el_002", "Cards", "홈 본문"),
    block("el_005", "SiteFooter", "새 하단 정보"),
  ],
};
const extra: ExtraPage = {
  pageId: "p_info", title: "안내", path: "info", kind: "article",
  spec: {
    schemaVersion: 2, theme: "clean-blue", set: "photo", font: "jua",
    blocks: [
      block("el_001", "SiteHeader", "예전 메뉴"),
      block("el_005", "Cards", "추가 페이지 본문"),
      block("el_007", "SiteFooter", "예전 하단 정보"),
    ],
    links: [
      { id: "read", label: "본문", target: { kind: "section", sectionId: "el_005" } },
      { id: "end", label: "문의", target: { kind: "section", sectionId: "el_007" } },
    ],
  },
};

beforeEach(() => {
  vi.stubGlobal("React", React);
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    Response.json(String(url).endsWith("/modules") ? [] : { open: false })));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("원래 본문과 링크는 보존하고 충돌한 공통 영역 ID와 그 버튼만 바꾼다", () => {
  const result = sharedFrame(home, extra);
  expect(result.blocks.map((b) => b.id)).toEqual(["el_001", "el_005", "shared_1"]);
  expect(result.blocks[1]).toBe(extra.spec.blocks[1]);
  expect(result.links?.map((link) => link.target)).toEqual([
    { kind: "section", sectionId: "el_005" }, { kind: "section", sectionId: "shared_1" },
  ]);
  expect(extra.spec.blocks[2].id).toBe("el_007");
  expect(home.blocks[2].id).toBe("el_005");
  expect(sharedFrame(home, { ...extra, pageId: undefined })).toBe(extra.spec);
  expect(sharedFrame({ ...home, schemaVersion: 1 }, extra)).toBe(extra.spec);
});

it("공개 확인에서 추가 페이지를 고르면 새 홈 테마와 메뉴를 넣고 이전 설정을 지운다", () => {
  const noop = vi.fn();
  const { container } = render(<PublishCheck site="a" pages={[extra]} spec={home} address=""
    release="draft" busy={false} notice="" collect={false} saving={false}
    onCollect={noop} onPublish={noop} onForm={noop} onBooking={noop} onBack={noop} onTakeDown={noop} />);
  fireEvent.change(screen.getByLabelText("미리 볼 페이지"), { target: { value: "info" } });
  const frame = container.querySelector("iframe")!;
  const show = vi.fn();
  Object.assign(frame.contentWindow!, { show });
  fireEvent(frame, new Event("ready"));
  const [visible] = show.mock.calls[0] as [Spec];
  expect(visible.theme).toBe(home.theme);
  expect(visible.brandColor).toBe(home.brandColor);
  expect(visible.set).toBeUndefined();
  expect(visible.font).toBeUndefined();
  expect(visible.blocks.map((b) => b.props?.title)).toEqual(["새 메뉴", "추가 페이지 본문", "새 하단 정보"]);
  expect(noop).not.toHaveBeenCalled();
});

it("여러 ID가 충돌하면 이미 사용 중인 공통 영역 ID를 건너뛴다", () => {
  const frame = { ...home, blocks: [
    block("a", "SiteHeader", "메뉴"), block("shared_2", "SiteHeader", "로고"), block("c", "SiteFooter", "안내"),
  ] };
  const body = ["a", "c", "shared_1"].map((id) => block(id, "Cards", "본문"));
  const result = sharedFrame(frame, { ...extra, spec: { ...extra.spec, blocks: body } });
  expect(result.blocks.map((b) => b.id)).toEqual(["shared_3", "shared_2", "a", "c", "shared_1", "shared_4"]);
});

it("공통 메뉴나 하단 정보 편집을 차단하고 추가 페이지 본문은 그대로 고친다", () => {
  const editor: Editor = {
    editing: "", selected: "", sharedFrame: true, onPick: vi.fn(), onText: vi.fn(),
    onEdit: vi.fn(), onMove: vi.fn(), change: vi.fn(),
  };
  const { container } = render(<Sections spec={sharedFrame(home, extra)} editor={editor} full />);
  const frame = container.querySelector("iframe")!;
  const show = vi.fn((spec: Spec, _view: unknown, _actions: unknown) => {
    frame.contentDocument!.body.innerHTML = spec.blocks.map((b) => '<div data-block="' + b.id + '"></div>').join("");
  });
  Object.assign(frame.contentWindow!, { show });
  fireEvent(frame, new Event("ready"));
  const actions = show.mock.calls[0][2] as { text: Editor["onText"]; pick: Editor["onPick"]; move: Editor["onMove"] };
  const blocks = frame.contentDocument!.body.querySelectorAll("div");
  expect(blocks[0].inert).toBe(true);
  expect(blocks[2].inert).toBe(true);
  expect(blocks[1].inert).not.toBe(true);
  actions.text("el_001", "바뀌면 안 됨", ["title"]);
  actions.pick("shared_1");
  actions.move("el_005", "shared_1");
  expect(editor.onText).not.toHaveBeenCalled();
  expect(editor.onPick).not.toHaveBeenCalled();
  expect(editor.onMove).not.toHaveBeenCalled();
  actions.text("el_005", "새 본문", ["title"]);
  expect(editor.onText).toHaveBeenCalledWith("el_005", "새 본문", ["title"]);
});
