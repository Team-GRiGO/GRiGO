"use client";
import { RefObject, useEffect, useRef, useState } from "react";

// 사용자가 보낸 요청 하나
export type Ask = {
  // 대화에서 몇 번째 메시지인지. 말풍선의 data-ask와 같다.
  at: number;
  stage: string;
  text: string;
  reply: string;
};

// 긴 대화에서 예전 요청으로 돌아가는 얇은 줄과 목록. 스크롤이 생길 때만 보인다.
export function Find({
  asks,
  log,
}: {
  asks: Ask[];
  log: RefObject<HTMLDivElement | null>;
}) {
  const [long, setLong] = useState(false),
    [now, setNow] = useState(0),
    [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null),
    rail = useRef<HTMLButtonElement>(null),
    list = useRef<HTMLDivElement>(null);
  // 목록에서 고른 요청. 직접 스크롤하기 전까지는 스크롤 위치보다 먼저 따른다.
  const picked = useRef(-1),
    // 키보드로 열면 지금 요청으로 포커스를 옮긴다.
    byKey = useRef(false),
    pointer = useRef(""),
    timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const count = asks.length;
  const shown = long && count > 1;

  useEffect(() => {
    const el = log.current;
    if (!el) return;
    picked.current = -1;
    function measure() {
      const rows = el!.querySelectorAll<HTMLElement>("[data-ask]");
      const top = el!.getBoundingClientRect().top;
      let at = 0;
      rows.forEach((row, i) => {
        if (row.getBoundingClientRect().top - top <= 60) at = i;
      });
      if (el!.scrollTop + el!.clientHeight >= el!.scrollHeight - 2)
        at = rows.length - 1;
      setNow(picked.current < 0 ? Math.max(at, 0) : picked.current);
      setLong(el!.scrollHeight > el!.clientHeight + 1);
    }
    const free = () => {
      picked.current = -1;
    };
    measure();
    // 대화 칸의 크기가 바뀌거나 안의 내용이 접히고 펼쳐질 때도 다시 잰다.
    const size = new ResizeObserver(measure);
    size.observe(el);
    const content = new MutationObserver(measure);
    content.observe(el, { childList: true, subtree: true });
    el.addEventListener("scroll", measure, { passive: true });
    for (const type of ["wheel", "touchstart", "keydown"])
      el.addEventListener(type, free, { passive: true });
    return () => {
      size.disconnect();
      content.disconnect();
      el.removeEventListener("scroll", measure);
      for (const type of ["wheel", "touchstart", "keydown"])
        el.removeEventListener(type, free);
    };
  }, [log, count]);
  useEffect(() => {
    if (!shown) setOpen(false);
  }, [shown]);
  useEffect(() => {
    if (!open) return;
    const item = list.current?.querySelector<HTMLElement>("[aria-current]");
    if (item && list.current)
      list.current.scrollTop = item.offsetTop - list.current.clientHeight / 2;
    if (byKey.current) item?.focus({ preventScroll: true });
    byKey.current = false;
    const outside = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    addEventListener("pointerdown", outside);
    return () => removeEventListener("pointerdown", outside);
  }, [open]);
  useEffect(() => () => clearTimeout(timer.current), []);

  // 스쳐 지나갈 때는 열지 않고, 줄에서 목록으로 옮겨 가는 동안에는 닫지 않는다.
  function hover(next: boolean) {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setOpen(next), next ? 100 : 200);
  }
  function go(i: number) {
    const el = log.current;
    const row = el?.querySelector<HTMLElement>(`[data-ask="${asks[i].at}"]`);
    clearTimeout(timer.current);
    if (list.current?.contains(document.activeElement)) rail.current?.focus();
    setOpen(false);
    if (!el || !row) return;
    picked.current = i;
    setNow(i);
    const calm = matchMedia("(prefers-reduced-motion:reduce)").matches;
    el.scrollTo({
      top:
        el.scrollTop +
        row.getBoundingClientRect().top -
        el.getBoundingClientRect().top -
        18,
      behavior: calm ? "auto" : "smooth",
    });
    // 어디로 왔는지 말풍선을 잠깐 라임으로 칠한다.
    const lime = getComputedStyle(row).getPropertyValue("--g-lime");
    row.animate(
      [
        { background: lime },
        { background: lime, offset: 0.8 },
        { background: getComputedStyle(row).backgroundColor },
      ],
      2000,
    );
  }
  if (!shown) return null;
  return (
    <div
      ref={root}
      className="g-find"
      onPointerEnter={(e) => e.pointerType === "mouse" && hover(true)}
      onPointerLeave={(e) => e.pointerType === "mouse" && hover(false)}
      onBlur={(e) => {
        if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget))
          setOpen(false);
      }}
      onKeyDown={(e) => {
        if (!open) return;
        if (e.key === "Escape") {
          e.stopPropagation();
          rail.current?.focus();
          return setOpen(false);
        }
        if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
        e.preventDefault();
        const items = Array.from(
          list.current?.querySelectorAll<HTMLElement>("button") ?? [],
        );
        const at = items.indexOf(document.activeElement as HTMLElement);
        const next = at < 0 ? now : at + (e.key === "ArrowDown" ? 1 : -1);
        items[Math.min(items.length - 1, Math.max(0, next))]?.focus();
      }}
    >
      <button
        ref={rail}
        className="g-find-rail"
        type="button"
        aria-label="대화 찾기"
        aria-expanded={open}
        onPointerDown={(e) => {
          pointer.current = e.pointerType;
        }}
        onClick={(e) => {
          clearTimeout(timer.current);
          byKey.current = e.detail === 0;
          // 마우스는 올리면 이미 열려 있어 눌러도 닫지 않는다.
          setOpen(!open || (e.detail > 0 && pointer.current === "mouse"));
        }}
      >
        {asks.map((a, i) => (
          <i
            key={a.at}
            className={
              (a.stage !== asks[i - 1]?.stage ? "first" : "") +
              (i === now ? " now" : "")
            }
          />
        ))}
      </button>
      {open && (
        <div
          ref={list}
          className="g-find-list"
          role="group"
          aria-label="대화 목록"
        >
          {asks.map((a, i) => (
            <div key={a.at}>
              {a.stage !== asks[i - 1]?.stage && <h3>{a.stage}</h3>}
              <button
                type="button"
                title={a.text}
                aria-current={i === now ? "true" : undefined}
                onClick={() => go(i)}
              >
                <b>{a.text}</b>
                {a.reply && <span>{a.reply}</span>}
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
