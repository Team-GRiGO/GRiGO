"use client";
import { createContext, useContext, useEffect, useRef, useState } from "react";
import type { Editor, Part, Spec } from "./index";
import { paintSections } from "./appearance";

type PhotoLoader = (id: string) => Promise<string> | string;
export const SectionPhotos = createContext<PhotoLoader | null>(null);

// 받은 화면 코드는 비공개라 빌드에 넣지 않고 실행할 때 /sections에서 불러온다. CSS가 서로 섞이지 않게 iframe에 그린다.
const FRAME = `<!doctype html><html lang="ko"><meta charset="utf-8"><link rel="stylesheet" href="/sections/site.css"><script type="module" src="/sections/page.js"></script><body></body></html>`;

type Path = (string | number)[];
type Frame = Window & {
  show?: (
    spec: Spec,
    view: {
      edit: boolean;
      still: boolean;
      tool?: string;
      selected?: string;
      parts?: string[];
      // 고치는 섹션. 빈 글자면 페이지 전체
      fixing?: string;
    },
    on: {
      pick: (id: string) => void;
      text: (id: string, text: string, path: Path) => void;
      move: (id: string, to: string) => void;
      parts: (parts: Part[]) => void;
      last: (ids: string[]) => void;
      restore: (id: string) => void;
      key: (e: KeyboardEvent) => void;
      apply?: () => void;
    },
  ) => void;
};

export function Sections({
  spec,
  editor,
  fixing,
  full,
  onApply,
  onReady,
  focusBlock,
  photoSource,
}: {
  spec: Spec;
  editor?: Editor;
  fixing?: { id?: string };
  // 공개 화면처럼 창 전체에 그린다. 아니면 내용 높이에 맞춘다.
  full?: boolean;
  onApply?: () => void;
  // null은 섹션 파일을 받지 못한 경우다. 준비 중에는 호출하지 않는다.
  onReady?: (page: Document | null) => void;
  focusBlock?: string;
  photoSource?: PhotoLoader;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const ownerPhotos = useContext(SectionPhotos);
  const photos = photoSource ?? ownerPhotos;
  const [state, set] = useState<"loading" | "ready" | "missing">("loading");
  const [height, setHeight] = useState(720);
  const now = useRef({ editor, onApply });
  now.current = { editor, onApply };
  // load는 외부 글꼴까지 기다린다. 화면 코드가 준비되면 바로 그린다.
  useEffect(() => {
    const at = frame.current!;
    const ready = () => set("ready");
    if ((at.contentWindow as Frame)?.show) ready();
    at.addEventListener("ready", ready);
    return () => at.removeEventListener("ready", ready);
  }, []);
  useEffect(() => {
    if (state !== "ready") return;
    const shared = new Set(editor?.sharedFrame ? spec.blocks
      .filter((b) => /^(SiteHeader|SiteFooter)/.test(b.type)).map((b) => b.id) : []);
    (frame.current!.contentWindow as Frame).show!(
      spec,
      {
        edit: !!editor,
        still: !!focusBlock || !!fixing || (!full && !editor),
        tool: editor?.tool,
        selected: editor?.selected,
        parts: editor?.parts,
        fixing: fixing && (fixing.id ?? ""),
      },
      {
        pick: (id) => { if (!shared.has(id)) now.current.editor?.onPick(id); },
        text: (id, text, path) => { if (!shared.has(id)) now.current.editor?.onText(id, text, path); },
        move: (id, to) => {
          if (!shared.has(id) && !shared.has(to)) now.current.editor?.onMove(id, to);
        },
        parts: (parts) => now.current.editor?.onParts?.(parts.filter((p) => !shared.has(p.name.slice(0, p.name.indexOf("/"))))),
        last: (ids) => now.current.editor?.onLast?.(ids),
        restore: (id) => { if (!shared.has(id)) now.current.editor?.onRestore?.(id); },
        // 편집 막대의 단축키는 바깥 문서에서 듣는다.
        key: (e) =>
          document.body.dispatchEvent(new KeyboardEvent("keydown", e)),
        apply: () => now.current.onApply?.(),
      },
    );
    if (shared.size) {
      const blocks = frame.current!.contentDocument!.querySelectorAll<HTMLElement>("[data-block]");
      for (const block of blocks) if (shared.has(block.dataset.block!)) block.inert = true;
    }
  }, [state, spec, editor?.selected, editor?.parts, editor?.tool, editor?.sharedFrame, !!editor, fixing, full, focusBlock]);
  useEffect(() => {
    if (state !== "ready") return;
    const doc = frame.current!.contentDocument!;
    return () => {
      for (const img of doc.querySelectorAll("img[data-upload]")) img.removeAttribute("src");
    };
  }, [state, photos]);
  useEffect(() => {
    if (state !== "ready") return;
    const doc = frame.current!.contentDocument!;
    paintSections(doc, spec);
    if (!photos) return;
    let active = true;
    const groups = new Map<string, HTMLImageElement[]>();
    for (const img of doc.querySelectorAll<HTMLImageElement>("img[data-upload]")) {
      const id = img.dataset.upload!;
      if (!/^asset_upload_[a-f0-9]{32}$/.test(id)) continue;
      groups.set(id, [...(groups.get(id) || []), img]);
    }
    groups.forEach(async (images, id) => {
      try {
        const photo = photos(id);
        const src = typeof photo === "string" ? photo : await photo;
        if (!active) return;
        for (const img of images) img.src = src;
      } catch {
        if (active)
          for (const img of images) img.alt ||= "사진을 불러오지 못했어요.";
      }
    });
    return () => {
      active = false;
    };
  }, [state, spec, photos]);
  useEffect(() => {
    if (state !== "ready" || !focusBlock) return;
    const doc = frame.current!.contentDocument!;
    const at = [...doc.querySelectorAll<HTMLElement>("[data-block]")]
      .find((node) => node.dataset.block === focusBlock);
    if (at) doc.defaultView?.scrollBy(0, at.getBoundingClientRect().top);
  }, [state, spec, focusBlock]);
  useEffect(() => {
    if (state === "missing") return onReady?.(null);
    if (state !== "ready") return;
    const page = frame.current!.contentDocument!;
    onReady?.(page);
    if (full) return;
    const watch = new ResizeObserver(() =>
      setHeight(Math.ceil(page.body.getBoundingClientRect().height)),
    );
    watch.observe(page.body);
    return () => watch.disconnect();
  }, [state, full]);
  return (
    <>
      {state === "missing" && (
        <p role="alert">화면을 그리는 파일을 받지 못했어요. 잠시 뒤 새로고침해 주세요.</p>
      )}
      <iframe
        ref={frame}
        className={"section-page" + (full ? " section-page--full" : "")}
        title={spec.siteName ?? "페이지"}
        srcDoc={FRAME}
        hidden={state === "missing"}
        style={full ? undefined : { height }}
        onLoad={() =>
          !(frame.current?.contentWindow as Frame)?.show && set("missing")
        }
      />
    </>
  );
}
