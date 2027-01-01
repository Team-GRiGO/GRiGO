// @vitest-environment jsdom
import React, { useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  actionColors, backgroundOf, type Block, contentOf, inkFor, type Spec,
} from "@grigo/renderer";
import { paintSections } from "../../../packages/renderer/appearance";
import { type EditorImage, editorImages, editorPhoto } from "./api";
import { canPick, photoSlots, replacePhoto } from "./editor-images";
import { type Draft, EditBar, useEditor } from "./editor";

const card: Block = {
  id: "card", type: "Cards", text: "", props: { title: "수업 안내" },
};
const original: Spec = { schemaVersion: 2, blocks: [card] };
const stock: EditorImage = {
  id: "asset_stock_01", label: "공용", source: "stock", hero: false,
};
const uploaded: EditorImage = {
  id: "asset_upload_" + "1".repeat(32), label: "내 사진", source: "upload", hero: true,
};
beforeEach(() => {
  vi.stubGlobal("React", React);
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function TestBar() {
  const [draft, setDraft] = useState<Draft | undefined>({
    jobId: "j", revision: 1, spec: original,
  });
  const on = useEditor({ draft, setDraft, busy: false, say: vi.fn(), onAsk: vi.fn() });
  return <>
    <EditBar site="a" on={on} tools device="pc" onDevice={vi.fn()} />
    <output>{JSON.stringify(draft!.spec)}</output>
  </>;
}
it("시안 취소는 초안을 보존하고 적용은 한 번에 되돌리거나 다시 할 수 있다", () => {
  render(<TestBar />);
  const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
  const input = (name: string, value: string) =>
    fireEvent.change(screen.getByLabelText(name), { target: { value } });
  const value = () => JSON.parse(document.querySelector("output")!.textContent!);
  click("색과 사진 바꾸기");
  click("옅은 대표 색");
  click("취소");
  expect(value()).toEqual(original);
  click("색과 사진 바꾸기");
  input("대표 색", "#abcDEF");
  input("섹션 배경", "#123");
  click("적용");
  expect(value()).toEqual(original);
  expect(screen.getByRole("alert").textContent).toContain("여섯 자리");
  input("섹션 배경", "#021345");
  expect(value()).toEqual(original);
  click("적용");
  expect(value().brandColor).toBe("#ABCDEF");
  expect(value().blocks[0].background).toBe("#021345");
  click("되돌리기");
  expect(value()).toEqual(original);
  click("다시 하기");
  click("색과 사진 바꾸기");
  click("대표 색 원래대로");
  click("섹션 배경 원래대로");
  click("적용");
  expect(value()).toEqual(original);
});

it("기본 배경은 유지하며 밝고 어두운 배경과 신청 버튼에 읽을 수 있는 색을 쓴다", () => {
  const doc = document.implementation.createHTMLDocument();
  doc.body.innerHTML = '<main class="site-page"><section data-block="card"></section></main>';
  const el = doc.querySelector("section")!;
  paintSections(doc, original);
  expect(el.style.background).toBe("");
  for (const [background, ink] of [["#BBBBBB", "#000"], ["#181818", "#fff"]] as const) {
    const next = { ...original, blocks: [{ ...card, background }] };
    expect(contentOf(next)).not.toEqual(contentOf(original));
    paintSections(doc, next);
    expect(el.style.getPropertyValue("--site-color-text")).toBe(ink);
    expect(actionColors(background)).toMatchObject({ "--apply-ink": ink });
  }
  expect(inkFor("#757575")).toBe("#fff");
  expect(inkFor("#767676")).toBe("#000");
  expect(backgroundOf("tint", "#FF0000")).not.toBe(backgroundOf("tint", "#0000FF"));
});

it("중첩된 기존 이미지 자리만 바꾸고 로고와 첫 화면과 숨긴 사진의 제한을 지킨다", () => {
  const shop = {
    ...card, hidden: ["cards.1"],
    props: { cards: [
      { title: "서점", images: ["asset_first", "asset_second"] }, { image: "asset_hidden" },
    ], logo: "asset_logo", backgroundImage: "asset_back", text: "asset_text" },
  };
  const slots = photoSlots(shop);
  expect(slots.map((s) => s.value)).toEqual(["asset_first", "asset_second", "asset_logo", "asset_back"]);
  expect(canPick(slots[2], stock)).toBe(false);
  expect(canPick(slots[3], stock)).toBe(false);
  expect(canPick(slots[3], { ...stock, hero: true })).toBe(true);
  const hero = photoSlots({ ...shop, type: "SlideHero" })[0];
  expect(canPick(hero, stock)).toBe(false);
  expect(canPick(hero, uploaded)).toBe(true);
  const next = replacePhoto(shop, slots[1], uploaded);
  expect(next).toMatchObject({ hidden: shop.hidden, props: { cards: [
    { title: "서점", images: ["asset_first", uploaded.id] }, { image: "asset_hidden" },
  ] } });
  expect(shop.props.cards[0].images).toEqual(["asset_first", "asset_second"]);
});

it("소유자 목록의 올바른 사진 ID만 읽고 임의 주소는 요청하지 않는다", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ images: [
    stock, uploaded, { ...stock, id: "asset_stock_../../other" }, { ...uploaded, id: "https://other/" },
  ] }));
  vi.stubGlobal("fetch", fetcher);
  const { signal } = new AbortController();
  expect(await editorImages("a", signal)).toEqual([stock, uploaded]);
  expect(fetcher.mock.calls[0][0]).toMatch(/\/v1\/sites\/founder-a\/editor-images$/);
  await expect(editorPhoto("a", "../other", signal)).rejects.toThrow();
  expect(fetcher).toHaveBeenCalledTimes(1);
});
