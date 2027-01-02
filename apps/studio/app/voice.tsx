import { useEffect, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from "react";
import {
  locOf,
  me,
  ownerUrl,
  saveVoice,
  setVoiceOpen,
  statusOf,
  voiceSettings,
  voiceSummary,
  type Founder,
  type VoiceConfig,
  type VoiceQuestion,
  type VoiceSettings,
  type VoiceSummary,
} from "./api";
import { plain } from "./forms";
import { RetryButton } from "./studio";
import { selectedFounder } from "./workspaces";
import "./voice.css";

// 저장하지 않은 설정. 다른 사이트의 것을 쓰지 않게 사이트를 함께 남긴다.
export type VoiceDraft = { site: string; config: VoiceConfig };
type Trouble = "" | "failed" | "denied" | "off";
type Place = "summary" | "setup";
// 떠난 화면, 풀린 로그인, 없는 권한처럼 여기서 더 알릴 것이 없는 실패면 true
type Lost = (e: unknown) => boolean;

const troubleOf = (e: unknown): Trouble => (statusOf(e) === 501 ? "off" : "failed");
const SIGNED_OUT = Error("signed out"),
  SWITCHED = Error("account or site switched");

const TYPES: [VoiceQuestion["type"], string][] = [
  ["rating", "별점"],
  ["choice", "고르기"],
  ["text", "짧은 글"],
  ["long", "긴 글"],
];
// 어떤 업종이든 그대로 쓸 수 있는 말로 시작한다.
const BLANK: VoiceConfig = {
  review: {
    enabled: true,
    prompt: "이용은 어떠셨나요?",
    tags: ["친절해요", "설명이 자세해요", "만족스러워요", "다시 이용하고 싶어요"],
    requireComment: false,
  },
  survey: {
    enabled: false,
    title: "이용 설문",
    questions: [
      { id: "q1", type: "rating", label: "전체적으로 만족하셨나요?", required: true },
      { id: "q2", type: "long", label: "더 나아졌으면 하는 점", required: false },
    ],
  },
  consentPurpose: "서비스와 안내를 개선하는 데 사용",
};
// 서버도 같은 말을 막는다(packages/voice). 여기서는 저장하기 전에 알려주기만 한다.
const SECRETS =
  /주민(등록)?번호|외국인등록번호|여권번호|면허(증)?번호|비밀번호|패스워드|password|카드번호|계좌번호|cvc|cvv/i;
const secret = (text: string) => SECRETS.test(text.replace(/\s/g, ""));
const NO_SECRETS = "주민등록번호, 비밀번호, 계좌번호 같은 정보는 물을 수 없어요.";

const linesOf = (list: string[]) => list.map((t) => t.trim()).filter(Boolean);
// 서버가 저장하는 모양과 같게 다듬는다. 다르면 저장한 내용을 바뀐 것으로 본다.
const tidy = ({ review, survey, consentPurpose }: VoiceConfig): VoiceConfig => ({
  review: {
    enabled: review.enabled,
    prompt: review.prompt.trim(),
    tags: linesOf(review.tags),
    requireComment: review.requireComment,
  },
  survey: {
    enabled: survey.enabled,
    title: survey.title.trim(),
    questions: survey.questions.map(({ id, type, label, required, options }) => ({
      id,
      type,
      label: label.trim(),
      required,
      ...(type === "choice" && { options: linesOf(options ?? []) }),
    })),
  },
  consentPurpose: consentPurpose.trim(),
});

// 고칠 칸과 그 이유. 질문은 id로 가리킨다.
type Wrong = [at: string, text: string];
const askedAt = (id: string) => "question:" + id;
const optionsAt = (id: string) => askedAt(id) + ":options";
function problemOf({ review, survey, consentPurpose }: VoiceConfig): Wrong | undefined {
  if (!review.enabled && !survey.enabled) return ["kinds", "리뷰와 설문 중 하나는 켜 주세요."];
  if (secret(review.prompt)) return ["prompt", NO_SECRETS];
  if (
    review.tags.length > 8 ||
    new Set(review.tags).size < review.tags.length ||
    review.tags.some((t) => longer(t, 30))
  )
    return ["tags", "서로 다르게 8개까지, 하나에 30자 안으로 적어 주세요."];
  if (secret(survey.title)) return ["title", NO_SECRETS];
  if (survey.enabled && !survey.questions.length)
    return ["questions", "질문을 하나 이상 더해 주세요."];
  for (const { id, label, options } of survey.questions) {
    if (!label) return [askedAt(id), "질문을 적어 주세요."];
    if (secret(label)) return [askedAt(id), NO_SECRETS];
    if (
      options &&
      (options.length < 2 ||
        options.length > 6 ||
        new Set(options).size < options.length ||
        options.some((o) => longer(o, 40)))
    )
      return [optionsAt(id), "보기는 서로 다르게 2~6개, 40자 안으로 적어 주세요."];
  }
  if (!consentPurpose) return ["purpose", "의견을 모으는 이유를 적어 주세요."];
}
// 서버는 글자를 코드 포인트로 센다.
const longer = (text: string, max: number) => [...text].length > max;
// 서버가 받지 않은 칸. 어느 칸인지 모르면 맨 아래에 보여준다.
function refused(e: unknown, { survey }: VoiceConfig): Wrong {
  const [, part, key, at, inside] = locOf(e);
  const question = key === "questions" && survey.questions[Number(at)];
  return [
    question
      ? (inside === "options" && question.type === "choice" ? optionsAt : askedAt)(question.id)
      : part === "consentPurpose"
        ? "purpose"
        : part === "review"
          ? key === "tags"
            ? "tags"
            : "prompt"
          : part === "survey"
            ? key === "questions"
              ? "questions"
              : "title"
            : "all",
    "저장할 수 없는 내용이 있어요. 글자와 길이를 확인한 뒤 다시 저장해 주세요.",
  ];
}

// 방문자가 보낸 리뷰와 설문을 숫자로 보고, 받을 내용을 정하고, 받기를 켜고 끄는 탭.
type VoiceProps = {
  founder: Founder;
  // 방문자가 의견을 남기는 공개 주소. 공개 중이 아니면 없다.
  url?: string;
  draft?: VoiceDraft;
  onDraft: Dispatch<SetStateAction<VoiceDraft | undefined>>;
  onExpired: () => void;
};
export function Voice(props: VoiceProps) {
  // 계정이나 사이트가 바뀌면 이전 설정과 숫자, 늦게 온 답을 함께 버린다.
  return <VoiceTab key={JSON.stringify([props.founder.userId, props.founder.siteId])} {...props} />;
}

function VoiceTab({ founder, url, draft, onDraft, onExpired }: VoiceProps) {
  const site = (founder.siteId ?? "").replace(/^founder-/, "");
  const here = useRef(true),
    // 늦게 온 이전 확인은 버린다.
    turn = useRef(0);
  const [settings, setSettings] = useState<VoiceSettings>(),
    [summary, setSummary] = useState<VoiceSummary>(),
    [trouble, setTrouble] = useState<Trouble>(""),
    [checking, check] = useState(true),
    [place, setPlace] = useState<Place>("summary");

  const lost: Lost = (e) => {
    if (!here.current) return true;
    if (statusOf(e) === 401 || e === SIGNED_OUT) {
      onExpired();
      return true;
    }
    if (statusOf(e) !== 403 && e !== SWITCHED) return false;
    // 볼 수 없는 사이트가 됐으면 화면에 있던 것도 모두 지운다.
    turn.current++;
    setSettings(undefined);
    setSummary(undefined);
    setTrouble("denied");
    check(false);
    return true;
  };
  // 신청 목록처럼 읽거나 바꾸기 전에 다른 탭에서 계정이나 사이트를 바꾸지 않았는지 확인한다.
  async function same() {
    const user = await me();
    if (!user) throw SIGNED_OUT;
    const now = await selectedFounder(user);
    if (now.userId !== founder.userId || now.siteId !== founder.siteId) throw SWITCHED;
  }
  // returned: 창을 떠났다 돌아왔는지. 그사이 계정이 바뀌었을 수 있다.
  async function refresh(returned = false) {
    if (!here.current) return;
    const mine = ++turn.current;
    let known = !returned;
    check(true);
    try {
      await same();
      known = true;
      // 집계의 질문 이름은 설정에서 찾으므로 늘 함께 읽는다.
      const [now, counted] = await Promise.allSettled([voiceSettings(site), voiceSummary(site)]);
      if (!here.current || mine !== turn.current) return;
      // 집계를 읽지 못해도 접수가 켜졌는지는 서버의 지금 값을 보여준다.
      if (now.status === "fulfilled") setSettings(now.value);
      if (now.status === "rejected") throw now.reason;
      if (counted.status === "rejected") throw counted.reason;
      setSummary(counted.value);
      setTrouble("");
    } catch (e) {
      if (mine !== turn.current || lost(e)) return;
      // 누구인지 확인하지 못했으면 이전 계정의 설정일 수 있다. 쓰던 내용은 초안에 남는다.
      if (!known) setSettings(undefined);
      // 오래된 숫자를 지금 숫자처럼 보여주지 않는다.
      setSummary(undefined);
      setTrouble(troubleOf(e));
    } finally {
      if (mine === turn.current) check(false);
    }
  }
  useEffect(() => {
    here.current = true;
    void refresh();
    // 돌아왔을 때 계정이 바뀌어 있으면 이전 사이트의 설정과 숫자도 지운다.
    const back = () => void refresh(true);
    window.addEventListener("focus", back);
    return () => {
      here.current = false;
      window.removeEventListener("focus", back);
    };
  }, []);

  const first = !!settings && !settings.config;
  const broken = trouble === "off" || trouble === "denied" || (!settings && !!trouble);
  const inSetup = first || place === "setup";
  return (
    <div className="g-voice">
      <h1>{first ? "의견 받기" : "의견"}</h1>
      <p className="g-voice-sub">
        {first
          ? "방문자에게 리뷰와 설문을 받을 수 있어요. 받은 의견은 페이지에 공개되지 않아요."
          : "방문자의 리뷰와 설문을 숫자로 봐요. 페이지에는 공개되지 않아요."}
      </p>
      {settings && !first && !broken && (
        <nav className="g-voice-tabs" aria-label="의견 메뉴">
          {(
            [
              ["summary", "집계"],
              ["setup", "받기 설정"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              aria-current={place === key ? "page" : undefined}
              onClick={() => {
                setPlace(key);
                // 그사이 들어온 의견의 숫자를 다시 읽는다.
                if (key === "summary") void refresh();
              }}
            >
              {label}
            </button>
          ))}
        </nav>
      )}
      {broken ? (
        <Broken trouble={trouble} checking={checking} onRetry={() => void refresh()} />
      ) : !settings ? (
        <p className="g-voice-wait" role="status">
          의견을 불러오고 있어요.
        </p>
      ) : inSetup ? null : summary ? (
        <Summary
          summary={summary}
          config={settings.config!}
          open={settings.open}
          url={url}
          checking={checking}
          onAgain={() => void refresh()}
          onSetup={() => setPlace("setup")}
        />
      ) : trouble ? (
        <Broken trouble={trouble} checking={checking} onRetry={() => void refresh()} />
      ) : (
        <p className="g-voice-wait" role="status">
          집계를 불러오고 있어요.
        </p>
      )}
      {/* 저장하는 중에 다른 메뉴에 다녀와도 결과와 잠금이 이어지게 숨기기만 한다. */}
      {settings && !broken && (
        <Setup
          hidden={!inSetup}
          site={site}
          settings={settings}
          url={url}
          draft={draft?.site === site ? draft.config : undefined}
          onDraft={(config) => onDraft(config && { site, config })}
          // 저장하는 사이에 더 고쳤으면 그 내용은 남긴다.
          onSent={(config) => onDraft((now) => (now?.config === config ? undefined : now))}
          onSaved={(now) => {
            if (first) setPlace("setup");
            setSettings(now);
            // 이전 질문으로 센 숫자를 새 질문 이름으로 보여주지 않는다.
            setSummary(undefined);
          }}
          onOpen={(open) => setSettings((now) => now && { ...now, open })}
          refresh={refresh}
          same={same}
          here={here}
          lost={lost}
        />
      )}
    </div>
  );
}

function Broken({ trouble, checking, onRetry }: { trouble: Trouble; checking: boolean; onRetry: () => void }) {
  return (
    <div className="g-empty">
      <div role="alert">
        <h2>
          {trouble === "off"
            ? "지금은 의견 받기를 쓸 수 없어요"
            : trouble === "denied"
              ? "이 사이트의 의견을 볼 수 없어요"
              : "의견을 불러오지 못했어요"}
        </h2>
        <p>
          {trouble === "off"
            ? "아직 이 서비스에서 준비하고 있어요. 다른 기능은 그대로 쓸 수 있어요."
            : trouble === "denied"
              ? "로그인한 계정이 바뀌었을 수 있어요. 화면을 새로고침해 주세요."
              : "잠시 후 다시 시도해 주세요. 받은 의견은 그대로 있어요."}
        </p>
        {trouble === "failed" && <RetryButton large checking={checking} onClick={onRetry} />}
      </div>
    </div>
  );
}

// 방문자가 쓴 말이 이름이므로 객체에 원래 있는 이름과 섞이지 않게 센다.
const countOf = (counts: Record<string, number> | undefined, key: string) =>
  counts && Object.hasOwn(counts, key) ? counts[key] : 0;
const starsOf = (counts?: Record<string, number>): [string, number][] =>
  [5, 4, 3, 2, 1].map((n) => [n + "점", countOf(counts, String(n))]);

function Bars({ rows }: { rows: [string, number][] }) {
  const most = Math.max(...rows.map(([, n]) => n));
  return (
    <ul className="g-voice-bars">
      {rows.map(([label, n]) => (
        <li key={label} className={n && n === most ? "on" : undefined}>
          <span>{label}</span>
          <i aria-hidden="true" style={{ width: (most && (n / most) * 100) + "%" }} />
          <em>{n}</em>
        </li>
      ))}
    </ul>
  );
}

// 아직 숫자가 없을 때 할 일 하나
function Start({ open, url, onSetup }: { open: boolean; url?: string; onSetup: () => void }) {
  const [copied, set] = useState<boolean>();
  if (!open)
    return (
      <>
        <p className="g-voice-sub">지금은 의견 접수가 꺼져 있어요.</p>
        <button type="button" className="g-btn g-btn--md" onClick={onSetup}>
          받기 설정 열기
        </button>
      </>
    );
  if (!url) return <p className="g-voice-sub">페이지를 공개하면 의견을 받을 수 있어요.</p>;
  return (
    <>
      <p className="g-voice-sub" role="status">
        {copied
          ? "링크를 복사했어요. 원하는 곳에 붙여 넣어 보내세요."
          : copied === false
            ? "복사하지 못했어요. ‘사이트 보기’로 열린 주소를 복사해 주세요."
            : "페이지 주소를 알려 보세요."}
      </p>
      <button
        type="button"
        className="g-btn g-btn--md"
        onClick={() =>
          // 안전하지 않은 주소에서는 clipboard가 없어서 바로 오류가 난다.
          Promise.resolve()
            .then(() => navigator.clipboard.writeText(url))
            .then(
              () => set(true),
              () => set(false),
            )
        }
      >
        링크 복사
      </button>
    </>
  );
}

function Summary({
  summary,
  config,
  open,
  url,
  checking,
  onAgain,
  onSetup,
}: {
  summary: VoiceSummary;
  config: VoiceConfig;
  open: boolean;
  url?: string;
  checking: boolean;
  onAgain: () => void;
  onSetup: () => void;
}) {
  const { reviews, surveys } = summary;
  const counted = reviews.count + surveys.count,
    // 이전 설문에 답했거나 정리하지 못해 아래 숫자에 없는 의견
    left = summary.approvedCount - counted;
  // 지금은 뺀 항목도 받은 적이 있으면 센다.
  const tags = [...new Set([...config.review.tags, ...Object.keys(reviews.tagCounts)])]
    .map((t): [string, number] => [t, countOf(reviews.tagCounts, t)])
    .sort((a, b) => b[1] - a[1]);
  return (
    <>
      <ul className="g-voice-nums">
        <li>
          집계에 포함<b>{counted}건</b>
        </li>
        <li>
          확인 전<b>{summary.pendingCount}건</b>
        </li>
        <li>
          숨김<b>{summary.hiddenCount}건</b>
        </li>
      </ul>
      <p className="g-voice-sub g-voice-note">
        집계에 넣은 의견만 세요. 여기 숫자는 방문자에게 보이지 않아요.
      </p>
      {left > 0 && (
        <p className="g-voice-sub">
          집계에 넣은 의견 중 {left}건은 이전 설문의 답이거나 내용을 정리하지 못해 빠져 있어요.
        </p>
      )}
      <button type="button" className="g-btn g-voice-again" aria-disabled={checking} onClick={() => !checking && onAgain()}>
        {checking ? "확인 중…" : "새로 확인"}
      </button>
      {!summary.approvedCount && (
        <div className="g-voice-start">
          <h2>아직 집계에 넣은 의견이 없어요</h2>
          {/* 받은 의견이 있으면 주소를 알리라고 하지 않는다. */}
          {(!open || !(summary.approvedCount + summary.pendingCount + summary.hiddenCount)) && (
            <Start open={open} url={url} onSetup={onSetup} />
          )}
        </div>
      )}
      {!!reviews.count && (
        <>
          <h2>
            리뷰 {reviews.count}건
            {reviews.averageRating !== null && ` · 평균 ${reviews.averageRating.toFixed(1)}점`}
          </h2>
          <Bars rows={starsOf(reviews.ratingDistribution)} />
          {!!tags.length && (
            <>
              <h2>해당하는 점</h2>
              <Bars rows={tags} />
            </>
          )}
        </>
      )}
      {!!surveys.count && (
        <>
          <h2>설문 {surveys.count}건</h2>
          <p className="g-voice-sub">지금 설문에 답한 것만 세요. 질문을 바꾸면 새로 모아요.</p>
          {config.survey.questions
            .filter((q) => q.type === "rating" || q.type === "choice")
            .map((q) => {
              const counts = surveys.questionCounts[q.id];
              return (
                <div key={q.id}>
                  <h3>{q.label}</h3>
                  <Bars
                    rows={
                      q.type === "rating"
                        ? starsOf(counts)
                        : (q.options ?? []).map((o) => [o, countOf(counts, o)])
                    }
                  />
                </div>
              );
            })}
        </>
      )}
    </>
  );
}

function Setup({
  hidden,
  site,
  settings,
  url,
  draft,
  onDraft,
  onSent,
  onSaved,
  onOpen,
  refresh,
  same,
  here,
  lost,
}: {
  hidden: boolean;
  site: string;
  settings: VoiceSettings;
  url?: string;
  draft?: VoiceConfig;
  // 저장한 내용으로 되돌렸으면 없다.
  onDraft: (config?: VoiceConfig) => void;
  // 이 내용을 저장했다. 화면을 떠난 뒤에도 부른다.
  onSent: (config?: VoiceConfig) => void;
  onSaved: (now: VoiceSettings) => void;
  onOpen: (open: boolean) => void;
  refresh: () => Promise<void>;
  same: () => Promise<void>;
  here: { current: boolean };
  lost: Lost;
}) {
  const saved = settings.config;
  const form = draft ?? saved ?? BLANK,
    { review, survey } = form,
    clean = tidy(form),
    changed = !saved || JSON.stringify(clean) !== JSON.stringify(tidy(saved));
  const [tried, setTried] = useState(0),
    [answer, setAnswer] = useState<Wrong>(),
    [busy, setBusy] = useState<"" | "save" | "open">(""),
    [said, say] = useState(""),
    // 켤 수 없는 서버인지. 켜 보아야 알 수 있다.
    [closed, close] = useState(false);
  const box = useRef<HTMLDivElement>(null),
    sending = useRef(false),
    added = useRef(false);
  // 쓰는 동안이 아니라 저장을 누른 뒤부터 알려준다.
  const wrong = tried ? (problemOf(clean) ?? answer) : undefined;
  const at = wrong?.[0];

  useEffect(() => {
    if (tried) box.current?.querySelector<HTMLElement>("[data-wrong]")?.focus();
  }, [tried, answer]);
  useEffect(() => {
    if (!hidden) return;
    // 다시 열면 켤 수 있는지 새로 확인한다.
    close(false);
    say("");
  }, [hidden]);
  useEffect(() => {
    if (added.current)
      box.current?.querySelector<HTMLElement>(".g-form-fields > li:last-of-type > input")?.focus();
    added.current = false;
  }, [survey.questions.length]);

  const set = (part: Partial<VoiceConfig>) => {
    setAnswer(undefined);
    say("");
    const next = { ...form, ...part };
    // 되돌린 초안을 남기면 다른 창에서 저장한 새 내용을 나중에 덮는다.
    onDraft(JSON.stringify(next) === JSON.stringify(saved) ? undefined : next);
  };
  const setReview = (part: Partial<VoiceConfig["review"]>) => set({ review: { ...review, ...part } });
  const setSurvey = (part: Partial<VoiceConfig["survey"]>) => set({ survey: { ...survey, ...part } });
  const setQuestion = (id: string, part: Partial<VoiceQuestion>) =>
    setSurvey({ questions: survey.questions.map((q) => (q.id === id ? { ...q, ...part } : q)) });
  const mark = (key: string) =>
    at === key ? { "data-wrong": true, "aria-invalid": true, "aria-describedby": "g-voice-wrong" } : {};
  const why = (key: string): ReactNode =>
    at === key && (
      <p className="g-voice-err" id="g-voice-wrong" role="alert">
        {wrong![1]}
      </p>
    );

  async function save() {
    if (sending.current) return;
    setTried((n) => n + 1);
    if (problemOf(clean)) return say("");
    if (!changed) return say("바뀐 내용이 없어요. 이미 저장했어요.");
    sending.current = true;
    setBusy("save");
    setAnswer(undefined);
    say("");
    try {
      const now = await saveVoice(site, clean, same);
      onSent(draft);
      if (!here.current) return;
      onSaved(now);
      setTried(0);
      say(now.open ? "저장했어요. 공개한 페이지에 바로 반영돼요." : "저장했어요. ‘의견 접수’를 켜면 받기 시작해요.");
    } catch (e) {
      if (lost(e)) return;
      const code = statusOf(e);
      if (code === 422) setAnswer(refused(e, clean));
      else
        say(
          code === 503 || code === 501
            ? "지금은 이 서비스에 저장할 수 없어요. 쓴 내용은 이 화면에 남아 있어요."
            : "저장됐는지 확인하지 못했어요. 다시 저장해 주세요.",
        );
    } finally {
      sending.current = false;
      setBusy("");
    }
    void refresh();
  }
  async function toggle(open: boolean) {
    if (sending.current || closed) return;
    sending.current = true;
    setBusy("open");
    say("");
    try {
      const now = await setVoiceOpen(site, open, same);
      if (!here.current) return;
      onOpen(now);
      say(now ? "의견을 받기 시작했어요." : "의견 받기를 멈췄어요. 받은 의견은 남아 있어요.");
    } catch (e) {
      if (lost(e)) return;
      const code = statusOf(e);
      if (code === 503) close(true);
      say(
        code === 503
          ? ""
          : code === 409
            ? "먼저 아래 내용을 저장해 주세요."
            : "설정을 바꾸지 못했어요. 지금 설정을 확인해 주세요.",
      );
    } finally {
      sending.current = false;
      setBusy("");
    }
    // 저장된 뒤 응답만 끊겼을 수 있어 서버의 지금 값을 보여준다.
    void refresh();
  }

  const flip = (
    name: string,
    about: string,
    on: boolean,
    onFlip: (on: boolean) => void,
    more: React.InputHTMLAttributes<HTMLInputElement> = {},
  ) => (
    <label className="g-switch">
      <span>
        <b>{name}</b>
        <small role={name === "의견 접수" ? "status" : undefined}>{about}</small>
      </span>
      <input
        type="checkbox"
        role="switch"
        aria-label={name}
        checked={on}
        onChange={(e) => onFlip(e.target.checked)}
        {...more}
      />
    </label>
  );
  return (
    <div className="g-form" ref={box} hidden={hidden}>
      {saved &&
        flip(
          "의견 접수",
          closed
            ? "아직 이 서비스에서 의견 받기를 켤 수 없어요. 내용은 저장해 둘 수 있어요."
            : "공개한 페이지에서 받아요. 끄면 바로 멈추고 받은 의견은 남아요.",
          settings.open,
          (on) => void toggle(on),
          { "aria-disabled": closed || !!busy },
        )}
      <div className="g-voice-box">
        {flip("리뷰", "별점과 후기를 받아요.", review.enabled, (enabled) => setReview({ enabled }), mark("kinds"))}
        {why("kinds")}
        {/* 꺼 둔 쪽에 고칠 것이 있으면 저장할 수 없으므로 그 칸을 보여준다. */}
        {(review.enabled || at === "prompt" || at === "tags") && (
          <>
            <label className="g-form-line">
              방문자에게 묻는 말
              <input
                value={review.prompt}
                maxLength={120}
                onChange={(e) => setReview({ prompt: plain(e.target.value) })}
                {...mark("prompt")}
              />
            </label>
            {why("prompt")}
            <label className="g-form-line">
              ‘해당하는 점’에서 고를 항목 (한 줄에 하나, 8개까지)
              <textarea
                rows={4}
                value={review.tags.join("\n")}
                onChange={(e) => setReview({ tags: plain(e.target.value).split("\n") })}
                {...mark("tags")}
              />
            </label>
            {why("tags")}
            <label className="g-book-check">
              <input
                type="checkbox"
                checked={review.requireComment}
                onChange={(e) => setReview({ requireComment: e.target.checked })}
              />
              후기 글을 꼭 쓰게 하기
            </label>
          </>
        )}
      </div>
      <div className="g-voice-box">
        {flip("설문", "질문을 만들어 답을 받아요. 질문은 8개까지예요.", survey.enabled, (enabled) =>
          setSurvey({ enabled }),
        )}
        {(survey.enabled || at === "title" || at === "questions" || at?.startsWith(askedAt(""))) && (
          <>
            <label className="g-form-line">
              설문 제목
              <input
                data-title
                value={survey.title}
                maxLength={80}
                onChange={(e) => setSurvey({ title: plain(e.target.value) })}
                {...mark("title")}
              />
            </label>
            {why("title")}
            <h2>질문</h2>
            <ul className="g-form-fields">
              {survey.questions.map((q, i) => (
                <li key={q.id}>
                  <input
                    aria-label={`${i + 1}번 질문`}
                    value={q.label}
                    maxLength={80}
                    onChange={(e) => setQuestion(q.id, { label: plain(e.target.value) })}
                    {...mark(askedAt(q.id))}
                  />
                  <select
                    aria-label={`${i + 1}번 형식`}
                    value={q.type}
                    onChange={(e) => setQuestion(q.id, { type: e.target.value as VoiceQuestion["type"] })}
                  >
                    {TYPES.map(([type, name]) => (
                      <option key={type} value={type}>
                        {name}
                      </option>
                    ))}
                  </select>
                  <label>
                    <input
                      type="checkbox"
                      checked={q.required}
                      onChange={(e) => setQuestion(q.id, { required: e.target.checked })}
                    />
                    필수
                  </label>
                  <button
                    type="button"
                    aria-label={`${q.label || i + 1 + "번 질문"} 지우기`}
                    onClick={() => {
                      setSurvey({ questions: survey.questions.filter((o) => o.id !== q.id) });
                      // 누른 버튼이 사라지므로 남아 있는 칸으로 옮긴다.
                      box.current?.querySelector<HTMLElement>("[data-title]")?.focus();
                    }}
                  >
                    ✕
                  </button>
                  {q.type === "choice" && (
                    <textarea
                      rows={4}
                      aria-label={`${i + 1}번 보기`}
                      placeholder="보기를 한 줄에 하나씩 적어 주세요"
                      value={(q.options ?? []).join("\n")}
                      onChange={(e) => setQuestion(q.id, { options: plain(e.target.value).split("\n") })}
                      {...mark(optionsAt(q.id))}
                    />
                  )}
                  {why(optionsAt(q.id))}
                  {why(askedAt(q.id))}
                </li>
              ))}
            </ul>
            {survey.questions.length < 8 && (
              <button
                type="button"
                className="g-btn g-btn--md"
                {...mark("questions")}
                onClick={() => {
                  let n = survey.questions.length + 1;
                  while (survey.questions.some((q) => q.id === "q" + n)) n++;
                  added.current = true;
                  setSurvey({
                    questions: [...survey.questions, { id: "q" + n, type: "text", label: "", required: false }],
                  });
                }}
              >
                질문 더하기
              </button>
            )}
            {why("questions")}
          </>
        )}
      </div>
      <label className="g-form-line">
        의견을 모으는 이유 (동의 안내에 보여요)
        <input
          value={form.consentPurpose}
          maxLength={200}
          onChange={(e) => set({ consentPurpose: plain(e.target.value) })}
          {...mark("purpose")}
        />
      </label>
      {why("purpose")}
      {saved && survey.enabled && (
        <p className="g-voice-sub g-voice-note">
          질문을 바꾸면 설문 집계는 새로 시작해요. 받은 의견은 그대로 남아요.
        </p>
      )}
      {saved && changed && (
        <p className="g-voice-sub">아직 저장하지 않은 내용이 있어요. 저장해야 방문자에게 보여요.</p>
      )}
      {why("all")}
      <p className="g-form-said" role="status">
        {said}
      </p>
      <div className="g-pub-acts">
        <button
          type="button"
          className="g-btn g-btn--xl g-btn--primary"
          aria-disabled={!!busy}
          onClick={() => void save()}
        >
          {busy === "save" ? "저장 중…" : "저장하기"}
        </button>
        {url && (
          <a className="g-btn g-btn--xl" href={ownerUrl(url)} target="_blank" rel="noreferrer">
            방문자 화면 보기
          </a>
        )}
      </div>
      {!saved && (
        <p className="g-voice-sub g-voice-note">
          저장만으로는 시작되지 않아요. 저장한 뒤 ‘의견 접수’를 켜면 받기 시작해요.
        </p>
      )}
    </div>
  );
}
