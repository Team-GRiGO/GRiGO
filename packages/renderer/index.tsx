"use client";
import { useRef } from "react";
export type Block = {
  id: string;
  type: string;
  text: string;
  targetId?: string;
};
export type Spec = {
  blocks: Block[];
  schemaVersion: number;
  pageType?: string;
};
export const offline = process.env.NEXT_PUBLIC_OFFLINE === "1";
export function Brand() {
  return (
    <div className="brand">
      GR<span>i</span>GO <small> / {offline ? "FE MOCK" : "LOCAL MOCK"}</small>
    </div>
  );
}
export function Landing({
  spec,
  edit,
  label = "INTRO",
  onApply,
}: {
  spec: Spec;
  edit?: (s: Spec) => void;
  label?: string;
  onApply?: () => void;
}) {
  const from = useRef(-1);
  const container = useRef<HTMLElement>(null);
  function move(to: number) {
    if (!edit || from.current < 0) return;
    const blocks = [...spec.blocks];
    blocks.splice(to, 0, blocks.splice(from.current, 1)[0]);
    from.current = -1;
    edit({ ...spec, blocks });
  }
  return (
    <section className="landing" ref={container}>
      <div className="poster">
        <b>
          WEEKEND
          <br />
          CLASS
        </b>
        <span>{label}</span>
        <div className="orbit" />
      </div>
      {spec.blocks.map((b, i) => (
        <div
          key={b.id}
          data-block={b.id}
          className={edit ? "editable" : ""}
          draggable={!!edit}
          onDragStart={() => (from.current = i)}
          onDragEnd={() => (from.current = -1)}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            move(i);
          }}
        >
          {edit && (
            <button
              className="handle"
              title="아래로 이동"
              onClick={() => {
                from.current = i;
                move((i + 1) % spec.blocks.length);
              }}
            >
              ↕
            </button>
          )}
          {b.type === "heading" ? (
            edit ? (
              <input
                aria-label="제목"
                value={b.text}
                maxLength={400}
                onChange={(e) =>
                  edit({
                    ...spec,
                    blocks: spec.blocks.map((x) =>
                      x.id === b.id ? { ...x, text: e.target.value } : x,
                    ),
                  })
                }
              />
            ) : (
              <h2>{b.text}</h2>
            )
          ) : b.type === "button" ? (
            <button
              className="primary"
              onClick={() =>
                b.targetId
                  ? Array.from(
                      container.current!.querySelectorAll<HTMLElement>(
                        "[data-block]",
                      ),
                    )
                      .find((x) => x.dataset.block === b.targetId)
                      ?.scrollIntoView({ behavior: "smooth" })
                  : onApply?.()
              }
            >
              {b.text} ↗
            </button>
          ) : (
            <p>{b.text}</p>
          )}
        </div>
      ))}
    </section>
  );
}
