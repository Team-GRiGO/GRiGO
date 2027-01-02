"use client";
import { ReactNode, RefObject, useEffect, useRef, useState } from "react";
import { offline } from "@grigo/renderer";
import { Avatar, HomeLink, nameOf, Star } from "./logo";
import { selectedFounder } from "./workspaces";
import { LOGOUT_FAILED, addressOf, domains, me, namedAddress, ownerUrl, publication, releaseResult, type Founder, type Publication, type ReleaseResult } from "./api";
import { Confirm } from "./confirm";
import { TrialBriefing } from "./trial-briefing";
import { Ask, Find } from "./find";
import { DOWN, Icon, RETRY } from "./icons";
import { TrialConnections } from "./trial-connections";
import { usePopup } from "./popup";
import { TrialDomains } from "./trial-domains";
import { TrialHosting } from "./trial-hosting";
import { PromptBox } from "./prompt";
import { TrialPayments } from "./trial-payments";
import { LINK_TARGET_CHANGED, type Release } from "./release";
import { offline as mockStudio } from "@grigo/renderer";
import { Inbox } from "./inbox";
import { Ordering } from "./ordering";
import { SupportRequests } from "./support-requests";
import { TrialRetention } from "./trial-retention";
import {
  LATER,
  lines,
  Note,
  Notes,
  QuestionCard,
  Questions,
} from "./questions";

export type Tab = "me" | "site" | "data";
export type Message = {
  who: "me" | "ai";
  text: string;
  // 진행 단계의 이름. 끝까지 마치면 done
  steps?: string[];
  done?: boolean;
  // 질문에 대한 답이나 AI가 하지 못한 부분
  reason?: string;
  // 완성된 화면을 여는 카드
  card?: boolean;
  // 공개하기 전에 확인할 점
  notes?: Note[];
  // 미리보기에서 고른 요소의 종류와 글
  about?: string;
  // 분석 보고. 마지막 메시지일 때 개선 시안을 여는 칩을 붙인다.
  briefing?: boolean;
  // 대화 찾기에서 묶는 이름. 없으면 만들기다.
  stage?: string;
};

// 대화에 보이는 단계
export const STEPS = [
  "화면 구조 그리기",
  "색 입히기",
  "글 채우기",
  "버튼 연결하기",
];
// 색은 아직 바꿀 수 없어 권하지 않는다.
// 후기 칩은 실제 후기를 먼저 묻는다. 나머지는 누르면 바로 보낸다.
const REVIEW_CHIP = "고객 후기를 추가해줘";
// 신청 받기 칩은 폼을 만드는 화면을 연다.
const FORM_CHIP = "신청 받기";
// 예약 받기 칩은 예약을 관리하는 화면을 연다.
const BOOK_CHIP = "예약 받기";
const CHIPS = [REVIEW_CHIP, "배너 문구를 바꿔줘", FORM_CHIP, BOOK_CHIP];

// 공개 확인·완료 화면에서는 선택된 탭이 없다.
// locked는 공개나 접수 요청을 보내고 기다리는 중이다.
type TabProps = { tab?: Tab; onTab: (tab: Tab) => void; locked: boolean };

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
type Pane = "chat" | "view";

export function StudioNav({
  pane,
  onView,
  onChat,
  ready,
  founder,
  tab,
  onTab,
  locked,
  release,
  siteUrl,
  checking,
  canPublish,
  onPublish,
  onTakeDown,
  onReopen,
}: TabProps & {
  pane: Pane;
  onView: () => void;
  onChat: () => void;
  // 볼 화면이 만들어졌는지
  ready: boolean;
  founder: Founder;
  release: Release;
  // 방문자가 보는 주소. 보러 갈 사이트가 없으면 비어 있다.
  siteUrl?: string;
  // 공개 확인 화면을 보는 중
  checking: boolean;
  canPublish: boolean;
  onPublish: () => void;
  onTakeDown: () => void;
  onReopen: () => void;
}) {
  const [label, press, off] =
    release === "live"
      ? (["공개 내리기", onTakeDown, locked] as const)
      : release === "closed"
        ? (["다시 열기", onReopen, locked || checking] as const)
        : ([
            checking && locked
              ? "공개 중…"
              : release === "edited"
                ? "다시 공개하기"
                : "공개하기",
            onPublish,
            checking || !canPublish,
          ] as const);
  return (
    <header className="g-nav g-nav--studio g-nav--fixed" data-pane={pane}>
      <HomeLink />
      <button className="g-back" type="button" onClick={onChat}>
        <Icon size={18} d="m15 18-6-6 6-6" />
        채팅
      </button>
      <div className="g-tabs">
        <Tabs tab={tab} onTab={onTab} locked={locked} />
      </div>
      <div className="g-nav-right">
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
        <button
          className={"g-btn g-open" + (ready ? " g-btn--primary" : "")}
          type="button"
          onClick={onView}
        >
          화면 보기
        </button>
        {siteUrl && (
          <a
            className="g-btn g-see"
            href={ownerUrl(siteUrl)}
            target="_blank"
            rel="noreferrer"
          >
            사이트 보기 ↗
          </a>
        )}
        <button
          className={
            "g-btn g-publish " +
            (release === "live" ? "g-btn--live" : "g-btn--primary")
          }
          type="button"
          disabled={off}
          onClick={press}
        >
          {label}
        </button>
      </div>
    </header>
  );
}

// 확인에 실패했을 때 다시 해 보는 버튼. 누르면 확인하는 중으로 바뀐다.
// plain은 배경 없는 모양이다. 누르는 넓이는 같다.
export function RetryButton({
  checking,
  large,
  plain,
  onClick,
}: {
  checking: boolean;
  large?: boolean;
  plain?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      className={
        "g-btn g-btn--primary g-retry " +
        (large ? "g-btn--lg" : "g-btn--md") +
        (plain ? " g-retry--plain" : "")
      }
      type="button"
      disabled={checking}
      onClick={onClick}
    >
      <Icon
        d={checking ? "M18 11a7 7 0 1 1-14 0a7 7 0 0 1 14 0M16 16l5 5" : RETRY}
      />
      {checking ? (
        <span>
          확인하는 중
          <span className="g-dots" aria-hidden="true">
            <i>.</i>
            <i>.</i>
            <i>.</i>
          </span>
        </span>
      ) : (
        "다시 시도"
      )}
    </button>
  );
}

export const FINDING = "만들던 사이트가 있는지 확인하고 있어요";

// 제작 화면을 열기 전에 로그인 상태를 확인하는 화면. 확인하지 못하면 다시 시도하게 한다.
// draft는 로그인을 확인한 뒤 서버에 만들던 초안이 있는지 확인하는 것이다.
export function SessionCheck({
  draft,
  failed,
  onRetry,
}: {
  draft?: boolean;
  failed: boolean;
  onRetry: () => Promise<void>;
}) {
  const [busy, lock] = useState(false);
  return (
    <>
      <header className="g-nav g-nav--studio g-nav--fixed">
        <HomeLink />
      </header>
      <main className="g-empty g-session">
        {failed ? (
          <div role="alert">
            <h2>
              {draft
                ? "만들던 사이트를 불러오지 못했어요"
                : "로그인 상태를 확인하지 못했어요"}
            </h2>
            <p>잠시 후 다시 시도해 주세요.</p>
            <RetryButton
              large
              plain={draft}
              checking={busy}
              onClick={() => {
                lock(true);
                onRetry().finally(() => lock(false));
              }}
            />
          </div>
        ) : (
          <p className="g-wait" role="status">
            <Star className="g-wait-star" />
            {draft ? FINDING : "로그인 상태를 확인하고 있어요"}
          </p>
        )}
      </main>
    </>
  );
}

// 모든 사이트에 있는 페이지. 추가한 페이지는 이 뒤에 붙는다.
export const PAGES = ["메인 페이지"];

// 미리보기 위의 바. 860px 이하에서는 상단 바에 자리가 없어 사이트·분석 탭도 여기에 둔다.
export function ViewBar({
  siteName,
  renameLocked,
  onRename,
  pages,
  page,
  onPage,
  formLocked,
  onForm,
  onBooking,
  pageNames,
  addPage,
  ...tabs
}: TabProps & {
  pageNames: string[];
  addPage?: ReactNode;
  siteName: string;
  // 만들거나 고치는 중에는 탭은 옮길 수 있어도 이름은 바꿀 수 없다.
  renameLocked: boolean;
  onRename: (name: string) => void;
  pages: boolean;
  page: number;
  onPage: (page: number) => void;
  formLocked: boolean;
  onForm: () => void;
  onBooking: () => void;
}) {
  return (
    <div className={"g-pages" + (pages ? "" : " g-pages--tabs")}>
      <div className="g-tabs">
        <Tabs {...tabs} />
      </div>
      {pages && <PagePicker pageNames={pageNames} siteName={siteName} page={page} onPage={onPage} />}
      {pages && <RenameSite key={siteName} name={siteName} onRename={onRename} locked={renameLocked} />}
      {pages && (
        <button
          type="button"
          className="g-pages-form"
          disabled={formLocked}
          onClick={onForm}
        >
          신청 받기
        </button>
      )}
      {pages && (
        <button
          type="button"
          className="g-pages-form"
          disabled={formLocked}
          onClick={onBooking}
        >
          예약 받기
        </button>
      )}
      {pages && addPage}
    </div>
  );
}

// 사이트 이름을 눌러 볼 페이지를 고른다.
function PagePicker({
  pageNames,
  siteName,
  page,
  onPage,
}: {
  pageNames: string[];
  siteName: string;
  page: number;
  onPage: (page: number) => void;
}) {
  const { open, setOpen, box, button } = usePopup();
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
        <b title={siteName}>{siteName}</b>
        {page > 0 && <span>{pageNames[page]}</span>}
        <Icon d={DOWN} />
      </button>
      {open && (
        <ul className="g-pages-list">
          {pageNames.map((name, i) => (
            <li key={i}>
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

const PROVIDERS: Record<Founder["provider"], string> = {
  google: "구글",
  kakao: "카카오",
  naver: "네이버",
};
// 관리 API에 회원탈퇴가 생기면 true로 바꾸고 탈퇴 요청을 연결한다. 그 전에는 탈퇴하기 버튼을 막아 둔다.
const LEAVE_READY = false;

export function SiteCard({ founder, name, onTab }: {
  founder: Founder;
  name: string;
  onTab?: (tab: Tab) => void;
}) {
  const [revision, refresh] = useState(0);
  const [info, setInfo] = useState<{
    state: Publication["status"];
    url: string | null;
    result: ReleaseResult | null;
    incomplete: boolean;
  }>();
  const [loading, setLoading] = useState(true);
  const [failed, fail] = useState(false);
  useEffect(() => {
    if (offline || !founder.siteId) return;
    let current = true;
    async function load() {
      setLoading(true);
      fail(false);
      const signedIn = await me();
      if (!current) return;
      const account = signedIn && await selectedFounder(signedIn);
      if (!current) return;
      if (!account || account.userId !== founder.userId || account.siteId !== founder.siteId) {
        window.location.reload();
        return;
      }
      if (!account.siteId) return;
      const site = account.siteId.replace(/^founder-/, "");
      const initial = await publication(site, true);
      const id = initial.latestRequestId;
      const result = id ? await releaseResult(site, id).catch(() => null) : null;
      // Reading the request may complete a pending release. Read the live state afterwards.
      const [state, addresses] = await Promise.all([
        id ? publication(site, true) : initial,
        domains(site).catch(() => null),
      ]);
      if (!current) return;
      const sameRequest = state.latestRequestId === id;
      const url = addresses?.primary
        ? addresses.primaryUrl || namedAddress(addresses.primary)
        : addresses && state.status === "live" ? addressOf(site) : null;
      setInfo({
        state: state.status,
        url,
        result: sameRequest ? result : null,
        incomplete: !addresses || !sameRequest || (!!id && !result),
      });
    }
    load().catch(() => { if (current) fail(true); })
      .finally(() => { if (current) setLoading(false); });
    const update = () => refresh(value => value + 1);
    window.addEventListener("focus", update);
    return () => {
      current = false;
      window.removeEventListener("focus", update);
    };
  }, [founder.userId, founder.siteId, revision]);

  useEffect(() => {
    if (failed || loading || info?.result?.status !== "pending") return;
    const timer = window.setTimeout(() => {
      if (!document.hidden) refresh(value => value + 1);
    }, 5000);
    return () => window.clearTimeout(timer);
  }, [failed, loading, info]);

  if (!founder.siteId) return onTab ? (
    <section className="g-owned-site" aria-label="사이트 관리">
      <p>아직 만든 사이트가 없어요.</p>
      <button className="g-btn g-btn--primary" onClick={() => onTab("site")}>첫 사이트 만들기</button>
    </section>
  ) : null;

  if (offline) return (
    <section className="g-owned-site" aria-label="사이트 관리">
      <div>
        <h2>{name}</h2>
        <p>모의 실행에서는 실제 공개 상태와 주소를 확인할 수 없어요.</p>
      </div>
      {onTab && <button className="g-btn" onClick={() => onTab("site")}>사이트 편집</button>}
    </section>
  );

  return (
    <section className="g-owned-site" aria-label="사이트 관리" aria-busy={loading}>
      <div>
        <h2>{name}</h2>
        {loading && !info ? <p aria-live="polite">사이트를 확인하고 있어요.</p>
          : failed ? <p role="alert">사이트 공개 상태를 확인하지 못했어요.</p>
          : info && (
            <>
              <strong>{{ live: "공개 중", never: "미공개", unpublished: "공개 내림" }[info.state]}</strong>
              {info.url ? (
                <p>대표 주소 · {info.state === "live" ?
                  <a href={ownerUrl(info.url)} target="_blank" rel="noopener noreferrer">{info.url}</a> : info.url}</p>
              ) : !info.incomplete && <p>등록한 대표 주소가 없어요.</p>}
              {info.result?.status === "pending" && <p>새 공개 요청을 처리하고 있어요.</p>}
              {info.result?.status === "failed" && (
                <p role="status">
                  {info.result.errorCode === "DOMAIN_TAKEN" ? "이미 사용 중인 주소예요."
                    : info.result.errorCode === "LINK_TARGET_CHANGED" ? LINK_TARGET_CHANGED
                    : info.result.errorCode === "PUBLISH_CANCELLED" ? "공개 요청이 취소됐어요."
                    : info.result.errorCode === "PUBLISH_TIMEOUT" ? "공개 처리 시간이 초과됐어요."
                    : "마지막 공개 요청이 실패했어요."}
                  {info.state === "live" && " 기존 공개본은 계속 볼 수 있어요."}
                </p>
              )}
              {info.incomplete && <p role="alert">주소 또는 최근 공개 결과를 확인하지 못했어요.</p>}
            </>
          )}
      </div>
      <div className="g-owned-actions">
        <button className="g-btn" disabled={loading} onClick={() => refresh(value => value + 1)}>다시 확인</button>
        {onTab && info && !failed && (
          <>
            <button className="g-btn" onClick={() => onTab("site")}>사이트 편집</button>
            {info.state === "live" && <button className="g-btn g-btn--primary" onClick={() => onTab("data")}>방문 분석</button>}
          </>
        )}
      </div>
    </section>
  );
}

// 프로필 탭의 계정 페이지. 로그인 정보와 로그아웃, 회원탈퇴를 둔다.
export function Account({
  children,
  founder,
  siteName,
  open,
  onTab,
  onLogout,
}: {
  founder: Founder;
  siteName: string;
  open: boolean;
  onTab: (tab: Tab) => void;
  onLogout: () => Promise<void>;
  children?: ReactNode;
}) {
  const [failed, fail] = useState(false),
    [agreed, agree] = useState(false);
  const pop = useRef<HTMLDialogElement>(null);
  const via = PROVIDERS[founder.provider];
  // 사이트 ID(founder-a)를 화면 이름(창업자 A)으로 바꾼다. 등록되지 않은 계정은 null이다.
  const site = founder.siteId
    ? /^founder-[ab]$/.test(founder.siteId) ? "창업자 " + founder.siteId.slice(-1).toUpperCase() : "내 사이트"
    : "아직 없어요";
  return (
    <div className="g-account-page">
      <h1>계정</h1>
        <a className="g-btn" href={founder.siteId ? `/marketplace?site=${encodeURIComponent(founder.siteId)}` : "/marketplace"} target="_blank" rel="noopener">마켓과 보관함 ↗</a>
      {process.env.NEXT_PUBLIC_TRIAL_BRIEFING === "1" && founder.siteId && (
        <TrialBriefing key={founder.userId + ":" + founder.siteId} site={founder.siteId} />
      )}
      <div className="g-account-card">
        <Avatar founder={founder} />
        <div>
          <strong>{nameOf(founder)}</strong>
          <small>{via}로 로그인했어요</small>
        </div>
        <button
          type="button"
          className="g-btn g-logout"
          onClick={() => {
            fail(false);
            onLogout().catch(() => fail(true));
          }}
        >
          로그아웃
        </button>
      </div>
      <SiteCard key={String(open)} founder={founder} name={siteName} onTab={onTab} />
      {!mockStudio && founder.siteId && (
        <Ordering key={founder.userId} siteId={founder.siteId} />
      )}
      {founder.siteId && (
        <TrialHosting key={"hosting/" + founder.userId + "/" + founder.siteId} siteId={founder.siteId} />
      )}
      {failed && (
        <p className="g-account-error" role="alert">
          {LOGOUT_FAILED}
        </p>
      )}
      {process.env.NEXT_PUBLIC_TRIAL_CONNECTIONS === "1" &&
        process.env.NEXT_PUBLIC_FOUNDER_AUTH_MODE !== "oauth" && founder.siteId && (
          <TrialConnections key={founder.userId + "/" + founder.siteId} site={founder.siteId} />
        )}
      {children}
      {!mockStudio && founder.siteId && (
        <Inbox key={JSON.stringify([founder.userId, founder.siteId])} founder={founder} />
      )}
      <h2>로그인 정보</h2>
      <dl className="g-account-list">
        <div>
          <dt>로그인 방법</dt>
          <dd>{via}</dd>
        </div>
        <div>
          <dt>내 사이트</dt>
          <dd>{site}</dd>
        </div>
      </dl>
      {founder.siteId && <TrialRetention />}
      {process.env.NEXT_PUBLIC_TRIAL_PAYMENTS === "1" && founder.siteId && (
        <TrialPayments key={founder.userId + "/" + founder.siteId} site={founder.siteId} />
      )}
      <SupportRequests key={founder.userId} />
      {process.env.NEXT_PUBLIC_TRIAL_DOMAINS === "1" &&
        process.env.NEXT_PUBLIC_FOUNDER_AUTH_MODE !== "oauth" && founder.siteId && (
          <TrialDomains key={founder.userId + "/" + founder.siteId} siteId={founder.siteId} />
        )}
      {/* 회원탈퇴는 로그아웃과 떨어뜨려 잘못 누르지 않게 한다. */}
      <div className="g-account-acts">
        <button
          type="button"
          className="g-leave"
          onClick={() => {
            agree(false);
            pop.current?.showModal();
          }}
        >
          회원탈퇴
        </button>
      </div>
      <Confirm
        pop={pop}
        title="정말 탈퇴할까요?"
        action="탈퇴하기"
        disabled={!LEAVE_READY || !agreed}
      >
        <p>
          탈퇴하면 아래 내용이 함께 삭제돼요.
          <br />
          신중하게 결정해 주세요.
        </p>
        <ul>
          <li>
            지금까지 <b>만든 사이트와 편집 내용</b>이 모두 삭제돼요.
          </li>
          <li>
            <b>공개된 페이지</b>도 내려가서 공개 주소로 들어와도 보이지 않아요.
          </li>
          <li>
            탈퇴 신청 후 <b>14일이 지나면 계정이 완전히 삭제</b>되고 되돌릴 수
            없어요.
          </li>
        </ul>
        <label>
          <input
            type="checkbox"
            checked={agreed}
            onChange={(e) => agree(e.target.checked)}
          />
          위 내용을 모두 확인했어요
        </label>
      </Confirm>
    </div>
  );
}

// 보낸 요청마다 다음 요청 전까지의 마지막 답변을 붙인다.
function asksOf(messages: Message[]): Ask[] {
  const asks: Ask[] = [];
  messages.forEach((m, at) => {
    const last = asks.at(-1);
    if (m.who === "me")
      asks.push({ at, stage: m.stage ?? "만들기", text: m.text, reply: "" });
    else if (last && m.text !== LATER) last.reply = m.text;
  });
  return asks;
}

// step: 마지막 단계 목록에서 진행 중인 번호. -1이면 멈춤
export function LongWait({ active }: { active: boolean }) {
  const [long, setLong] = useState(false);
  const notice = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!active || !long) return;
    const log = notice.current?.parentElement;
    log?.scrollTo?.({ top: log.scrollHeight });
  }, [active, long]);
  useEffect(() => {
    setLong(false);
    if (!active) return;
    const timer = setTimeout(() => setLong(true), 120_000);
    return () => clearTimeout(timer);
  }, [active]);
  return active && long ? (
    <div ref={notice} className="g-ai" role="status">
      평소보다 오래 걸리고 있어요. 계속 작업 중이며, 완료되면 화면에 보여드릴게요.
    </div>
  ) : null;
}

export function Chat({
  messages,
  step,
  suggest,
  busy,
  onStop,
  stopLabel,
  signal,
  onRetry,
  label,
  placeholder,
  value,
  onChange,
  onSend,
  sent,
  restored,
  onRestored,
  input,
  about,
  onAboutClear,
  shown,
  preview,
  onView,
  onProposal,
  reading,
  questions,
  onAnswers,
  onAskReviews,
  onForm,
  onBooking,
}: {
  messages: Message[];
  step: number;
  suggest: boolean;
  busy: boolean;
  // 만들거나 고치는 중에만 넘긴다.
  onStop?: () => void;
  stopLabel: string;
  // 진행 상황을 확인하지 못했으면 lost, 다시 확인하는 중이면 checking
  signal: "" | "lost" | "checking";
  onRetry: () => void;
  label: string;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
  // 보내지 않았으면 false
  onSend: (text: string, files: File[]) => boolean;
  // 팝업에서 확인한 뒤 보낸 횟수
  sent: number;
  // 실패·중지 후 되돌려놓을 첨부 파일
  restored?: { seq: number; files: File[] };
  onRestored?: () => void;
  input: RefObject<HTMLTextAreaElement | null>;
  about?: string;
  onAboutClear: () => void;
  shown: boolean;
  // 860px 이하에서만 넘긴다. PC는 화면이 바로 옆에 있다.
  preview?: ReactNode;
  onView: () => void;
  onProposal: () => void;
  // 만들기 전에 물을 것을 찾는 중
  reading: boolean;
  // 물어볼 것이 있을 때만 넘긴다.
  questions?: Questions;
  onAnswers: () => void;
  onAskReviews: () => void;
  onForm: () => void;
  onBooking: () => void;
}) {
  const log = useRef<HTMLDivElement>(null);
  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight });
  }, [messages, suggest, shown, !preview, !!signal, reading, questions?.state]);
  // 다시 만들면 단계 목록이 여러 개가 된다. 마지막 것만 진행 상태를 따른다.
  const current = messages.findLastIndex((m) => m.steps);
  const card = messages.findLastIndex((m) => m.card);
  function send(files: File[]) {
    const text = value.trim();
    if (!text) return false;
    onChange("");
    return onSend(text, files);
  }
  return (
    <section className="g-side" aria-label="채팅">
      <div className="g-log-box">
        <div ref={log} className="g-log" aria-live="polite">
          {messages.map((m, i) => (
            <div
              className={m.who === "me" ? "g-me" : "g-ai"}
              data-ask={m.who === "me" ? i : undefined}
              key={i}
            >
              {m.about && <span className="g-about">{m.about}</span>}
              {m.who === "me" ? (
                m.text
              ) : (
                <span className="g-lines">{lines(m.text)}</span>
              )}
              {m.briefing && i === messages.length - 1 && (
                <div className="g-chips">
                  <button
                    className="g-chip"
                    type="button"
                    disabled={busy}
                    onClick={onProposal}
                  >
                    개선 시안 보기
                  </button>
                </div>
              )}
              {m.reason && (
                <div className="g-reason">
                  <b>안내</b>
                  {m.reason}
                </div>
              )}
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
              {m.notes && <Notes notes={m.notes} />}
              {m.steps && (
                <ul className="g-steps">
                  {m.steps.map((label, n) => {
                    const at = m.done ? n + 1 : i === current ? step : -1;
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
          <LongWait key={current} active={busy && !!onStop && !signal} />
          {reading && (
            <div className="g-ai">
              요청을 읽고 있어요.
              <ul className="g-steps">
                <li className="run">물어볼 것 찾기</li>
              </ul>
            </div>
          )}
          {signal && (
            <div className="g-ai">
              <span className="g-lines">
                {lines(
                  "진행 상황을 확인하지 못했어요. 만들던 작업은 남아 있으니 다시 시도해 주세요.",
                )}
              </span>
              <RetryButton checking={signal === "checking"} onClick={onRetry} />
            </div>
          )}
          {questions && (
            <QuestionCard
              questions={questions}
              busy={busy}
              onSubmit={onAnswers}
              onPick={(text) => onSend(text, [])}
            />
          )}
          {suggest && (
            <div className="g-chips">
              {CHIPS.map((text) => (
                <button
                  className="g-chip"
                  type="button"
                  key={text}
                  disabled={busy}
                  onClick={() =>
                    text === REVIEW_CHIP
                      ? onAskReviews()
                      : text === FORM_CHIP
                        ? onForm()
                        : text === BOOK_CHIP
                          ? onBooking()
                          : onSend(text, [])
                  }
                >
                  {text}
                </button>
              ))}
            </div>
          )}
        </div>
        <Find asks={asksOf(messages)} log={log} />
      </div>
      <PromptBox
        label={label}
        placeholder={placeholder}
        value={value}
        onChange={onChange}
        onSend={send}
        sent={sent}
        restored={restored}
        onRestored={onRestored}
        input={input}
        about={about}
        onAboutClear={onAboutClear}
        busy={busy}
        onStop={onStop}
        stopLabel={stopLabel}
      />
    </section>
  );
}

function RenameSite({name, onRename, locked}: {name:string;onRename:(name:string)=>void;locked:boolean}) {
  const [value, setValue] = useState(name);
  const dialog = useRef<HTMLDialogElement>(null);
  const next = value.trim();
  const valid = !!next && !/[<>\x00-\x1f\x7f]/.test(next) && Array.from(next).length <= 20;
  return (
    <>
      <button type="button" className="site-pencil" aria-label="사이트 이름 변경" title="사이트 이름 변경" disabled={locked}
        onClick={() => { setValue(name);dialog.current?.showModal(); }}>
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
          <path d="M4 16 16 4a3 3 0 0 1 4 4L8 20l-5 1zM14 6l4 4" />
        </svg>
      </button>
      <dialog className="site-rename" ref={dialog} aria-label="사이트 이름 변경">
        <form onSubmit={(event) => {
          event.preventDefault();
          if (!valid || locked) return;
          onRename(next);
          dialog.current?.close();
        }}>
          <label>사이트 이름<input autoFocus value={value} onChange={event=>setValue(event.target.value)} /></label>
          <p>{!valid ? "꺾쇠와 제어 문자를 제외하고 1~20자로 입력하세요." : "다시 공개하면 새 이름이 표시됩니다. 주소는 유지됩니다."}</p>
          <footer><button type="button" onClick={()=>dialog.current?.close()}>취소</button><button type="submit" disabled={!valid || locked}>저장</button></footer>
        </form>
      </dialog>
    </>
  );
}
