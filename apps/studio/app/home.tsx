"use client";
import { useEffect, useRef, useState } from "react";
import { Avatar, HomeLink } from "./logo";
import type { Founder } from "./api";
import { PromptBox } from "./prompt";

const EXAMPLE = "온라인으로 옷을 파는 쇼핑몰을 만들어줘";
const CHIPS = [
  ["👕 온라인 쇼핑몰", "온라인 의류 쇼핑몰을 만들고 싶어요"],
  ["☕ 카페 예약", "동네 카페 예약·주문 사이트를 만들어줘"],
  ["🎨 클래스 신청", "1:1 원데이클래스 신청 페이지가 필요해요"],
];
const INITIALS = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ";

// 한 글자를 치는 순서로 나눈다: 온 → ㅇ, 오, 온
function strokes(ch: string) {
  const n = ch.charCodeAt(0) - 0xac00;
  if (n < 0 || n > 11171) return [ch];
  const out = [
    INITIALS[Math.floor(n / 588)],
    String.fromCharCode(0xac00 + n - (n % 28)),
  ];
  if (n % 28) out.push(ch);
  return out;
}

function Typer() {
  const [text, setText] = useState(""),
    [idle, setIdle] = useState(true);
  useEffect(() => {
    let stopped = false,
      timer: ReturnType<typeof setTimeout>;
    const wait = (ms: number) =>
      new Promise<void>((done) => (timer = setTimeout(done, ms)));
    async function type() {
      while (!stopped) {
        let done = "";
        setIdle(true);
        await wait(500);
        setIdle(false);
        for (const ch of EXAMPLE) {
          for (const stroke of strokes(ch)) {
            setText(done + stroke);
            await wait(18 + Math.random() * 32);
          }
          done += ch;
          if (ch === " ") await wait(25 + Math.random() * 45);
        }
        setIdle(true);
        await wait(1800);
        setIdle(false);
        while (done) {
          done = done.slice(0, -1);
          setText(done);
          await wait(16 + Math.random() * 12);
        }
      }
    }
    type();
    // 대기 중인 타이머를 지우면 다음 단계가 실행되지 않아 반복이 끝난다.
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, []);
  return (
    <div className={"g-typer" + (idle ? " idle" : "")} aria-hidden="true">
      <span>{text}</span>
      <i />
    </div>
  );
}

export function Home({
  busy,
  founder,
  onLogin,
  onLogout,
  onStart,
}: {
  busy: boolean;
  founder: Founder | null;
  onLogin: () => void;
  onLogout: () => void;
  onStart: (prompt: string) => void;
}) {
  const [value, setValue] = useState(""),
    [focused, setFocused] = useState(false),
    [motion, setMotion] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const calm = matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setMotion(!calm.matches);
    sync();
    calm.addEventListener("change", sync);
    return () => calm.removeEventListener("change", sync);
  }, []);
  const signedIn = !!founder;
  const auto = motion && !focused && !value;
  return (
    <div className="g-home g-hero-bg">
      <header className="g-nav">
        <HomeLink />
        <div className="g-account">
          {founder && <Avatar founder={founder} />}
          <button
            className={signedIn ? "g-btn" : "g-btn g-btn--live"}
            type="button"
            onClick={signedIn ? onLogout : onLogin}
          >
            {signedIn ? "로그아웃" : "로그인"}
          </button>
        </div>
      </header>
      <div className="g-home-intro">
        <h1 className="g-display">
          말 한마디로
          <br />
          <em>홈페이지</em>를 만들어보세요
        </h1>
        <p className="g-home-sub">
          지금 바로 아이디어만 말해보세요.
          <br />
          코딩 지식 없이 만들고, 공개하고, 분석까지
        </p>
      </div>
      <PromptBox
        label="어떤 홈페이지를 만들고 싶으세요?"
        placeholder="어떤 홈페이지를 만들고 싶으세요?"
        value={value}
        onChange={setValue}
        onSend={() => {
          onStart(value.trim() || EXAMPLE);
          return true;
        }}
        busy={busy}
        onBlocked={signedIn ? undefined : onLogin}
        typer={auto && <Typer />}
        onFocusChange={setFocused}
        input={input}
      >
        {CHIPS.map(([label, prompt]) => (
          <button
            className="g-chip"
            type="button"
            key={label}
            onClick={() => {
              setValue(prompt);
              input.current?.focus();
            }}
          >
            {label}
          </button>
        ))}
      </PromptBox>
    </div>
  );
}
