"use client";
import { CreditPanel } from "./credits";
import { useEffect, useRef, useState } from "react";
import { Avatar, nameOf, HomeLink } from "./logo";
import { LOGOUT_FAILED, type Founder } from "./api";
import { Confirm } from "./confirm";
import { DOWN, Icon } from "./icons";
import { usePopup } from "./popup";
import { PromptBox } from "./prompt";
import { PolicyLinks } from "./policy-links";
import { lines } from "./questions";
import { FINDING, RetryButton } from "./studio";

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

// 로그인한 계정의 메뉴. 사진·이름·∨를 누르면 펼쳐진다.
function AccountMenu({
  founder,
  hasDraft,
  onMySite,
  onAccount,
  onLogout,
}: {
  founder: Founder;
  hasDraft: boolean;
  onMySite: () => void;
  onAccount: () => void;
  onLogout: () => void;
}) {
  const { open, setOpen, box, button } = usePopup();
  const pick = (action: () => void) => () => {
    setOpen(false);
    action();
  };
  return (
    <div ref={box} className="g-user">
      <button
        ref={button}
        className="g-user-btn"
        type="button"
        aria-expanded={open}
        aria-label={nameOf(founder) + " 계정 메뉴"}
        onClick={() => setOpen(!open)}
      >
        <Avatar founder={founder} />
        <span>{nameOf(founder)}</span>
        <Icon d={DOWN} />
      </button>
      {open && (
        <ul className="g-user-list">
          {/* 이 탭에 만들던 초안이 있을 때만 보인다. */}
          {hasDraft && (
            <li>
              <button
                type="button"
                className="g-user-go"
                onClick={pick(onMySite)}
              >
                내 사이트 가기
              </button>
            </li>
          )}
          <li>
            <button type="button" onClick={pick(onAccount)}>
              계정
            </button>
          </li>
          <li className="g-user-line" aria-hidden="true" />
          <li>
            <button type="button" onClick={pick(onLogout)}>
              로그아웃
            </button>
          </li>
        </ul>
      )}
    </div>
  );
}

export function Home({
  busy,
  founder,
  session,
  finding,
  hasDraft,
  restored = "",
  onRetry,
  onLogin,
  onLogout,
  onMySite,
  onAccount,
  onStart,
}: {
  busy: boolean;
  founder: Founder | null;
  // ready가 아닐 때 founder의 null은 비로그인이 아니라 아직 모르는 것이다.
  session: "checking" | "failed" | "ready";
  // 비어 있지 않으면 서버에 만들던 초안이 있는지 아직 모르는 것이라 보내지 않는다.
  finding: "" | "checking" | "failed";
  hasDraft: boolean;
  // 다시 로그인하기 전에 보낸 요청. 입력창이 비어 있을 때만 돌려놓는다.
  restored?: string;
  onRetry: () => Promise<void>;
  onLogin: () => void;
  onLogout: () => Promise<void>;
  onMySite: () => void;
  onAccount: () => void;
  onStart: (prompt: string, files: File[]) => void;
}) {
  const [value, setValue] = useState(""),
    [focused, setFocused] = useState(false),
    [motion, setMotion] = useState(false),
    [retrying, retry] = useState(false),
    [stuck, setStuck] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null),
    // 새로 만들기 전에 묻는 팝업과, 그동안 기다리는 요청 문장
    ask = useRef<HTMLDialogElement>(null),
    pending = useRef({ text: "", files: [] as File[] });
  useEffect(() => {
    const calm = matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setMotion(!calm.matches);
    sync();
    calm.addEventListener("change", sync);
    return () => calm.removeEventListener("change", sync);
  }, []);
  useEffect(() => {
    if (restored) setValue((now) => (now.trim() ? now : restored));
  }, [restored]);
  const known = !!founder || session === "ready";
  const trouble = stuck
    ? LOGOUT_FAILED
    : !known && session === "failed"
      ? "로그인 상태를 확인하지 못했어요. 잠시 후 다시 시도해 주세요."
      : "";
  const auto = motion && !focused && !value;
  const again = () => {
    retry(true);
    onRetry().finally(() => retry(false));
  };
  return (
    <>
      <div className="g-home g-hero-bg" id="start">
        <header className="g-nav">
          <HomeLink />
          <div className="g-home-links">
            <a href="#intro">서비스 소개</a>
            <a className="g-btn" href={founder?.siteId ? `/marketplace?site=${encodeURIComponent(founder.siteId)}` : "/marketplace"}>마켓</a>
            <a href="#pricing">요금제</a>
          </div>
          <div className="g-account">
            {founder ? (
              <AccountMenu
                founder={founder}
                hasDraft={hasDraft}
                onMySite={onMySite}
                onAccount={onAccount}
                onLogout={() => {
                  setStuck(false);
                  onLogout().catch(() => setStuck(true));
                }}
              />
            ) : session === "failed" ? (
              <RetryButton
                checking={retrying}
                onClick={() => {
                  retry(true);
                  onRetry().finally(() => retry(false));
                }}
              />
            ) : session === "ready" ? (
              <button
                className="g-btn g-btn--live"
                type="button"
                onClick={onLogin}
              >
                로그인
              </button>
            ) : null}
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
          {founder?.siteId && (
            <CreditPanel
              compact
              site={founder.siteId.replace(/^founder-/, "")}
            />
          )}
        </div>
        <PromptBox
          label="어떤 홈페이지를 만들고 싶으세요?"
          placeholder="어떤 홈페이지를 만들고 싶으세요?"
          value={value}
          onChange={setValue}
          onSend={(files) => {
            const text = value.trim() || EXAMPLE;
            // 만들던 초안이 있으면 덮어쓰기 전에 한 번 묻는다. 입력한 문장은 그대로 둔다.
            if (hasDraft) {
              pending.current = { text, files };
              ask.current?.showModal();
              return false;
            }
            onStart(text, files);
            return true;
          }}
          // 로그인 상태를 알기 전에는 글만 쓸 수 있고 보내지 않는다.
          busy={busy || !known || !!finding}
          onBlocked={known && !founder ? onLogin : undefined}
          attachable={known}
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
        <div className="g-home-info g-home-note">
          {trouble && (
            <p className="g-home-error g-lines" role="alert">
              {lines(trouble)}
            </p>
          )}
          {finding === "checking" && (
            <p className="g-wait" role="status">
              {FINDING}
            </p>
          )}
          {finding === "failed" && (
            <>
              <p className="g-home-error g-lines" role="alert">
                {lines(
                  "만들던 사이트가 있는지 확인하지 못했어요. 다시 시도한 뒤 만들어 주세요.",
                )}
              </p>
              <RetryButton plain checking={retrying} onClick={again} />
            </>
          )}
          <PolicyLinks />
        </div>
        <Confirm
          pop={ask}
          title="새로 만들까요?"
          cancel="내 사이트 가기"
          onCancel={onMySite}
          action="새로 만들기"
          onAction={() => {
            ask.current?.close();
            setValue("");
            onStart(pending.current.text, pending.current.files);
          }}
        >
          <p>
            지금 만들던 사이트가 새 사이트로 바뀌어요.
            <br />
            이어서 고치려면 ‘내 사이트 가기’를 눌러 주세요.
          </p>
        </Confirm>
      </div>
      <section className="g-offer" id="intro" aria-labelledby="intro-title">
        <h2 id="intro-title">만들고, 공개하고, 더 나은 화면을 찾아보세요</h2>
        <ol>
          <li>
            <strong>사이트 만들기</strong>원하는 내용을 말하고, 문구와 순서를
            직접 다듬어요.
          </li>
          <li>
            <strong>방문 흐름 확인</strong>대시보드에서 유입 경로와 버튼을 본 뒤
            누른 비율을 확인해요.
          </li>
          <li>
            <strong>개선안 비교</strong>현재 화면과 시안을 비교하고 선택한
            변경만 공개해요.
          </li>
        </ol>
      </section>
      <section
        className="g-offer g-pricing"
        id="pricing"
        aria-labelledby="price-title"
      >
        <h2 id="price-title">요금제</h2>
        <p>지금은 무료로 이용할 수 있어요. 정식 요금은 확정 후 안내할게요.</p>
        <div className="g-plans">
          <article>
            <h3>
              무료 체험 <small>현재 이용 가능</small>
            </h3>
            <strong>0원</strong>
            <ul>
              <li>AI로 사이트 생성과 수정</li>
              <li>직접 편집과 사이트 공개</li>
              <li>방문 분석과 개선 시안 비교</li>
            </ul>
            <button
              className="g-btn g-btn--primary g-btn--lg"
              onClick={() => {
                location.hash = "start";
                input.current?.focus({ preventScroll: true });
              }}
            >
              사이트 만들기
            </button>
          </article>
          <article>
            <h3>
              정식 요금제 <small>검토 중</small>
            </h3>
            <strong>건별 또는 월 단위</strong>
            <ul>
              <li>AI 작업을 할 때마다 이용하는 건별 방식</li>
              <li>사이트를 꾸준히 운영하는 월 단위 방식</li>
              <li>직접 편집 · 보고서 조회 · 기존 시안 승인 무료</li>
            </ul>
            {founder?.siteId ? (
              <button
                className="g-btn g-btn--live g-btn--lg"
                onClick={onAccount}
              >
                내 사용량과 요금 의견
              </button>
            ) : (
              <p>사이트를 만든 뒤 계정에서 선호하는 방식을 알려주세요.</p>
            )}
          </article>
        </div>
        <details>
          <summary>AI 크레딧은 언제 사용하나요?</summary>
          <p>
            생성·AI 수정·추천 결과가 저장될 때 사용하는 단위예요. 저장 전
            취소하거나 실패하면 예약한 크레딧이 돌아와요. 현재 일반 체험에는
            차감이 없어요.
          </p>
        </details>
      </section>
    </>
  );
}
