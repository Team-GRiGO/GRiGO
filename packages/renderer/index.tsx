"use client";
import { useEffect, useRef, useState } from "react";
import { Sections } from "./sections";
export type Block = {
  id: string;
  type: string;
  text: string;
  targetId?: string;
  // 섹션 페이지(schemaVersion 2)에만 있다. 이때는 text가 없다.
  variant?: string;
  props?: Record<string, unknown>;
  // 창업자가 뺀 부분. 이름은 section-parts.js가 붙인다.
  hidden?: string[];
  background?: "white" | "gray" | "tint" | `#${string}`;
};
export type Spec = {
  blocks: Block[];
  schemaVersion: number;
  links?: SiteLink[];
  pageType?: string;
  siteName?: string;
  // 섹션 페이지에만 있다.
  theme?: string;
  tone?: string;
  font?: string;
  fill?: string;
  space?: string;
  brandColor?: string;
  set?: "photo";
  form?: FormConfig;
};
export type PageKind = "article" | "list" | "detail" | "feature";
export type LinkTarget =
  | { kind: "section"; sectionId: string }
  | { kind: "page"; pageId: string }
  | { kind: "item"; pageId: string; itemId: string }
  | { kind: "feature"; feature: "apply" | "booking" };
export type SiteLink = { id: string; label: string; target: LinkTarget };
// 서버의 추가 페이지 경로 규칙과 맞춘다. xn-- 접두사 제한은 호스트명에만 적용한다.
export const validPagePath = (path: string) => typeof path === "string" &&
  /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(path) &&
  !["assets", "sections", "api", "static", "sites", "v1", "auth"].includes(path);
// 방문자가 채우는 신청 폼. 형식은 packages/sitespec의 FormConfig다.
export type FormConfig = {
  title: string;
  purpose: string;
  submitLabel: string;
  doneMessage: string;
  fields: {
    id: string;
    type: "text" | "long" | "phone" | "email" | "choice";
    label: string;
    required: boolean;
    options?: string[];
  }[];
};
export { Apply } from "./apply";
export { actionColors, isHex, inkFor, backgroundOf } from "./appearance";
export { SectionPhotos } from "./sections";
export { moment, when } from "./when";
export { Sections };
export const isSections = (spec: Spec) => spec.schemaVersion === 2;
// 서버는 필드 순서가 다를 수 있어 값만 비교한다.
export const contentOf = (s: Spec) =>
  JSON.stringify([
    [s.siteName, s.theme, s.tone, s.font, s.brandColor, s.fill, s.space, ...(s.set ? [s.set] : [])],
    s.blocks.map((b) => [b.id, b.type, b.text, b.targetId, b.variant, b.props, b.hidden,
      ...(b.background ? [b.background] : [])]),
    s.form && [
      [s.form.title, s.form.purpose, s.form.submitLabel, s.form.doneMessage],
      s.form.fields.map((f) => [f.id, f.type, f.label, f.required, f.options]),
    ],
    ...(s.links?.length ? [s.links.map(({ id, label, target }) => [
      id, label, target.kind,
      target.kind === "section" ? target.sectionId :
        target.kind === "feature" ? target.feature : target.pageId,
      target.kind === "item" ? target.itemId : undefined,
    ])] : []),
  ]);
// 방문 집계와 같은 순서로 섹션 제목을 찾고 두 줄은 공백으로 잇는다.
export function textOf(b: Block) {
  if (!b.props) return b.text;
  for (const group of [b.props, b.props.heading, b.props.lead]) {
    if (!group || typeof group !== "object" || !("title" in group)) continue;
    const { title } = group;
    if (typeof title === "string" && title.trim()) return title;
    if (!title || typeof title !== "object") continue;
    const { line1, line2 } = title as Record<string, unknown>;
    const words = [line1, line2].filter((part) => typeof part === "string" && part.trim());
    if (words.length) return words.join(" ");
  }
  return "";
}
export const offline = process.env.NEXT_PUBLIC_OFFLINE === "1";
// 제작 화면에서만 넘긴다. 없으면 공개 화면처럼 보여주기만 한다.
// 섹션 안에서 고른 부분. name은 "섹션 id/부분 이름", text는 그 부분의 글이다.
// last는 고른 것을 모두 빼면 그 섹션이 비는지다.
export type Part = { name: string; kind: string; text: string; last?: boolean };
export type Editor = {
  // 메인 페이지의 메뉴와 하단 정보를 이어받은 페이지에서는 본문만 편집한다.
  sharedFrame?: boolean;
  selected: string;
  editing: string;
  change: (spec: Spec) => void;
  onPick: (id: string) => void;
  onEdit: (id: string) => void;
  // 취소했거나 비었으면 빈 문자열. path는 섹션 안에서 그 글이 있는 자리다.
  onText: (id: string, text: string, path?: (string | number)[]) => void;
  tool?: string;
  // 고른 부분. "섹션 id/부분 이름"이고, 섹션 전체면 이름이 비어 있다.
  parts?: string[];
  onParts?: (parts: Part[]) => void;
  // 고른 것을 모두 빼면 비는 섹션들
  onLast?: (ids: string[]) => void;
  // 이 섹션에서 뺀 부분을 모두 다시 넣는다.
  onRestore?: (id: string) => void;
  // 섹션을 to의 자리로 옮긴다.
  onMove: (id: string, to: string) => void;
};
// 누른 자리의 글자 번호. 글자가 아닌 곳을 눌렀으면 undefined
function letterAt(x: number, y: number, text: string) {
  const at = document.caretPositionFromPoint?.(x, y);
  const range = at ? undefined : document.caretRangeFromPoint?.(x, y);
  const node = at?.offsetNode ?? range?.startContainer;
  return node?.nodeValue === text
    ? (at?.offset ?? range?.startOffset)
    : undefined;
}
// 보이던 글과 같은 요소 안에서 고친다. 숨긴 글이 크기를 잡고 입력칸이 그 위에 겹친다.
function TextEdit({
  block,
  caret = 400,
  onDone,
}: {
  block: Block;
  caret?: number;
  onDone: (text: string) => void;
}) {
  const [text, setText] = useState(block.text);
  const input = useRef<HTMLTextAreaElement>(null),
    done = useRef(false);
  useEffect(() => {
    input.current?.focus();
    input.current?.setSelectionRange(caret, caret);
    // 열 때 한 번만 커서를 놓는다.
  }, []);
  function finish(value: string) {
    if (done.current) return;
    done.current = true;
    onDone(value.trim());
  }
  const Tag =
    block.type === "heading" ? "h2" : block.type === "button" ? "span" : "p";
  return (
    <Tag className={"edit-text " + block.type}>
      <span className="edit-area">
        {/* 끝에 빈칸을 쳐도 줄이 맞도록 폭 없는 글자를 붙인다. */}
        <span aria-hidden="true">{text + "\u200b"}</span>
        <textarea
          ref={input}
          aria-label={
            block.type === "heading"
              ? "제목"
              : block.type === "button"
                ? "버튼 글"
                : "글"
          }
          rows={1}
          maxLength={400}
          value={text}
          // 출력 규격은 꺾쇠를 거절하고 화면은 줄바꿈을 보여주지 않는다.
          onChange={(e) =>
            setText(e.target.value.replace(/[<>]/g, "").replace(/\n/g, " "))
          }
          onBlur={() => finish(text)}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing || e.keyCode === 229) return;
            if (e.key === "Escape") finish("");
            if (e.key === "Enter") {
              e.preventDefault();
              finish(text);
            }
          }}
        />
      </span>
      {block.type === "button" && " ↗"}
    </Tag>
  );
}
// 고치는 중인 부분을 두르는 틀. 진행 상황은 대화가 알려주므로 낭독기에서는 숨긴다.
const Frame = ({ page }: { page?: boolean }) => (
  <span
    className={"g-frame" + (page ? " g-frame--page" : "")}
    aria-hidden="true"
  >
    <b>고치는 중</b>
  </span>
);
type Props = {
  spec: Spec;
  editor?: Editor;
  // AI가 고치는 동안 넘긴다. 편집 화면의 자리는 그대로 두고 아무것도 누를 수 없다. id가 없으면 페이지 전체를 고친다.
  fixing?: { id?: string };
  label?: string;
  onApply?: () => void;
};
export function Landing(props: Props) {
  return isSections(props.spec) ? <Sections {...props} /> : <Blocks {...props} />;
}
function Blocks({
  spec,
  editor,
  fixing,
  label = "INTRO",
  onApply,
}: Props) {
  const from = useRef(-1),
    caret = useRef<number | undefined>(undefined);
  const container = useRef<HTMLElement>(null);
  function move(to: number) {
    const at = from.current;
    from.current = -1;
    // 제자리에 놓은 것은 고친 것이 아니다.
    if (!editor || at < 0 || at === to) return;
    const blocks = [...spec.blocks];
    blocks.splice(to, 0, blocks.splice(at, 1)[0]);
    editor.change({ ...spec, blocks });
  }
  // 만드는 화면에서는 버튼이 동작하지 않는다.
  function press(b: Block) {
    if (editor || fixing) return;
    if (!b.targetId || (spec.form && b.targetId === "open-apply")) return onApply?.();
    Array.from(container.current!.querySelectorAll<HTMLElement>("[data-block]"))
      .find((x) => x.dataset.block === b.targetId)
      ?.scrollIntoView({ behavior: "smooth" });
  }
  return (
    <section className="landing" ref={container}>
      <div className="poster">
        {spec.siteName && <b>{spec.siteName}</b>}
        {label && label !== spec.siteName && <span>{label}</span>}
        <div className="orbit" />
      </div>
      {spec.blocks.map((b, i) => (
        <div
          key={b.id}
          data-block={b.id}
          className={
            editor || fixing
              ? "editable" + (editor?.selected === b.id ? " picked" : "")
              : ""
          }
          draggable={!!editor && editor.editing !== b.id}
          tabIndex={editor ? 0 : undefined}
          onClick={(e) => {
            if (!editor || editor.editing === b.id) return;
            caret.current = letterAt(e.clientX, e.clientY, b.text);
            editor.onPick(b.id);
          }}
          onDoubleClick={() => {
            if (editor && editor.editing !== b.id) editor.onEdit(b.id);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && e.target === e.currentTarget) {
              e.preventDefault();
              caret.current = undefined;
              editor?.onPick(b.id);
            }
          }}
          onDragStart={() => (from.current = i)}
          onDragEnd={() => (from.current = -1)}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            move(i);
          }}
        >
          {editor && (
            <button
              className="handle"
              title="아래로 이동"
              onClick={(e) => {
                e.stopPropagation();
                from.current = i;
                move((i + 1) % spec.blocks.length);
              }}
              // 연달아 눌러도 글 고치기가 열리지 않게 한다.
              onDoubleClick={(e) => e.stopPropagation()}
            >
              ↕
            </button>
          )}
          {editor?.editing === b.id ? (
            <TextEdit
              block={b}
              caret={caret.current}
              onDone={(text) => editor.onText(b.id, text)}
            />
          ) : b.type === "heading" ? (
            <h2>{b.text}</h2>
          ) : b.type === "button" ? (
            <button
              className="primary"
              tabIndex={editor || fixing ? -1 : undefined}
              onClick={() => press(b)}
            >
              {b.text} ↗
            </button>
          ) : (
            <p>{b.text}</p>
          )}
          {fixing?.id === b.id && <Frame />}
        </div>
      ))}
      {fixing && !fixing.id && <Frame page />}
    </section>
  );
}
