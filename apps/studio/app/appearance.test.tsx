// @vitest-environment jsdom
import React, { useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  actionColors, backgroundOf, type Block, contentOf, inkFor, SectionPhotos, type Spec,
} from "@grigo/renderer";
import { paintSections } from "../../../packages/renderer/appearance";
import { type EditorImage, editorImages, editorPhoto, uploadEditorImage } from "./api";
import { canPick, photoSlots, Photos, replacePhoto, StudioPhotos } from "./editor-images";
import { type Draft, EditBar, useEditor } from "./editor";
import { sharedFrame } from "./shared-frame";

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

function TestBar({ initial = original, home }: { initial?: Spec; home?: Spec }) {
  const [draft, setDraft] = useState<Draft | undefined>({
    jobId: "j", revision: 1, spec: initial,
  });
  const on = useEditor({ draft, setDraft, busy: false, say: vi.fn(), onAsk: vi.fn() });
  const sharedPreview = home && sharedFrame(home, {
    pageId: "p_info", title: "안내", path: "info", spec: draft!.spec,
  });
  return <>
    <EditBar site="a" on={on} sharedPreview={sharedPreview} tools device="pc" onDevice={vi.fn()} />
    <output>{JSON.stringify(draft!.spec)}</output>
  </>;
}
it.each(["#0059AF", undefined])(
  "공통 영역을 쓰는 추가 페이지는 메인 대표 색 %s과 공통 메뉴를 미리 보고 본문만 저장한다",
  (brandColor) => {
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    const header: Block = { id: "h", type: "SiteHeaderNav", text: "", background: "white" };
    const footer: Block = { id: "f", type: "SiteFooterLinks", text: "", background: "gray" };
    const extra = { ...original, brandColor: "#AABBCC", blocks: [header, card, footer] };
    const home: Spec = { ...original, brandColor, blocks: [
      { ...header, id: card.id, background: "gray" },
      { ...footer, id: "end", background: "white" },
    ] };
    render(<TestBar initial={extra} home={home} />);
    const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
    const value = () => JSON.parse(document.querySelector("output")!.textContent!);
    click("색과 사진 바꾸기");
    expect(screen.getByText(/메인 페이지에서 바꿔/)).toBeTruthy();
    expect(screen.queryByLabelText("대표 색")).toBeNull();
    expect(screen.getAllByRole("option").map((option) => option.getAttribute("value"))).toEqual([card.id]);
    const frame = document.querySelector("dialog iframe")!;
    const show = vi.fn();
    Object.assign((frame as HTMLIFrameElement).contentWindow!, { show });
    fireEvent(frame, new Event("ready"));
    click("옅은 대표 색");
    const body = { ...card, background: "tint" };
    const [preview] = show.mock.lastCall! as [Spec];
    expect(preview.brandColor).toBe(brandColor);
    expect(preview.blocks).toEqual([{ ...home.blocks[0], id: "shared_1" }, body, home.blocks[1]]);
    expect((screen.getByLabelText("섹션 배경") as HTMLInputElement).value)
      .toBe(backgroundOf("tint", brandColor)?.toUpperCase());
    expect(value()).toEqual(extra);
    click("적용");
    expect(value()).toEqual({ ...extra, blocks: [header, body, footer] });
    click("되돌리기");
    expect(value()).toEqual(extra);
  },
);

it("공통 영역만 남은 추가 페이지에는 색과 사진 도구를 열지 않는다", () => {
  const empty = { ...original, blocks: [{ id: "h", type: "SiteHeader", text: "" }] };
  render(<TestBar initial={empty} home={original} />);
  expect(screen.queryByRole("button", { name: "색과 사진 바꾸기" })).toBeNull();
});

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
  click("대표 색 기본색 사용");
  click("섹션 배경 기본색 사용");
  click("적용");
  expect(value()).toEqual(original);
});

it("생성할 때 지정한 대표 색도 기본색 사용을 적용하면 테마 색으로 바뀌고 되돌릴 수 있다", () => {
  const generated = { ...original, brandColor: "#0059AF" };
  render(<TestBar initial={generated} />);
  const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
  const value = () => JSON.parse(document.querySelector("output")!.textContent!);
  click("색과 사진 바꾸기");
  expect(screen.getByText(/지정한 대표 색을 지우고 테마 색/)).toBeTruthy();
  click("대표 색 기본색 사용");
  expect(value()).toEqual(generated);
  click("적용");
  expect(value()).toEqual(original);
  click("되돌리기");
  expect(value()).toEqual(generated);
});

it("유효한 사이트와 지원하는 5 MB 이하 사진에만 파일 요청을 보낸다", async () => {
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  const send = (file: File, site = "a") => uploadEditorImage(site, file, "photo", new AbortController().signal);
  await expect(send(new File(["x"], "card.jpg"), "../other")).rejects.toMatchObject({ status: 403 });
  await expect(send(new File(["x"], "card.svg"))).rejects.toMatchObject({ status: 415 });
  await expect(send(new File(["x"], "card.png", { type: "text/plain" }))).rejects.toMatchObject({ status: 415 });
  await expect(send(new File([""], "card.png"))).rejects.toMatchObject({ status: 422 });
  await expect(send(new File([new Uint8Array(5_000_001)], "card.webp"))).rejects.toMatchObject({ status: 413 });
  expect(fetcher).not.toHaveBeenCalled();
});

it("파일 선택만 취소하면 바꾼 색을 보존하고 편집창 자체를 닫으면 적용하지 않는다", async () => {
  const fetcher = vi.fn(async () => Response.json({ images: [stock] }));
  vi.stubGlobal("fetch", fetcher);
  const initial = { ...original, blocks: [{ ...card, props: { image: "asset_first" } }] };
  render(<TestBar initial={initial} />);
  fireEvent.click(screen.getByRole("button", { name: "색과 사진 바꾸기" }));
  await screen.findByRole("button", { name: "공용" });
  const dialog = screen.getByRole("dialog");
  fireEvent.change(screen.getByLabelText("대표 색"), { target: { value: "#ABCDEF" } });
  fireEvent(screen.getByLabelText("올릴 사진"), new Event("cancel", { bubbles: true }));
  expect(screen.getByRole("dialog")).toBe(dialog);
  expect((screen.getByLabelText("대표 색") as HTMLInputElement).value).toBe("#ABCDEF");
  expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent(dialog, new Event("cancel", { cancelable: true }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(JSON.parse(document.querySelector("output")!.textContent!)).toEqual(initial);
});

it("한 사이트에 원본을 보내고 재시도 키를 유지하며, 새 사진과 이전 사진을 직접 선택하게 한다", async () => {
  const site = "b".repeat(32);
  let attempts = 0;
  const file = new File(["file-body"], "여름 & 가을.JPG", { type: "image/jpeg" });
  const fetcher = vi.fn(async (url: string, options: RequestInit) => {
    expect(url).toContain("/v1/sites/founder-" + site + "/");
    if (options.method === "POST") {
      if (++attempts === 1) throw Error("connection lost");
      return Response.json({ fileId: uploaded.id.slice(13), kind: "image" }, { status: 201 });
    }
    if (url.endsWith("/editor-images"))
      return Response.json({ images: attempts === 2 ? [stock, uploaded] : [stock] });
    return new Response("photo", { headers: { "Content-Type": "image/webp" } });
  });
  vi.stubGlobal("fetch", fetcher);
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL = () => "blob:uploaded";
    static revokeObjectURL = vi.fn();
  });
  const change = vi.fn();
  const block = { ...card, props: { image: "asset_first" } };
  render(<StudioPhotos site={site}><Photos site={site} block={block} change={change} /></StudioPhotos>);
  await screen.findByRole("button", { name: "공용" });
  fireEvent.change(screen.getByLabelText("올릴 사진"), { target: { files: [file] } });
  fireEvent.click(await screen.findByRole("button", { name: "같은 사진 다시 올리기" }));
  const choice = await screen.findByRole("button", { name: "내 사진" });
  await waitFor(() => expect(choice.querySelector("img")?.src).toBe("blob:uploaded"));
  expect(screen.getByRole("button", { name: "공용" })).toBeTruthy();
  const uploads = fetcher.mock.calls.filter(([, init]) => init.method === "POST");
  expect(uploads).toHaveLength(2);
  expect(uploads[1][0]).toContain("/files?name=" + encodeURIComponent(file.name) + "&purpose=editor");
  expect(uploads[1][1]).toMatchObject({
    credentials: "include", headers: { "Content-Type": "application/octet-stream", "Idempotency-Key": expect.any(String) },
  });
  expect(uploads[1][1].headers).toEqual(uploads[0][1].headers);
  expect(uploads[1][1].body).toBe(file);
  expect(change).not.toHaveBeenCalled();
  fireEvent.load(choice.querySelector("img")!);
  fireEvent.click(choice);
  expect(change).toHaveBeenCalledWith({ ...block, props: { image: uploaded.id } });
});

it.each([
  ["SITE_IMAGE_LIMIT", "50장", "바꾸고 저장"],
  ["SITE_IMAGE_STORAGE_LIMIT", "250MB", "관리자에게 문의"],
])("%s이면 대처 방법을 안내하고 기존 목록은 계속 고를 수 있다", async (detail, limit, action) => {
  const fetcher = vi.fn().mockResolvedValueOnce(Response.json({ images: [stock] }))
    .mockResolvedValueOnce(Response.json({ detail }, { status: 409 }));
  vi.stubGlobal("fetch", fetcher);
  const change = vi.fn();
  render(<Photos site="a" block={{ ...card, props: { image: "asset_first" } }} change={change} />);
  const choice = await screen.findByRole("button", { name: "공용" });
  fireEvent.change(screen.getByLabelText("올릴 사진"), {
    target: { files: [new File(["file"], "new.webp", { type: "image/webp" })] },
  });
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain(limit);
  expect(alert.textContent).toContain(action);
  fireEvent.load(choice.querySelector("img")!);
  fireEvent.click(choice);
  expect(change).toHaveBeenCalledOnce();
  expect(fetcher).toHaveBeenCalledTimes(2);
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

it("편집기와 시안에서 한 번만 사진을 받고 사이트를 옮기거나 닫을 때 해제한다", async () => {
  const create = vi.fn().mockReturnValueOnce("blob:a").mockReturnValueOnce("blob:b");
  const revoke = vi.fn();
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL = create;
    static revokeObjectURL = revoke;
  });
  const fetcher = vi.fn(async () =>
    new Response("photo", { headers: { "Content-Type": "image/webp" } }));
  vi.stubGlobal("fetch", fetcher);
  let load!: NonNullable<React.ContextType<typeof SectionPhotos>>;
  function Read() {
    load = React.useContext(SectionPhotos)!;
    return null;
  }
  const view = (site: string, label: string) =>
    <StudioPhotos site={site}><Read />{label}</StudioPhotos>;
  const { rerender, unmount } = render(view("a", "글 A"));
  const first = load(uploaded.id);
  expect(load(uploaded.id)).toBe(first);
  expect(await first).toBe("blob:a");
  rerender(view("a", "글 B"));
  expect(load(uploaded.id)).toBe("blob:a");
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(revoke).not.toHaveBeenCalled();
  rerender(view("b", "다른 사이트"));
  expect(revoke).toHaveBeenCalledWith("blob:a");
  expect(await load(uploaded.id)).toBe("blob:b");
  expect(fetcher).toHaveBeenCalledTimes(2);
  unmount();
  expect(revoke).toHaveBeenCalledWith("blob:b");
  expect(revoke).toHaveBeenCalledTimes(2);
});

it("사진 요청 실패 후에는 다시 조회할 수 있고 닫은 뒤 도착한 응답은 버린다", async () => {
  const create = vi.fn();
  vi.stubGlobal("URL", class extends URL { static createObjectURL = create; });
  const fetcher = vi.fn().mockResolvedValueOnce(new Response(null, { status: 404 }))
    .mockResolvedValueOnce(new Response("late", { headers: { "Content-Type": "image/webp" } }));
  vi.stubGlobal("fetch", fetcher);
  let load!: NonNullable<React.ContextType<typeof SectionPhotos>>;
  function Read() {
    load = React.useContext(SectionPhotos)!;
    return null;
  }
  const { unmount } = render(<StudioPhotos site="a"><Read /></StudioPhotos>);
  await expect(load(uploaded.id)).rejects.toThrow();
  const second = load(uploaded.id);
  unmount();
  await expect(second).rejects.toThrow();
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(create).not.toHaveBeenCalled();
});
