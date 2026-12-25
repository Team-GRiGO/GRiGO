"use client";
import { useEffect, useState } from "react";
import type { Editor, Spec } from "@grigo/renderer";

export type Device = "pc" | "phone";
export type Tool = "select" | "text" | "ask";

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
  spec,
  setSpec,
  say,
  onAsk,
}: {
  spec?: Spec;
  setSpec: (spec: Spec) => void;
  say: (text: string) => void;
  onAsk: (id: string) => void;
}) {
  const [tool, setTool] = useState<Tool>("select"),
    [selected, setSelected] = useState(""),
    [editing, setEditing] = useState(""),
    [past, setPast] = useState<Spec[]>([]),
    [future, setFuture] = useState<Spec[]>([]);
  function clear() {
    setSelected("");
    setEditing("");
  }
  function change(next: Spec) {
    if (!spec) return;
    say("");
    setPast([...past, spec]);
    setFuture([]);
    setSpec(next);
  }
  function use(next: Tool, id: string) {
    setSelected(id);
    setEditing(next === "text" ? id : "");
    // 채팅에 담고 나면 다시 고를 수 있게 선택으로 돌아온다.
    setTool(next === "ask" && id ? "select" : next);
    if (next === "ask" && id) onAsk(id);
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
    onText: (id, text) => {
      setEditing("");
      if (!spec || !text || spec.blocks.find((b) => b.id === id)?.text === text)
        return;
      change({
        ...spec,
        blocks: spec.blocks.map((b) => (b.id === id ? { ...b, text } : b)),
      });
    },
  };
  return {
    editor,
    tool,
    clear,
    reset() {
      clear();
      setTool("select");
      setPast([]);
      setFuture([]);
    },
    // 고른 것이 있으면 바로 그 부분에 적용한다.
    pickTool: (next: Tool) => use(next, selected),
    remove() {
      if (!spec || !selected) return;
      // 이동할 곳이 없는 버튼이 남으면 공개할 때 거절된다.
      if (spec.blocks.some((b) => b.targetId === selected))
        return say(
          "이 부분으로 이동하는 버튼이 있어요. 버튼을 먼저 지워주세요.",
        );
      if (spec.blocks.length === 1)
        return say("페이지에는 내용이 하나 이상 있어야 해요.");
      change({ ...spec, blocks: spec.blocks.filter((b) => b.id !== selected) });
      clear();
    },
    canUndo: past.length > 0,
    undo() {
      const prev = past.at(-1);
      if (!prev || !spec) return;
      setPast(past.slice(0, -1));
      setFuture([spec, ...future]);
      setSpec(prev);
      clear();
      say("");
    },
    canRedo: future.length > 0,
    redo() {
      if (!future.length || !spec) return;
      setPast([...past, spec]);
      setFuture(future.slice(1));
      setSpec(future[0]);
      clear();
      say("");
    },
  };
}

function Icon({ d }: { d: string }) {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={d} />
    </svg>
  );
}

// 미리보기 아래에 떠 있는 편집 막대
export function EditBar({
  on,
  tools,
  device,
  onDevice,
}: {
  on: ReturnType<typeof useEditor>;
  // 고칠 내용이 없는 페이지에서는 PC·모바일 전환만 남긴다.
  tools: boolean;
  device: Device;
  onDevice: (device: Device) => void;
}) {
  useEffect(() => {
    if (!tools) return;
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
      if ((e.key === "Delete" || e.key === "Backspace") && on.editor.selected) {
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
      <Icon d={d} />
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
              <Icon d={d} />
            </button>
          ))}
          <i aria-hidden="true" />
          {action("지우기", TRASH, on.remove, !!on.editor.selected)}
          {action("되돌리기", UNDO, on.undo, on.canUndo)}
          {action("다시 하기", REDO, on.redo, on.canRedo)}
        </>
      )}
      <div className="g-seg" role="group" aria-label="미리보기 너비">
        {(
          [
            ["pc", "PC"],
            ["phone", "모바일"],
          ] as const
        ).map(([key, label]) => (
          <button
            type="button"
            key={key}
            aria-pressed={device === key}
            onClick={() => onDevice(key)}
          >
            {label}
          </button>
        ))}
      </div>
    </div>
  );
}
