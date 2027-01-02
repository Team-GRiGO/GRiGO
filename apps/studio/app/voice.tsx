import { useEffect, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from "react";
import { moment } from "@grigo/renderer";
import {
  locOf,
  me,
  moderateVoice,
  ownerUrl,
  saveVoice,
  setVoiceOpen,
  statusOf,
  voiceEntries,
  voiceSettings,
  voiceSummary,
  type Founder,
  type Moderation,
  type VoiceConfig,
  type VoiceEntry,
  type VoiceFilter,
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
type Place = "list" | "summary" | "setup";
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
      return [askedAt(id), "보기는 서로 다르게 2~6개, 40자 안으로 적어 주세요."];
  }
  if (!consentPurpose) return ["purpose", "의견을 모으는 이유를 적어 주세요."];
}
// 서버는 글자를 코드 포인트로 센다.
const longer = (text: string, max: number) => [...text].length > max;
// 서버가 받지 않은 칸. 어느 칸인지 모르면 맨 아래에 보여준다.
function refused(e: unknown, { survey }: VoiceConfig): Wrong {
  const [, part, key, at] = locOf(e);
  const question = key === "questions" && survey.questions[Number(at)];
  return [
    question
      ? askedAt(question.id)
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

// 방문자가 보낸 리뷰와 설문을 보고, 집계할 것을 고르고, 받기를 켜고 끄는 탭.
type VoiceProps = {
  founder: Founder;
  // 방문자가 의견을 남기는 공개 주소. 공개 중이 아니면 없다.
  url?: string;
  draft?: VoiceDraft;
  onDraft: Dispatch<SetStateAction<VoiceDraft | undefined>>;
  onExpired: () => void;
};
export function Voice(props: VoiceProps) {
  // 계정이나 사이트가 바뀌면 이전 의견과 늦게 온 답을 함께 버린다.
  return <VoiceTab key={JSON.stringify([props.founder.userId, props.founder.siteId])} {...props} />;
}

function VoiceTab({ founder, url, draft, onDraft, onExpired }: VoiceProps) {
  const site = (founder.siteId ?? "").replace(/^founder-/, "");
  const here = useRef(true),
    // 창을 벗어난 뒤로 아직 받은 의견을 보겠다고 하지 않았는지
    away = useRef(false),
    // 늦게 온 이전 확인은 버린다.
    turn = useRef(0);
  const [settings, setSettings] = useState<VoiceSettings>(),
    [summary, setSummary] = useState<VoiceSummary>(),
    [trouble, setTrouble] = useState<Trouble>(""),
    [checking, check] = useState(true),
    [place, setPlace] = useState<Place>("list"),
    // 올리면 받은 의견을 처음부터 다시 읽는다.
    [round, setRound] = useState(0);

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
  // 신청 목록처럼 읽기 전에 다른 탭에서 계정이나 사이트를 바꾸지 않았는지 확인한다.
  async function same() {
    const user = await me();
    if (!user) throw SIGNED_OUT;
    const now = await selectedFounder(user);
    if (now.userId !== founder.userId || now.siteId !== founder.siteId) throw SWITCHED;
  }
  async function refresh() {
    if (!here.current) return;
    const mine = ++turn.current;
    check(true);
    try {
      await same();
      // 집계의 질문 이름은 설정에서 찾으므로 늘 함께 읽는다.
      const [now, counted] = await Promise.all([voiceSettings(site), voiceSummary(site)]);
      if (!here.current || mine !== turn.current) return;
      setSettings(now);
      setSummary(counted);
      setTrouble("");
    } catch (e) {
      if (mine !== turn.current || lost(e)) return;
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
    const leave = () => void (away.current = true);
    // 돌아왔을 때 계정이 바뀌어 있으면 이전 사이트의 설정과 숫자도 지운다.
    const back = () => void refresh();
    window.addEventListener("pagehide", leave);
    window.addEventListener("blur", leave);
    window.addEventListener("focus", back);
    return () => {
      here.current = false;
      window.removeEventListener("pagehide", leave);
      window.removeEventListener("blur", leave);
      window.removeEventListener("focus", back);
    };
  }, []);

  const first = !!settings && !settings.config;
  const broken = trouble === "off" || trouble === "denied" || (!settings && !!trouble);
  const inSetup = first || place === "setup";
  const retry = () => {
    away.current = false;
    void refresh();
  };
  return (
    <div className="g-voice">
      <h1>{first ? "의견 받기" : "의견"}</h1>
      <p className="g-voice-sub">
        {first
          ? "방문자에게 리뷰와 설문을 받을 수 있어요. 받은 의견은 페이지에 공개되지 않아요."
          : "방문자가 보낸 리뷰와 설문이에요. 페이지에는 공개되지 않아요."}
      </p>
      {settings && !first && !broken && (
        <nav className="g-voice-tabs" aria-label="의견 메뉴">
          {(
            [
              ["list", "받은 의견" + (summary?.pendingCount ? ` · 확인 전 ${summary.pendingCount}` : "")],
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
                if (key === "list") {
                  away.current = false;
                  setRound((n) => n + 1);
                }
                // 그사이 들어온 의견의 숫자를 다시 읽는다.
                if (key !== "setup") void refresh();
              }}
            >
              {label}
            </button>
          ))}
        </nav>
      )}
      {broken ? (
        <Broken trouble={trouble} checking={checking} onRetry={retry} />
      ) : !settings ? (
        <p className="g-voice-wait" role="status">
          의견을 불러오고 있어요.
        </p>
      ) : inSetup ? null : place === "summary" ? (
        summary ? (
          <Summary summary={summary} config={settings.config!} />
        ) : trouble ? (
          <Broken trouble={trouble} checking={checking} onRetry={retry} />
        ) : (
          <p className="g-voice-wait" role="status">
            집계를 불러오고 있어요.
          </p>
        )
      ) : (
        <Entries
          key={round}
          site={site}
          open={settings.open}
          url={url}
          total={summary && summary.approvedCount + summary.pendingCount + summary.hiddenCount}
          refresh={refresh}
          onSetup={() => setPlace("setup")}
          same={same}
          away={away}
          here={here}
          lost={lost}
        />
      )}
      {/* 저장하는 중에 다른 메뉴에 다녀와도 결과와 잠금이 이어지게 숨기기만 한다. */}
      {settings && !broken && (
        <Setup
          hidden={!inSetup}
          site={site}
          settings={settings}
          url={url}
          draft={draft?.site === site ? draft.config : undefined}
          onDraft={(config) => onDraft({ site, config })}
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

const STATES: Record<Moderation, string> = {
  pending: "확인 전",
  approved: "집계에 넣음",
  hidden: "숨김",
};
const ACTIONS: Record<Moderation, [label: string, to: Moderation, done: string][]> = {
  pending: [
    ["집계에 넣기", "approved", "집계에 넣었어요."],
    ["숨기기", "hidden", "숨겼어요."],
  ],
  approved: [
    ["집계에서 빼기", "pending", "집계에서 뺐어요."],
    ["숨기기", "hidden", "숨겼어요."],
  ],
  hidden: [["확인 전으로 되돌리기", "pending", "확인 전으로 되돌렸어요."]],
};
// 상태는 창업자가 고른 것이다. 실제로 센 수는 집계에만 있다. 서버는 정리를 마친 의견만 센다.
const UNREADY = "내용을 정리하지 못해 집계 숫자에는 들어가지 않아요.";
const unready = (item: VoiceEntry) =>
  item.moderation === "approved" && item.refinement.status !== "ready";

function Entries({
  site,
  open,
  url,
  total,
  refresh,
  onSetup,
  same,
  away,
  here,
  lost,
}: {
  site: string;
  open: boolean;
  url?: string;
  // 받은 의견의 수. 모르면 undefined
  total?: number;
  refresh: () => Promise<void>;
  onSetup: () => void;
  same: () => Promise<void>;
  away: { current: boolean };
  here: { current: boolean };
  lost: Lost;
}) {
  // undefined면 아직 읽지 않았거나 개인정보 보호를 위해 비운 것이다.
  const [items, setItems] = useState<VoiceEntry[]>(),
    [next, setNext] = useState<string | null>(null),
    [filter, setFilter] = useState<VoiceFilter>({}),
    [busy, setBusy] = useState(true),
    [trouble, setTrouble] = useState<Trouble | "more">(""),
    [said, say] = useState("");
  const reading = useRef<AbortController>(undefined);

  async function load(asked: VoiceFilter, before?: string) {
    away.current = false;
    reading.current?.abort();
    const mine = (reading.current = new AbortController());
    setBusy(true);
    setTrouble("");
    say("");
    if (!before) {
      setItems(undefined);
      setNext(null);
    }
    try {
      await same();
      if (mine.signal.aborted) return;
      const page = await voiceEntries(site, { ...asked, before }, mine.signal);
      if (mine.signal.aborted) return;
      setItems((now = []) =>
        before
          ? [...now, ...page.items.filter((i) => !now.some((n) => n.entryId === i.entryId))]
          : page.items,
      );
      setNext(page.next);
    } catch (e) {
      if (mine.signal.aborted || lost(e)) return;
      if (before && statusOf(e) === 404) {
        // 이어 읽을 자리가 사라졌다. 같은 자리를 다시 묻지 않는다.
        await load(asked);
        return say("목록이 바뀌어 처음부터 다시 불러왔어요.");
      }
      const why = troubleOf(e);
      if (before && why === "failed") return setTrouble("more");
      setItems(undefined);
      setNext(null);
      setTrouble(why);
    } finally {
      if (!mine.signal.aborted) setBusy(false);
    }
  }
  useEffect(() => {
    // 설정을 읽는 사이에 창을 벗어났으면 보겠다고 할 때까지 읽지 않는다.
    if (away.current) setBusy(false);
    else void load(filter);
    // 신청 목록처럼 창을 벗어나면 방문자가 쓴 내용을 지운다.
    const clear = () => {
      reading.current?.abort();
      setItems((now) => (now?.length ? undefined : now));
      setNext(null);
      setBusy(false);
      setTrouble("");
      say("");
    };
    window.addEventListener("pagehide", clear);
    window.addEventListener("blur", clear);
    return () => {
      reading.current?.abort();
      window.removeEventListener("pagehide", clear);
      window.removeEventListener("blur", clear);
    };
  }, []);

  if (trouble && trouble !== "more")
    return <Broken trouble={trouble} checking={false} onRetry={() => void load(filter)} />;
  const filtered = !!(filter.kind || filter.moderation);
  const again = () => {
    void load(filter);
    void refresh();
  };
  if (items && !items.length && !filtered)
    return <Empty open={open} url={url} onSetup={onSetup} onAgain={again} />;
  const narrow = (part: VoiceFilter) => {
    const asked = { ...filter, ...part };
    setFilter(asked);
    void load(asked);
  };
  return (
    <div aria-busy={busy}>
      {/* 아직 받은 의견이 없으면 읽는 동안에도 고를 것이 없다. */}
      {!(busy && !items && !filtered && total === 0) && (
        <div className="g-voice-filter">
          <select
            aria-label="종류"
            value={filter.kind ?? ""}
            onChange={(e) => narrow({ kind: (e.target.value || undefined) as VoiceFilter["kind"] })}
          >
            <option value="">리뷰와 설문</option>
            <option value="review">리뷰</option>
            <option value="survey">설문</option>
          </select>
          <select
            aria-label="상태"
            value={filter.moderation ?? ""}
            onChange={(e) => narrow({ moderation: (e.target.value || undefined) as Moderation | undefined })}
          >
            <option value="">모든 상태</option>
            {Object.entries(STATES).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
          <button type="button" className="g-btn" onClick={again}>
            새로 확인
          </button>
        </div>
      )}
      <p className="g-voice-said" role="status">
        {busy && !items ? "의견을 불러오고 있어요." : said}
      </p>
      {!busy && !items && (
        <p className="g-voice-sub">개인정보 보호를 위해 내용을 숨겼어요. ‘새로 확인’을 눌러 주세요.</p>
      )}
      {items && !items.length && <p className="g-voice-sub">고른 조건에 맞는 의견이 없어요.</p>}
      {!!items?.length && (
        <ul className="g-voice-list">
          {items.map((item) => (
            <Card
              key={item.entryId}
              site={site}
              item={item}
              here={here}
              lost={lost}
              refresh={refresh}
              onItem={(changed, done) => {
                // 고른 상태와 달라져도 바로 되돌릴 수 있게 다시 확인할 때까지 그 자리에 둔다.
                setItems((now) => now?.map((i) => (i.entryId === changed.entryId ? changed : i)));
                say(unready(changed) ? UNREADY : done);
                void refresh();
              }}
            />
          ))}
        </ul>
      )}
      {trouble === "more" && (
        <p className="g-voice-err" role="alert">
          이전 의견을 불러오지 못했어요. ‘이전 의견 더 보기’를 다시 눌러 주세요.
        </p>
      )}
      {next && (
        <div className="g-voice-more">
          <button
            type="button"
            className="g-btn g-btn--md"
            aria-disabled={busy}
            onClick={() => !busy && void load(filter, next)}
          >
            {busy ? "불러오는 중…" : "이전 의견 더 보기"}
          </button>
        </div>
      )}
    </div>
  );
}

function Empty({
  open,
  url,
  onSetup,
  onAgain,
}: {
  open: boolean;
  url?: string;
  onSetup: () => void;
  onAgain: () => void;
}) {
  const [copied, set] = useState<boolean>();
  return (
    <div className="g-empty">
      <div>
        <h2>방문자가 남긴 의견을 여기서 봐요</h2>
        <p role="status">
          {copied
            ? "링크를 복사했어요. 원하는 곳에 붙여 넣어 보내세요."
            : copied === false
              ? "복사하지 못했어요. ‘사이트 보기’로 열린 주소를 복사해 주세요."
              : !open
                ? "지금은 의견 접수가 꺼져 있어요."
                : url
                  ? "아직 받은 의견이 없어요. 페이지 주소를 알려 보세요."
                  : "아직 받은 의견이 없어요. 페이지를 공개하면 받을 수 있어요."}
        </p>
        {!open ? (
          <button type="button" className="g-btn g-btn--lg" onClick={onSetup}>
            받기 설정 열기
          </button>
        ) : (
          url && (
            <button
              type="button"
              className="g-btn g-btn--lg"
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
          )
        )}
        <button type="button" className="g-btn g-btn--lg" onClick={onAgain}>
          새로 확인
        </button>
      </div>
    </div>
  );
}

function Card({
  site,
  item,
  onItem,
  refresh,
  here,
  lost,
}: {
  site: string;
  item: VoiceEntry;
  onItem: (changed: VoiceEntry, done: string) => void;
  refresh: () => Promise<void>;
  here: { current: boolean };
  lost: Lost;
}) {
  const box = useRef<HTMLLIElement>(null),
    sending = useRef(false),
    before = useRef(item.moderation);
  const [busy, setBusy] = useState(false),
    [failed, fail] = useState("");
  const { rating, comment, tags } = item.payload;
  const head = "voice-" + item.entryId;
  useEffect(() => {
    if (before.current === item.moderation) return;
    before.current = item.moderation;
    // 누른 버튼이 사라졌으면 같은 의견의 버튼으로 포커스를 옮긴다.
    if (document.activeElement === document.body) box.current?.querySelector("button")?.focus();
  }, [item.moderation]);
  async function move(to: Moderation, done: string) {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    fail("");
    try {
      const changed = await moderateVoice(site, item.entryId, to);
      if (here.current) onItem(changed, done);
    } catch (e) {
      if (lost(e)) return;
      if ((statusOf(e) ?? 500) < 500) return fail("바꾸지 못했어요. 다시 눌러 주세요.");
      // 바뀐 뒤 답만 끊겼을 수 있다. 다시 보내도 결과는 같다.
      fail("바뀌었는지 확인하지 못했어요. 다시 눌러 주세요.");
      void refresh();
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }
  return (
    <li ref={box} aria-busy={busy}>
      <div className="g-voice-top" id={head}>
        <b>{item.kind === "review" ? `리뷰 ★ ${rating}` : "설문"}</b>
        <time dateTime={item.receivedAt}>{moment(item.receivedAt)}</time>
        <span className={"g-voice-state" + (item.moderation === "approved" ? " in" : "")}>
          {STATES[item.moderation]}
        </span>
      </div>
      {item.kind === "review" ? (
        <>
          {comment && <p>{comment}</p>}
          {!!tags?.length && <div className="g-voice-tags">{tags.join(", ")}</div>}
        </>
      ) : item.surveyAnswers?.length ? (
        <dl>
          {item.surveyAnswers.map((a) => (
            <div key={a.id}>
              <dt>{a.label}</dt>
              <dd>{a.type === "rating" ? a.value + "점" : a.value}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p>답한 질문이 없어요.</p>
      )}
      {item.refinement.piiMasked && (
        <small className="g-voice-warn">
          연락처처럼 보이는 내용이 있어요. 집계에는 별점과 고른 항목만 들어가요.
        </small>
      )}
      {unready(item) && <small className="g-voice-warn">{UNREADY}</small>}
      {failed && (
        <p className="g-voice-err" role="alert">
          {failed}
        </p>
      )}
      <div className="g-voice-acts">
        {ACTIONS[item.moderation].map(([label, to, done], i) => (
          <button
            key={i}
            type="button"
            className="g-btn g-btn--md"
            aria-describedby={head}
            aria-disabled={busy}
            // 두 번 누르기의 두 번째가 바뀐 버튼에 닿아 되돌리지 않게 한다.
            onClick={(e) => e.detail < 2 && void move(to, done)}
          >
            {label}
          </button>
        ))}
      </div>
    </li>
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

function Summary({ summary, config }: { summary: VoiceSummary; config: VoiceConfig }) {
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
        ‘집계에 넣기’를 누른 의견만 세요. 여기 숫자는 방문자에게 보이지 않아요.
      </p>
      {left > 0 && (
        <p className="g-voice-sub">
          집계에 넣은 의견 중 {left}건은 이전 설문의 답이거나 내용을 정리하지 못해 빠져 있어요.
        </p>
      )}
      {!counted && (
        <>
          <h2>아직 집계한 의견이 없어요</h2>
          <p className="g-voice-sub">‘받은 의견’에서 ‘집계에 넣기’를 누르면 여기에 숫자가 모여요.</p>
        </>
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
              <h2>좋았던 점</h2>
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
  here,
  lost,
}: {
  hidden: boolean;
  site: string;
  settings: VoiceSettings;
  url?: string;
  draft?: VoiceConfig;
  onDraft: (config: VoiceConfig) => void;
  // 이 내용을 저장했다. 화면을 떠난 뒤에도 부른다.
  onSent: (config?: VoiceConfig) => void;
  onSaved: (now: VoiceSettings) => void;
  onOpen: (open: boolean) => void;
  refresh: () => Promise<void>;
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
    onDraft({ ...form, ...part });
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
      const now = await saveVoice(site, clean);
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
      const now = await setVoiceOpen(site, open);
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
              고를 수 있는 좋았던 점 (한 줄에 하나, 8개까지)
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
                    />
                  )}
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
