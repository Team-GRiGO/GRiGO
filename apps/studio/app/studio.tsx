"use client";
import { ReactNode, RefObject, useEffect, useRef, useState } from "react";
import { Avatar, HomeLink, nameOf } from "./logo";
import type { Founder } from "./api";
import { PromptBox } from "./prompt";

export type Tab = "me" | "site" | "data";
export type Message = {
  who: "me" | "ai";
  text: string;
  steps?: boolean;
  // 완성된 화면을 여는 카드
  card?: boolean;
  // 미리보기에서 고른 요소의 종류와 글
  about?: string;
};

// 모의 이름. 실제 로그인을 연결하면 계정 이름으로 바꾼다.

// [대화에 보이는 단계, 상단 바에 보이는 작업 상태]
export const STEPS = [
  ["화면 구조 그리기", "화면 구조 그리는 중"],
  ["색 입히기", "색 입히는 중"],
  ["글 채우기", "글 채우는 중"],
  ["버튼 연결하기", "버튼 연결하는 중"],
];
const CHIPS = [
  "어두운 색으로 바꿔줘",
  "고객 후기를 추가해줘",
  "배너 문구를 바꿔줘",
];

type TabProps = { tab: Tab; onTab: (tab: Tab) => void; locked: boolean };

function Tabs({ tab, onTab, locked }: TabProps) {
  return (
    <>
      {(
        [
          ["site", "사이트"],
          ["data", "분석"],
        ] as const
      ).map(([key, label]) => (
        <button
          className="g-tab"
          type="button"
          key={key}
          aria-current={tab === key ? "page" : undefined}
          disabled={locked}
          onClick={() => onTab(key)}
        >
          {label}
        </button>
      ))}
    </>
  );
}

// 860px 이하에서는 채팅과 화면을 하나씩 보여준다. 어느 쪽인지는 pane이 정한다.
export type Pane = "chat" | "view";

export function StudioNav({
  pane,
  onView,
  onChat,
  ready,
  founder,
  tab,
  onTab,
  locked,
  state,
  live,
  canPublish,
  onPublish,
}: TabProps & {
  pane: Pane;
  onView: () => void;
  onChat: () => void;
  // 볼 화면이 만들어졌는지
  ready: boolean;
  founder: Founder | null;
  state: string;
  live: boolean;
  canPublish: boolean;
  onPublish: () => void;
}) {
  return (
    <header className="g-nav g-nav--studio g-nav--fixed" data-pane={pane}>
      <HomeLink />
      <button className="g-back" type="button" onClick={onChat}>
        <svg
          width="18"
          height="18"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="m15 18-6-6 6-6" />
        </svg>
        채팅
      </button>
      <div className="g-tabs">
        <Tabs tab={tab} onTab={onTab} locked={locked} />
      </div>
      <div className="g-nav-right">
        {state && <div className="g-state">{state}</div>}
        {founder && (
          <button
            className="g-tab g-tab--me"
            type="button"
            aria-current={tab === "me" ? "page" : undefined}
            disabled={locked}
            onClick={() => onTab("me")}
          >
            <Avatar founder={founder} />
            <span>{nameOf(founder)}</span>
          </button>
        )}
        <button
          className={"g-btn g-open" + (ready ? " g-btn--primary" : "")}
          type="button"
          onClick={onView}
        >
          화면 보기
        </button>
        <button
          className={
            "g-btn g-publish " + (live ? "g-btn--live" : "g-btn--primary")
          }
          type="button"
          disabled={!canPublish || live}
          onClick={onPublish}
        >
          {live ? "공개 완료" : "공개하기"}
        </button>
      </div>
    </header>
  );
}

// 모의 사이트 이름과 페이지. 생성 결과에 페이지 목록이 생기면 응답 값으로 바꾼다.
const SITE = "weekend";
export const PAGES = ["메인 페이지", "상세페이지 1", "상세페이지 2"];

// 미리보기 위의 바. 860px 이하에서는 상단 바에 자리가 없어 사이트·분석 탭도 여기에 둔다.
export function ViewBar({
  pages,
  page,
  onPage,
  ...tabs
}: TabProps & {
  pages: boolean;
  page: number;
  onPage: (page: number) => void;
}) {
  return (
    <div className={"g-pages" + (pages ? "" : " g-pages--tabs")}>
      <div className="g-tabs">
        <Tabs {...tabs} />
      </div>
      {pages && <PagePicker page={page} onPage={onPage} />}
    </div>
  );
}

// 사이트 이름을 눌러 볼 페이지를 고른다.
function PagePicker({
  page,
  onPage,
}: {
  page: number;
  onPage: (page: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null),
    button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (e: Event) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    addEventListener("pointerdown", outside);
    addEventListener("focusin", outside);
    addEventListener("keydown", escape);
    return () => {
      removeEventListener("pointerdown", outside);
      removeEventListener("focusin", outside);
      removeEventListener("keydown", escape);
    };
  }, [open]);
  return (
    <div
      ref={box}
      className="g-pages-box"
      role="navigation"
      aria-label="페이지 이동"
    >
      <button
        ref={button}
        className="g-pages-btn"
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <b>{SITE}</b>
        {page > 0 && <span>{PAGES[page]}</span>}
        <svg
          width="14"
          height="14"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
      {open && (
        <ul className="g-pages-list">
          {PAGES.map((name, i) => (
            <li key={name}>
              <button
                type="button"
                aria-current={page === i ? "page" : undefined}
                onClick={() => {
                  onPage(i);
                  setOpen(false);
                  button.current?.focus();
                }}
              >
                {name}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// 이름 탭의 페이지. 들어갈 내용이 정해지면 여기에 채운다.
export function Account({ founder }: { founder: Founder | null }) {
  if (!founder) return null;
  return (
    <div className="g-account-page">
      <Avatar founder={founder} />
      <h1>{nameOf(founder)}</h1>
      <p>계정 페이지를 준비하고 있어요.</p>
    </div>
  );
}

// step: 진행 중인 단계 번호. STEPS.length면 모두 완료, -1이면 멈춤
export function Chat({
  messages,
  step,
  suggest,
  busy,
  placeholder,
  value,
  onChange,
  onSend,
  input,
  about,
  onAboutClear,
  shown,
  preview,
  onView,
}: {
  messages: Message[];
  step: number;
  suggest: boolean;
  busy: boolean;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
  onSend: (text: string) => void;
  input: RefObject<HTMLTextAreaElement | null>;
  about?: string;
  onAboutClear: () => void;
  shown: boolean;
  // 860px 이하에서만 넘긴다. PC는 화면이 바로 옆에 있다.
  preview?: ReactNode;
  onView: () => void;
}) {
  const log = useRef<HTMLDivElement>(null);
  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight });
  }, [messages, suggest, shown, !preview]);
  // 다시 만들면 단계 목록이 여러 개가 된다. 마지막 것만 진행 상태를 따른다.
  const current = messages.findLastIndex((m) => m.steps);
  const card = messages.findLastIndex((m) => m.card);
  function send() {
    const text = value.trim();
    if (!text) return false;
    onChange("");
    onSend(text);
    return true;
  }
  return (
    <section className="g-side" aria-label="채팅">
      <div ref={log} className="g-log" aria-live="polite">
        {messages.map((m, i) => (
          <div className={m.who === "me" ? "g-me" : "g-ai"} key={i}>
            {m.about && <span className="g-about">{m.about}</span>}
            {m.text}
            {preview && i === card && (
              <div className="g-card">
                <div className="g-card-shot" inert>
                  {preview}
                </div>
                <button
                  className="g-btn g-btn--md"
                  type="button"
                  onClick={onView}
                >
                  완성된 화면 보기
                </button>
              </div>
            )}
            {m.steps && (
              <ul className="g-steps">
                {STEPS.map(([label], n) => {
                  const at = i === current ? step : -1;
                  return (
                    <li
                      className={n < at ? "ok" : n === at ? "run" : undefined}
                      key={label}
                    >
                      {label}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        ))}
        {suggest && (
          <div className="g-chips">
            {CHIPS.map((text) => (
              <button
                className="g-chip"
                type="button"
                key={text}
                disabled={busy}
                onClick={() => onSend(text)}
              >
                {text}
              </button>
            ))}
          </div>
        )}
      </div>
      <PromptBox
        label="바꾸고 싶은 점"
        placeholder={placeholder}
        value={value}
        onChange={onChange}
        onSend={send}
        input={input}
        about={about}
        onAboutClear={onAboutClear}
        busy={busy}
      />
    </section>
  );
}
