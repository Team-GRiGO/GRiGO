"use client";
import { Dispatch, SetStateAction, useEffect, useMemo, useState } from "react";
import { isSections, type Editor, type Part, type Spec } from "@grigo/renderer";
import { Icon } from "./icons";
import { Segment } from "./segment";
import { Appearance } from "./appearance";
import { framing } from "./shared-frame";

export type Device = "pc" | "phone";
const DEVICES = [
  ["pc", "PC"],
  ["phone", "모바일"],
] as const;
// 페이지 내용과 그 내용을 만든 작업. 서버는 셋이 맞아야 공개와 수정을 받으므로 늘 함께 바꾼다.
export type Draft = { baseRelease?: string; spec: Spec; jobId: string; revision: number };
// 자리를 바꾸거나 지우지 않는 섹션. 서버도 같은 것을 막는다.
const FIXED = /^(SiteHeader|SiteFooter|Hero|SlideHero)/;
// 고른 부분이 든 섹션
const idOf = (p: { name: string }) => p.name.slice(0, p.name.indexOf("/"));
// 섹션 안의 글 하나만 바꾼 사본
function put(node: unknown, [key, ...rest]: (string | number)[], text: string): unknown {
  if (key === undefined) return text;
  if (Array.isArray(node))
    return node.map((x, i) => (i === Number(key) ? put(x, rest, text) : x));
  const own = node as Record<string, unknown>;
  return { ...own, [key]: put(own[key], rest, text) };
}
type Tool = "select" | "text" | "ask";

const TOOLS = [
  [
    "select",
    "선택",
    "M4.037 4.688a.495.495 0 0 1 .651-.651l16 6.5a.5.5 0 0 1-.063.947l-6.124 1.58a2 2 0 0 0-1.438 1.435l-1.579 6.126a.5.5 0 0 1-.947.063z",
  ],
  [
    "text",
    "글 고치기",
    "M12 4v16M4 7V5a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v2M9 20h6",
  ],
  ["ask", "AI에게 요청", "M7.9 20A9 9 0 1 0 4 16.1L2 22Z"],
] as const;
const TRASH =
  "M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M10 11v6M14 11v6";
const UNDO =
  "M9 14 4 9l5-5M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5 5.5 5.5 0 0 1-5.5 5.5H11";
const REDO =
  "m15 14 5-5-5-5M20 9H9.5A5.5 5.5 0 0 0 4 14.5 5.5 5.5 0 0 0 9.5 20H13";

// 메인 페이지 편집 상태. 되돌리기 기록은 새로 만들거나 새로고침하면 사라진다.
export function useEditor({
  draft,
  setDraft,
  busy,
  say,
  onAsk,
}: {
  draft?: Draft;
  setDraft: Dispatch<SetStateAction<Draft | undefined>>;
  // 공개를 기다리는 중
  busy: boolean;
  say: (text: string) => void;
  onAsk: (id: string) => void;
}) {
  const [tool, setTool] = useState<Tool>("select"),
    [selected, setSelected] = useState(""),
    [editing, setEditing] = useState(""),
    // 섹션 안에서 고른 부분들
    [chosen, setChosen] = useState<Part[]>([]),
    [past, setPast] = useState<Draft[]>([]),
    [future, setFuture] = useState<Draft[]>([]);
  const spec = draft?.spec;
  // 미리보기는 이 배열이 바뀔 때마다 선택 표시를 다시 그린다.
  const parts = useMemo(() => chosen.map((p) => p.name), [chosen]);
  // 글이 있으면 그 글로, 사진처럼 글이 없으면 종류로 부른다. 글 없는 같은 종류가 여럿일 때만 번호를 붙인다.
  const picks = chosen.map((p, i) => {
    if (p.text)
      return { ...p, label: p.kind === "텍스트" ? p.text : `${p.kind} · ${p.text}` };
    const same = chosen.filter((x) => !x.text && x.kind === p.kind);
    return {
      ...p,
      label: same.length > 1 ? `${p.kind} ${same.indexOf(chosen[i]) + 1}` : p.kind,
    };
  });

  // 공개 결과는 지금 초안의 작업에 반영된다. 기다리는 동안 다른 작업의 초안으로 옮겨 가지 않게 한다.
  const reachable = (to?: Draft) =>
    !!to && !(busy && to.jobId !== draft?.jobId);
  function clear() {
    setSelected("");
    setEditing("");
    setChosen([]);
  }
  function replace(next: Draft) {
    if (!draft) return;
    say("");
    setPast([...past, draft]);
    setFuture([]);
    setDraft(next);
  }
  function travel(to: Draft | undefined, before: Draft[], after: Draft[]) {
    if (!to || !reachable(to)) return;
    setPast(before);
    setFuture(after);
    setDraft(to);
    clear();
    say("");
  }
  const change = (next: Spec) => draft && replace({ ...draft, spec: next });
  function use(next: Tool, id: string) {
    setSelected(id);
    setChosen([]);
    setEditing(next === "text" ? id : "");
    // 채팅에 담고 나면 다시 고를 수 있게 선택으로 돌아온다.
    setTool(next === "ask" && id ? "select" : next);
    if (next === "ask" && id) onAsk(id);
  }
  // 고른 부분을 한 번에 뺀다. 내용은 지우지 않아 되돌리거나 다시 넣을 수 있다.
  function hide() {
    if (!spec) return;
    // 안의 것을 모두 빼면 빈 섹션을 남기지 않고 섹션째 지운다. 메뉴, 첫 화면, 푸터는 지우지 못해 하나는 남긴다.
    const empty = chosen.filter((p) => p.last).map(idOf);
    if (spec.blocks.some((b) => empty.includes(b.id) && FIXED.test(b.type)))
      return say("메뉴와 첫 화면, 맨 아래에는 내용이 하나 이상 있어야 해요.");
    const whole = [...empty, ...chosen.filter((p) => p.name.endsWith("/")).map(idOf)];
    const blocks = spec.blocks
      .filter((b) => !whole.includes(b.id))
      .map((b) => {
        const own = parts
          .filter((p) => p.startsWith(b.id + "/"))
          .map((p) => p.slice(b.id.length + 1));
        return own.length
          ? { ...b, hidden: [...new Set([...(b.hidden ?? []), ...own])] }
          : b;
      });
    if (!blocks.some((b) => !FIXED.test(b.type)))
      return say("페이지에는 내용이 하나 이상 있어야 해요.");
    change({ ...spec, blocks });
    say(`${parts.length}개를 뺐어요. 되돌리기를 누르면 다시 나와요.`);
    clear();
  }
  const editor: Editor = {
    selected,
    editing,
    change,
    onPick: (id) => use(tool, id),
    onEdit: (id) => {
      setSelected(id);
      setEditing(id);
    },
    tool,
    parts,
    onParts: (next) => {
      const ids = [
        ...new Set(next.map((p) => p.name.slice(0, p.name.indexOf("/")))),
      ];
      setEditing("");
      // 섹션 하나를 통째로 고른 것은 섹션을 누른 것과 같다.
      setSelected(ids.length === 1 ? ids[0] : "");
      setChosen(next.length === 1 && next[0].name.endsWith("/") ? [] : next);
    },
    onLast: (ids) =>
      setChosen((now) =>
        now.every((p) => !!p.last === ids.includes(idOf(p)))
          ? now
          : now.map((p) => ({ ...p, last: ids.includes(idOf(p)) })),
      ),
    onRestore: (id) => {
      if (!spec) return;
      change({
        ...spec,
        blocks: spec.blocks.map(({ hidden, ...b }) =>
          b.id === id || !hidden ? b : { ...b, hidden },
        ),
      });
    },
    onMove: (id, to) => {
      if (!spec) return;
      const blocks = [...spec.blocks];
      const [from, at] = [id, to].map((x) => blocks.findIndex((b) => b.id === x));
      if (from < 0 || at < 0) return;
      blocks.splice(at, 0, ...blocks.splice(from, 1));
      change({ ...spec, blocks });
    },
    onText: (id, text, path) => {
      setEditing("");
      if (spec && path) {
        const blocks = spec.blocks.map((b) =>
          b.id === id
            ? { ...b, props: put(b.props, path, text) as typeof b.props }
            : b,
        );
        if (text && JSON.stringify(blocks) !== JSON.stringify(spec.blocks))
          change({ ...spec, blocks });
        return;
      }
      if (!spec || !text || spec.blocks.find((b) => b.id === id)?.text === text)
        return;
      change({
        ...spec,
        blocks: spec.blocks.map((b) => (b.id === id ? { ...b, text } : b)),
      });
    },
  };
  return {
    spec,
    editor,
    tool,
    clear,
    select: setSelected,
    // AI가 고친 결과로 바꾼다. 되돌리면 고치기 전의 작업으로 함께 돌아간다.
    replace,
    // 서버는 공개할 때마다 그 작업의 revision을 올리고, 다른 작업의 초안은 더 받지 않는다.
    // 같은 작업의 기록은 새 번호로 맞추고 다른 작업의 기록은 지운다.
    published(jobId: string) {
      const bump = (d: Draft) => ({ ...d, baseRelease: undefined, revision: d.revision + 1 });
      const own = (list: Draft[]) =>
        list.filter((d) => d.jobId === jobId).map(bump);
      setDraft((now) => (now?.jobId === jobId ? bump(now) : now));
      setPast(own);
      setFuture(own);
    },
    reset() {
      clear();
      setTool("select");
      setPast([]);
      setFuture([]);
    },
    picks,
    unpick: (name: string) =>
      editor.onParts?.(chosen.filter((p) => p.name !== name)),
    // 고른 것이 있으면 바로 그 부분에 적용한다.
    pickTool: (next: Tool) =>
      // 여러 부분을 골랐으면 고른 채로 채팅을 연다.
      next === "ask" && chosen.length ? onAsk("") : use(next, selected),
    // 고치지 못했을 때 고른 부분을 다시 고른다.
    pick: (next: Part[]) => editor.onParts?.(next),
    remove() {
      if (!spec) return;
      if (parts.length) return hide();
      if (!selected) return;
      // 이동할 곳이 없는 버튼이 남으면 공개할 때 거절된다.
      if (spec.blocks.some((b) => b.targetId === selected))
        return say(
          "이 부분으로 이동하는 버튼이 있어요. 버튼을 먼저 지워주세요.",
        );
      if (isSections(spec)) {
        const body = spec.blocks.filter((b) => !FIXED.test(b.type));
        if (!body.some((b) => b.id === selected))
          return say("맨 위 메뉴와 첫 화면, 맨 아래 정보는 지울 수 없어요.");
        if (body.length === 1)
          return say("페이지에는 내용이 하나 이상 있어야 해요.");
      }
      if (spec.blocks.length === 1)
        return say("페이지에는 내용이 하나 이상 있어야 해요.");
      change({ ...spec, blocks: spec.blocks.filter((b) => b.id !== selected) });
      clear();
    },
    canUndo: reachable(past.at(-1)),
    undo: () =>
      draft && travel(past.at(-1), past.slice(0, -1), [draft, ...future]),
    canRedo: reachable(future[0]),
    redo: () => draft && travel(future[0], [...past, draft], future.slice(1)),
  };
}

// 미리보기 아래에 떠 있는 편집 막대
export function EditBar({
  on,
  site,
  sharedPreview,
  tools,
  device,
  onDevice,
}: {
  on: ReturnType<typeof useEditor>;
  site: string;
  sharedPreview?: Spec;
  // 편집할 수 없거나 생성·수정·공개 중이면 PC·모바일 전환만 남긴다.
  tools: boolean;
  device: Device;
  onDevice: (device: Device) => void;
}) {
  const [preview, setPreview] = useState<Spec>();
  const available = tools && on.spec && isSections(on.spec) &&
    on.spec.blocks.some((b) => !sharedPreview || !framing(b));
  const open = available && preview && preview === on.spec;
  useEffect(() => {
    if (!open) setPreview(undefined);
  }, [open]);
  useEffect(() => {
    if (!tools || open) return;
    function key(e: KeyboardEvent) {
      const at = e.target as HTMLElement;
      // 글을 쓰는 중에는 입력칸의 기본 동작을 그대로 둔다.
      if (e.isComposing || at.closest("input, textarea")) return;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) on.redo();
        else on.undo();
        return;
      }
      if (at !== document.body && !at.closest(".g-sheet")) return;
      if (e.key === "Escape") on.clear();
      if (
        (e.key === "Delete" || e.key === "Backspace") &&
        (on.editor.selected || on.editor.parts?.length)
      ) {
        e.preventDefault();
        on.remove();
      }
    }
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  });
  const action = (
    label: string,
    d: string,
    run: () => void,
    enabled: boolean,
  ) => (
    <button
      type="button"
      title={label}
      aria-label={label}
      disabled={!enabled}
      onClick={run}
    >
      <Icon size={18} weight={2} d={d} />
    </button>
  );
  return (
    <div
      className={"g-edit" + (tools ? "" : " g-edit--view")}
      role="toolbar"
      aria-label="편집 도구"
    >
      {tools && (
        <>
          {TOOLS.map(([key, label, d]) => (
            <button
              type="button"
              key={key}
              title={label}
              aria-label={label}
              aria-pressed={on.tool === key}
              className={key === "ask" ? "g-edit-ask" : undefined}
              onClick={() => on.pickTool(key)}
            >
              <Icon size={18} weight={2} d={d} />
            </button>
          ))}
          {available && action(
            "색과 사진 바꾸기",
            "M12 3a9 9 0 1 0 0 18c3 0-.5-5 3-5h2a5 5 0 0 0 5-5c0-4-5-8-10-8ZM7 13h.1M9 8h.1M14 7h.1M18 11h.1",
            () => setPreview(on.spec),
            true,
          )}
          {open && <Appearance
            key={site}
            site={site}
            original={preview}
            sharedPreview={sharedPreview}
            selected={on.editor.selected}
            close={() => setPreview(undefined)}
            apply={on.editor.change}
          />}
          <i aria-hidden="true" />
          {!!on.editor.parts?.length && (
            <span className="g-edit-count" role="status">
              {on.editor.parts.length}개 골랐어요
            </span>
          )}
          {action(
            "지우기",
            TRASH,
            on.remove,
            !!(on.editor.selected || on.editor.parts?.length),
          )}
          {action("되돌리기", UNDO, on.undo, on.canUndo)}
          {action("다시 하기", REDO, on.redo, on.canRedo)}
        </>
      )}
      <Segment
        label="미리보기 너비"
        options={DEVICES}
        value={device}
        onPick={onDevice}
      />
    </div>
  );
}
