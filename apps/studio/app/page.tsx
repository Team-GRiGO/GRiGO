"use client";
import { attachmentIdentity } from "./attachment-identity";
import { useEffect, useMemo, useState, useRef } from "react";
import { contentOf, type FormConfig, Landing, offline, Spec, textOf } from "@grigo/renderer";
import { StudioPhotos } from "./editor-images";
import {
  askFirst,
  DRAFT_CHANGED,
  detailOf,
  domainPublishing,
  localPageLinks,
  namedAddress,
  domains,
  start,
  edit,
  editIssue,
  cancel,
  poll,
  report,
  reportDetail,
  proposal,
  publish,
  collects,
  setCollects,
  isApplied,
  unpublish,
  PublicationUnknown,
  reopen,
  addressOf,
  me,
  loadDraft,
  openSite,
  login,
  logout,
  siteImageIssue,
  statusOf,
  heldPhotoPage,
  stockPhotoIssue,
  GIVE_UP_MS,
  MAX_UPLOAD_FILES,
  RETRY_MS,
  uploadFile,
  Founder,
  Job,
  Report,
  Proposal,
  SavedDraft,
} from "./api";
import {
  Analysis,
  briefing,
  canAdvise,
  emptyReport,
  NotCollecting,
  NotOpen,
  type Stage,
  stageOf,
} from "./analysis";
import { Compare } from "./compare";
import { Choose, Confirm } from "./confirm";
import { Home } from "./home";
import { Device, Draft, EditBar, useEditor } from "./editor";
import { BookingSetup } from "./booking";
import { FormSetup } from "./forms";
import { Login } from "./login";
import { nameOfSite, pitchOf, renameSite } from "./proposal";
import {
  LATER,
  LIMIT,
  REVIEWS,
  lines,
  useQuestions,
  withAnswers,
} from "./questions";
import { ClosedNotice, PublishCheck, PublishDone, TakeDown } from "./publish";
import { publishFailure, reopenExpired, useRelease } from "./release";
import { ReleaseHistory } from "./release-history";
import {
  Account,
  SiteCard,
  Chat,
  Message,
  PAGES,
  SessionCheck,
  StudioNav,
  Tab,
  STEPS,
  ViewBar,
} from "./studio";
import { AddPage, SitePicker, selectedFounder, usePages } from "./workspaces";
import { linkWarning, PageSettings } from "./page-links";
import { sharedFrame } from "./shared-frame";
import { useDraftSave } from "./save";
import {
  type Asked,
  forget,
  keepAsk,
  keepDraft,
  keepSent,
  keptAsk,
  keptDraft,
  sentDrafts,
  TAB,
} from "./tab";
import {
  BUSY,
  DRAINING,
  finish,
  Fix,
  FIX_FAILED,
  FIX_CHOICE,
  FIX_REASONS,
  fixOpening,
  MAKE_REASONS,
  MAKE_STOPPED,
  NO_SITE,
  objectOf,
  opening,
  PUBLISH_CHOICE,
  PUBLISH_BLOCKS,
  PUBLISH_REASONS,
  PUBLISH_UNSURE,
  ready,
  SAVED_ELSEWHERE,
  TOO_LONG,
} from "./talk";

const same = (a: Spec, b: Spec) => contentOf(a) === contentOf(b);

type Built = Job & { spec: Spec };
// 탭에 남은 초안과 서버의 초안 중 무엇을 이어 쓸지. ask는 다른 창에서 공개해 둘의 내용이 다른 것이다.
function whose(kept: Draft | null, job: Built) {
  if (!kept || kept.jobId !== job.jobId) return "server";
  if (kept.revision === job.revision) return "kept";
  // 복원은 초안의 내용이 아니라 공개 기준만 변경한다.
  if (job.restoredRevision === job.revision && kept.revision < job.revision) return "kept";
  // 응답을 받지 못했지만 이 탭의 공개가 끝난 것이면 그 뒤에 고친 내용을 새 번호로 이어 쓴다.
  const shipped =
    kept.revision + 1 === job.revision &&
    sentDrafts().some(
      (d) =>
        d.jobId === kept.jobId &&
        d.revision === kept.revision &&
        same(d.spec, job.spec),
    );
  if (shipped) return "shipped";
  return same(kept.spec, job.spec) ? "server" : "ask";
}

const draftOf = ({ spec, jobId, revision, baseRelease }: SavedDraft): Draft => ({
  baseRelease,
  spec,
  jobId,
  revision,
});

// 미리보기에서 고른 요소를 채팅에서 부르는 말. 나머지는 글이다.
const KINDS: Record<string, string> = { heading: "제목", button: "버튼" };

// 이전 주제가 분명할 때만 잘라낸다. "수채화를 배우는" 같은 설명은 유지한다.
function newTopic(text: string) {
  const target = text.replace(/^[^.!?。！？\r\n]+?(?:사이트에서|페이지에서|대신|말고)\s+/, "");
  const change = target.match(
    /^(.+?)(?:홈페이지|사이트|페이지)로\s*(?:새로\s*)?(?:바꿔|바꾸|변경|전환|만들|교체|개편|리뉴얼)/s,
  );
  if (!change) return;
  const topic = change[1].trim();
  if (/^(?:다른|새|새로운|한|단일|원|한\s*장|[0-9]+|여러|홈)?$/.test(topic)) return;
  if (/(?:느낌의|고급스러운|깔끔한|세련된|심플한|예쁜|보기\s*좋은|반응형|모바일용?|영어|영문|한국어|한글|일본어|중국어|다국어|짧은|긴)$/.test(topic)) return;
  if (/제목|문구|버튼|링크|메뉴|섹션|이미지|배경|주소|이름|히어로|hero|첫\s*화면|분위기/i.test(topic)) return;
  if (/(?:디자인|사진)(?:만|을|를|은|는)?$/.test(topic)) return;
  if (/(?:디자인|사진)[을를]\s/.test(topic) && !/는\s/.test(topic)) return;
  return target;
}

// 새로고침하면 브라우저가 기다리던 요청을 끊고, 사라지는 화면에서도 그 뒤의 코드를 실행한다.
// Chromium은 사라지는 화면에서 타이머가 돌지 않아 여기서 멈춘다. Firefox와 WebKit은 계속 돌아 leaving도 함께 본다.
const stillHere = () => new Promise<void>((done) => setTimeout(done, 0));

// 로그아웃하면 key를 바꿔 화면을 새로 만든다. 이전 계정의 초안, 대화, 보고서가 메모리에 남지 않는다.
export default function Page() {
  const [turn, next] = useState(0);
  return <Studio key={turn} onSignedOut={() => next((now) => now + 1)} />;
}

function Studio({ onSignedOut }: { onSignedOut: () => void }) {
  const [screen, show] = useState(""),
    [founder, sign] = useState<Founder | null>(null),
    // 관리 API에서 로그인 상태를 확인했는지. ready가 아닐 때 founder의 null은 비로그인이 아니라 아직 모르는 것이다.
    [session, setSession] = useState<"checking" | "failed" | "ready">(
      "checking",
    );
  // 로그인한 계정의 사이트. 모든 요청은 이 사이트로만 보낸다.
  const site = founder?.siteId?.replace(/^founder-/, "") || "";
  // a: 내 사이트, form: 신청 받기, booking: 예약 받기, me: 계정, b·review: 분석, check·done: 공개 확인·완료
  const [view, setView] = useState("a"),
    [device, setDevice] = useState<Device>("pc"),
    [page, setPage] = useState(0);
  // 채팅 화면의 자리. API 명세가 정해지면 대화와 진행 단계를 응답 값으로 바꾼다.
  const [messages, setMessages] = useState<Message[]>([]),
    [draft, setDraft] = useState(""),
    // reading은 만들기 전에 물을 것을 찾는 중, asking은 답을 기다리는 중이다.
    [phase, setPhase] = useState<
      "idle" | "reading" | "asking" | "making" | "fixing" | "done" | "failed"
    >("idle"),
    [step, setStep] = useState(0);
  const [id, setId] = useState(""),
    [waiting, wait] = useState(false),
    // 지금 화면의 초안. 다시 만들거나 고치는 중이면 작업 번호가 id와 다르다.
    [made, setMade] = useState<Draft>(),
    [fix, setFix] = useState<Fix>();
  const spec = made?.spec,
    working = phase === "reading" || phase === "making" || phase === "fixing",
    // 이전 초안이 있어도 새로 만드는 동안에는 고치거나 공개하지 않는다.
    locked = working || phase === "asking";
  // 아직 페이지에 넣지 않은 신청 폼과, 채팅에서 폼을 요청한 글
  const [form, setForm] = useState<FormConfig>(),
    [formAsk, setFormAsk] = useState("");
  // null은 서버에 아직 이 사이트의 분석이 없는 것이다.
  const [found, stats] = useState<Report | null>(),
    [p, compare] = useState<Proposal>();
  // 적용을 마친 시안. 화면을 나갔다 와도 다시 적용하지 않게 남겨 둔다.
  const [applied, setApplied] = useState<{ id: string; url: string }>();
  const [notice, say] = useState(""),
    [busy, lock] = useState(false);
  const [photoPage, setPhotoPage] = useState<{path: string; notice: string; advice: string}>();
  // 서버에 만들던 초안이 있는지. 비어 있지 않으면 아직 모르는 것이라 새로 만들지 않는다.
  const [finding, setFinding] = useState<"" | "checking" | "failed">("");
  const looking = useRef(0); // 로그아웃하거나 다시 확인하면 올려 늦은 응답을 버린다.
  const extras = usePages(site, page, busy, say);
  const visibleExtra = useMemo(() => spec && extras.active
    ? sharedFrame(spec, extras.active) : extras.active?.spec, [spec, extras.active]);
  const shared = visibleExtra !== extras.active?.spec;
  const localPages = localPageLinks && extras.enabled && !!(extras.pages.length || spec?.links?.length);
  function removePage() {
    extras.editor.reset();
    editing.clear();
    extras.save(extras.pages.filter((_, index) => index !== page - 1));
    setPage(0);
  }
  const { published, closed, release: mainRelease, open, ...publication } = useRelease(
    site,
    spec,
  );
  // 이전 공개본은 고칠 수 없다. 사진 때문에 다시 열지 못한 경우에만 새 초안의 공개 확인으로 안내한다.
  const [heldRelease, setHeldRelease] = useState<{site: string; until: string; where: string}>();
  const blockedAt = mainRelease === "closed" && heldRelease?.site === site && heldRelease.until === closed
    ? heldRelease.where : undefined;
  const release = blockedAt ? "draft" : mainRelease === "live" && extras.changed ? "edited" : mainRelease;
  // 방문 기록을 모으는지
  const [collect, setCollect] = useState(true),
    [storing, setStoring] = useState(0),
    saved = useRef(Promise.resolve());
  const shipping = view === "check" || view === "done";
  // 분석이 없는 사이트는 공개했으면 기록을 모으는 중으로, 아니면 공개 전으로 보여준다.
  const shown = published?.spec ?? spec,
    r =
      found ??
      (found === null && open
        ? emptyReport(shown)
        : undefined),
    stage: Stage | undefined = r
      ? open && !collect
        ? "off"
        : stageOf(r)
      : found === null
        ? "closed"
        : undefined;
  // 이전 초안이 있는데 새로 만들게 되는 글. 팝업에서 고를 때까지 보내지 않는다.
  const renew = useRef<HTMLDialogElement>(null),
    pending = useRef({ text: "", files: [] as File[] }),
    [sent, clearFiles] = useState(0),
    [restoredFiles, setRestoredFiles] = useState<{ seq: number; files: File[] }>({
      seq: 0,
      files: [],
    }),
    attachmentKey = useRef(attachmentIdentity()),
    uploadedFiles = useRef(new Map<string, string>()),
    uploadKeys = useRef(new Map<string, string>()),
    askedFiles = useRef<File[]>([]);
  // 다른 창에서 공개한 내용과 이 창에서 고친 내용. 고를 때까지 탭에 남은 초안을 바꾸지 않는다.
  const [choice, choose] = useState<{ mine: Draft; mineJob: Built; job: Built }>();
  const takeDown = useRef<HTMLDialogElement>(null),
    viewBox = useRef<HTMLElement>(null);
  const askTakeDown = () => takeDown.current?.showModal();
  // 좁은 화면은 채팅(#make)과 화면(#view)을 따로 보여준다. 넓은 화면은 둘 다 나란히 보인다.
  const [narrow, setNarrow] = useState(false);
  // 만드는 중에 진행 상황을 확인하지 못한 상태. lost는 멈추고 다시 시도를 기다리는 것, checking은 다시 확인하는 것이다.
  const [signal, setSignal] = useState<"" | "lost" | "checking">("");
  const lost = signal === "lost";
  // 마지막으로 보낸 요청 문장과 그 순번. 멈춘 요청의 늦은 응답은 순번이 달라 버려진다.
  const asked = useRef(""),
    run = useRef(0),
    // 만들기 전 질문을 마친 요청. 만들지 못해 그대로 다시 보낼 때 또 묻지 않는다.
    told = useRef(""),
    // 만들기를 보낸 뒤 화면을 떠나려 한 적이 있는지. 닫기를 취소했는지는 알 수 없어 다음에 보낼 때까지 둔다.
    leaving = useRef(false),
    // 이전 초안의 내용을 고른 뒤에 되살릴 요청
    heldAsk = useRef<Asked>(undefined);
  // 되살린 요청을 첫 화면 입력창에도 돌려놓는다. 이전 초안이 없으면 첫 화면에서 제작 화면으로 가는 메뉴가 없다.
  const [homeText, setHomeText] = useState("");
  const briefed = useRef<string>(undefined),
    proposed = useRef(""); // 채팅에 마지막으로 설명한 시안
  const opened = useRef(false),
    focusChat = useRef(false);
  const making = screen === "#make" || screen === "#view";
  const pane = screen === "#view" ? "view" : "chat";
  const chat = useRef<HTMLTextAreaElement>(null);
  const editing = useEditor({
    draft: made,
    setDraft: setMade,
    busy,
    say,
    onAsk: () => {
      if (narrow && pane === "view") {
        focusChat.current = true;
        openChat();
      } else chat.current?.focus();
    },
  });
  // 편집을 마치고 1초 뒤 서버에 초안을 저장한다. 탭을 닫거나 다른 기기에서 열어도 이어 쓴다.
  const saving = useDraftSave({
    site,
    checking: session !== "ready",
    draft: made,
    hasUnsavedPages: extras.hasUnsavedPages,
    paused: working || waiting,
    onExpired: expire,
    canChoose,
  });
  // 미리보기에서 고른 요소는 채팅에도 담긴다. 메인 페이지를 보고 있을 때만 고른 것으로 본다.
  const picked =
    view === "a" && page === 0
      ? spec?.blocks.find((b) => b.id === editing.editor.selected)
      : undefined;
  const kind = picked && (picked.props ? "섹션" : (KINDS[picked.type] ?? "글"));
  // 분석을 열면 채팅으로 보고한다. 기록이 모인 정도가 바뀔 때만 다시 말한다.
  useEffect(() => {
    const summaryKey = [stage, r?.baseRelease, r?.asOf, r?.journey?.move].join("/");
    if (view !== "b" || !stage || briefed.current === summaryKey) return;
    briefed.current = summaryKey;
    add({
      who: "ai",
      text: briefing(stage, r),
      briefing: !!r && stage === "ready" && canAdvise(r),
    });
  }, [view, stage, r]);
  // 만든 뒤 AI가 묻는 것. 요소를 골라 둔 동안에는 입력창이 그 요소를 고치는 데 쓰인다.
  const questions = useQuestions({
    draft,
    setDraft,
    input: chat,
    // 좁은 화면에서는 누를 때마다 자판이 올라오지 않게 둔다.
    onFocus: () => {
      if (!narrow) chat.current?.focus();
    },
    onLater: () => add({ who: "ai", text: LATER }),
    onTooLong: () => add({ who: "ai", text: TOO_LONG }),
    onDone: (first, list, answers) => {
      const text = withAnswers(first, list, answers);
      add(
        ...list.flatMap((q, i): Message[] =>
          answers[i]
            ? [
                { who: "ai", text: q.text },
                { who: "me", text: answers[i] },
              ]
            : [],
        ),
        ...opening(""),
      );
      asked.current = told.current = text;
      leaving.current = false;
      void build(site, text, true);
    },
  });
  // 분석 화면을 보는 중. 나머지 화면의 채팅은 내 사이트를 고친다.
  const analysis = view === "b" || view === "review";
  const asking =
    (phase === "done" || phase === "asking") && !analysis && !!questions.state;
  const answering =
    asking && !picked && questions.now?.type === "text"
      ? questions.now
      : undefined;
  const writes = useRef(new Map<string, string>());
  // 접수 응답을 못 받은 요청은 같은 키와 최초 version으로 다시 보낸다.
  const versions = useRef(new Map<string, number>());
  // 공개본을 고르지 않고 새로 만드는 동안에만 쓴다. 이전 초안의 자동 저장에는 넘기지 않는다.
  // 실패·중단 후에도 이 창에서 같은 초안을 저장하기 전까지는 처음 확인한 버전을 쓴다.
  const generationBase = useRef<{ site: string; draft: Draft; shown: Draft[]; localVersion: number; version?: number }>(undefined);
  // 지금 보낸 만들기가 쓰는 generationBase
  const makingBase = useRef<typeof generationBase.current>(undefined);
  useEffect(() => {
    const base = generationBase.current;
    if (base && (base.site !== site || base.draft !== made || saving.conflict))
      generationBase.current = undefined;
  }, [site, made, saving.conflict]);
  // 같은 내용을 다시 보내면 같은 키를 쓴다. 끝난 요청은 writes에서 지운다.
  function keyFor(hash: string) {
    const key = writes.current.get(hash) || crypto.randomUUID();
    writes.current.set(hash, key);
    return key;
  }
  // 늦은 응답이 그사이 새로 만든 키를 지우지 않게 자기 키일 때만 지운다.
  function dropKey(hash: string, key: string) {
    if (writes.current.get(hash) === key) {
      writes.current.delete(hash);
      versions.current.delete(hash);
    }
  }
  // 만들기 요청의 본문과, 같은 요청인지 알아보는 값
  const bodyOf = (text: string, asked: boolean, fileIds: string[] = []) => ({
    prompt: text,
    ...(asked && { asked: true as const }),
    ...(fileIds.length ? { fileIds } : {}),
  });
  const hashOf = (
    site: string,
    text: string,
    asked: boolean,
    fileIds?: string[],
  ) => JSON.stringify({ site, ...bodyOf(text, asked, fileIds) });
  // 접수 응답을 기다리는 만들기나 수정 요청
  const sending = useRef("");
  // 이 탭에서 접수한 작업은 초안 버전을 한 번 올린다. 이후 저장은 내 결과로 인정하지 않는다.
  const acceptedVersions = useRef(new Map<string, number>());
  async function requestAI(hash: string, turn: number, of: string, send: (version: number | undefined, key: string) => Promise<Job>, shownVersion?: number) {
    const resending = versions.current.has(hash);
    // version 없이 남은 옛 키는 그때 본문 그대로 version 없이 보내야 같은 요청이다.
    const unversioned = !resending && writes.current.has(hash);
    for (let attempt = 0; ; attempt++) {
      // 재전송은 처음 보낸 version을 유지한다. 대기 중인 저장만 취소한다.
      saving.cancelScheduled();
      const key = keyFor(hash);
      const version = unversioned
        ? undefined
        : versions.current.get(hash) ?? shownVersion ?? saving.currentVersion();
      if (version !== undefined) versions.current.set(hash, version);
      sending.current = hash;
      try {
        const job = await send(version, key);
        if (version !== undefined) acceptedVersions.current.set(job.jobId, version + 1);
        dropKey(hash, key);
        return job;
      } catch (e) {
        const status = statusOf(e);
        if (status && status < 500) dropKey(hash, key);
        if (shownVersion !== undefined || attempt > 0 || status !== 409 || detailOf(e) !== DRAFT_CHANGED) throw e;
        // 첫 저장 응답이 끊겼어도 같은 초안을 다시 저장하면 서버가 이미 반영한 버전을 돌려준다.
        if (turn !== run.current) return;
        if (resending || !saving.isSaved()) {
          const elsewhere = await saving.flush();
          if (turn !== run.current || elsewhere) return;
          if (saving.currentVersion() !== version) continue;
        }
        const elsewhere = await saving.changed(of, (d) => acceptedVersions.current.get(d.jobId) === d.version);
        if (turn !== run.current || elsewhere) return;
      }
    }
  }
  function openView() {
    if (!narrow || pane === "view") return;
    opened.current = true;
    location.hash = "view";
  }
  // 채팅에서 열었으면 뒤로 가서 기록이 쌓이지 않게 한다.
  function openChat() {
    if (opened.current) history.back();
    else location.replace("#make");
  }
  function record(on: boolean) {
    setCollect(on);
    setStoring((n) => n + 1);
    // 빠르게 여러 번 바꿔도 누른 순서대로 저장한다.
    const mine: Promise<void> = saved.current
      .then(() => setCollects(site, on))
      .then(
        () => on,
        (e) => {
          // 저장된 뒤 응답만 끊겼을 수 있으니 다시 누르라고 하지 않고 서버의 지금 값을 보여준다.
          error(
            e,
            "방문 기록 설정을 바꾸는 중에 문제가 생겼어요.\n지금 설정을 확인해 주세요.",
          );
          return collects(site).catch(() => !on);
        },
      )
      .then((now) => {
        // 그사이 또 바꿨으면 마지막 결과만 보여준다.
        if (saved.current === mine) setCollect(now);
        setStoring((n) => n - 1);
      });
    saved.current = mine;
  }
  // 화면을 옮긴 횟수. 늦게 온 실패를 이미 떠난 화면의 것으로 가려낸다.
  const visit = useRef(0);
  // A restore owns the preview until the server confirms its result.
  const restoring = useRef(false);
  function go(next: string) {
    if (restoring.current) return;
    visit.current++;
    setView(next);
    setPhotoPage(undefined);
    say("");
  }
  function error(e: unknown, text: string, at = visit.current) {
    if (statusOf(e) === 401) return expire();
    if (at === visit.current) say(text);
  }
  function add(...next: Message[]) {
    setMessages((now) => [...now, ...next]);
  }
  function restoreAttachments(files?: File[]) {
    if (files?.length)
      setRestoredFiles((now) => ({ seq: now.seq + 1, files }));
  }
  function failed(
    text: string,
    reason = "사이트를 만들지 못했어요. 내용을 확인하고 다시 보내주세요.",
    files?: File[],
    // 화면을 떠나면서 끊긴 것이면 새로고침한 화면이 이어 가도록 남긴 요청과 키를 지우지 않는다.
    left = false,
  ) {
    if (!left) sessionStorage.removeItem(TAB.ask);
    setPhase("failed");
    // 다시 보낼 수 있게 요청 문장과 첨부 파일을 입력창에 돌려놓는다.
    setDraft((now) =>
      !now.trim() ? text : now.includes(text) ? now : text + "\n" + now,
    );
    restoreAttachments(files);
    add({ who: "ai", text: reason });
  }
  // 고치지 못하면 페이지와 되돌리기 기록은 그대로 두고, 보낸 문장·고른 부분·첨부를 돌려놓는다.
  function unfixed(from: Fix, text = FIX_FAILED) {
    sessionStorage.removeItem(TAB.fix);
    setPhase("done");
    // 모아 보낸 답은 확인하는 자리에 그대로 있다. 새로고침해 질문이 없으면 문장으로 돌려놓는다.
    if (!from.answers || !questions.state) {
      // 첨부가 있는 실패 요청은 새로 쓰던 문장과 함께 되돌려 첨부의 사용 의도를 잃지 않는다.
      setDraft((now) =>
        from.files?.length
          ? !now.trim() ? from.text : now.includes(from.text) ? now : from.text + "\n" + now
          : now || from.text,
      );
    }
    if (from.id) editing.select(from.id);
    // 질문 답변 요청에는 첨부가 허용되지 않는다(ask/onAnswers).
    restoreAttachments(from.files);
    add({ who: "ai", text });
  }
  function openForm(request = "") {
    setFormAsk(request);
    // 폼은 메인 페이지에 들어간다.
    extras.editor.reset();
    setPage(0);
    go("form");
    openView();
  }
  function openBooking() {
    go("booking");
    openView();
  }
  function fixed(from: Fix, next: Draft, reason?: string, wantsForm?: boolean) {
    sessionStorage.removeItem(TAB.fix);
    setPhase("done");
    if (wantsForm) {
      // 내용이 그대로여도 서버의 초안은 이 작업으로 바뀌었다. 맞춰 두어야 폼을 넣을 때 저장이 막히지 않는다.
      editing.replace(next);
      saving.sync(next);
      setMessages(finish);
      // 답한 내용이 이미 들어갔으면 다시 보내지 않게 닫는다.
      const changed = !!made && !same(made.spec, next.spec);
      if (from.answers && changed) questions.close();
      add({
        who: "ai",
        text: (changed ? "페이지를 바꿨어요. " : "") + "신청 폼은 ‘신청 받기’ 화면에서 만들어요. 항목을 확인하고 페이지에 넣어 주세요.",
        reason,
      });
      return openForm(from.text);
    }
    // 내용은 같아도 새 작업과 version은 이어받는다. 되돌리기 항목은 늘리지 않는다.
    if (!made || same(made.spec, next.spec)) {
      setMade(next);
      saving.sync(next);
      return add({
        who: "ai",
        text: "페이지는 그대로 두었어요.",
        reason,
      });
    }
    editing.replace(next);
    saving.sync(next);
    setMessages(finish);
    if (from.answers) questions.close();
    add({
      who: "ai",
      text: reason
        ? "고칠 수 있는 부분만 바꿨어요."
        : from.answers
          ? "답한 내용 " + from.answers + "개를 넣었어요."
          : objectOf(from.kind || "페이지") + " 바꿨어요.",
      reason,
    });
  }
  useEffect(() => {
    const leave = () => {
      leaving.current = true;
    };
    addEventListener("beforeunload", leave);
    return () => removeEventListener("beforeunload", leave);
  }, []);
  // 화면을 떠나면서 끊긴 요청인지. 머무른 뒤 정말 끊긴 것일 수도 있지만 요청을 남기는 쪽이 안전하다.
  async function cutOff(e: unknown) {
    if (statusOf(e)) return false;
    await stillHere();
    return leaving.current;
  }
  useEffect(() => {
    const query = matchMedia("(max-width:860px)");
    const sync = () => setNarrow(query.matches);
    sync();
    query.addEventListener("change", sync);
    return () => query.removeEventListener("change", sync);
  }, []);
  useEffect(() => {
    if (!site) return;
    const before = saved.current;
    // 답을 기다리는 동안 바꿨으면 바꾼 것을 둔다.
    collects(site).then(
      (on) => {
        if (saved.current === before) setCollect(on);
      },
      (e) =>
        error(e, "방문 기록 설정을 불러오지 못했어요.\n새로고침해 주세요."),
    );
  }, [site]);
  // 공개 확인·완료 화면과 비교 화면은 늘 처음부터 보여준다.
  useEffect(() => {
    if (shipping || view === "review" || view === "history") viewBox.current?.scrollTo(0, 0);
  }, [view]);
  // 채팅이 화면에 나온 뒤에 입력창으로 옮긴다. 숨어 있을 때는 포커스가 가지 않는다.
  useEffect(() => {
    if (screen !== "#view") opened.current = false;
    if (screen === "#make" && focusChat.current) chat.current?.focus();
    focusChat.current = false;
  }, [screen]);
  // 로그인하지 않은 채 제작 화면에 있으면 로그인 화면으로 보낸다. 뒤로 가기로 다시 걸리지 않게 주소를 바꿔 넣는다.
  useEffect(() => {
    if (session === "ready" && !founder && making) location.replace("#login");
  }, [session, founder, making]);
  const [loginFailed, setLoginFailed] = useState(false);
  // 주소의 #login, #make, #view로 첫 화면과 로그인, 제작 화면을 나눠 브라우저 뒤로 가기가 동작하게 한다.
  useEffect(() => {
    const route = () => {
      if (restoring.current) {
        history.replaceState(null, "", "#view");
        show("#view");
        return;
      }
      show(location.hash);
    };
    route();
    addEventListener("hashchange", route);
    return () => removeEventListener("hashchange", route);
  }, []);
  // 처음 열 때와 로그인하고 돌아왔을 때, 새로고침할 때 관리 API에서 로그인 상태를 확인한다.
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    // 동의를 취소하고 돌아온 주소(/?denied=1)는 로그인 전 상태로 두고 주소만 정리한다.
    if (params.has("loginError")) setLoginFailed(true);
    if (params.has("denied") || params.has("loginError"))
      history.replaceState(null, "", location.pathname + location.hash);
    verify();
  }, []);
  async function verify() {
    let who: Founder | null;
    try {
      who = await me();
      if (who) who = await selectedFounder(who);
    } catch {
      // 확인하지 못한 것은 비로그인이 아니다. 이어서 볼 작업을 남겨 두고 다시 시도하게 한다.
      setSession("failed");
      return;
    }
    sign(who);
    setSession("ready");
    // 로그인이 풀린 것이면 같은 계정으로 다시 로그인했을 때 이어 가도록 탭에 남은 것을 그대로 둔다.
    if (!who) return;
    // 탭에 남은 생성 작업은 그 작업을 보낸 계정의 것이다. 계정이 바뀌었으면 버린다.
    const previousSite = sessionStorage.getItem("grigo-workspace");
    if (
      sessionStorage.getItem(TAB.user) !== who.userId ||
      (previousSite && previousSite !== who.siteId)
    ) forget();
    sessionStorage.setItem("grigo-workspace", who.siteId || "");
    sessionStorage.setItem(TAB.user, who.userId);
    const marketPrompt = sessionStorage.getItem("grigo-market-prompt");
    if (marketPrompt) {
      sessionStorage.removeItem("grigo-market-prompt");
      const copied = JSON.parse(marketPrompt) as { user: string; text: string };
      if (copied.user === who.userId) {
        setHomeText(copied.text);
        setDraft(copied.text);
      }
    }
    // 만들기 전에 묻던 중이었으면 이 탭의 다른 작업보다 먼저 되살린다.
    const ask = keptAsk();
    if (ask) {
      publication.readFresh();
      const kept = keptDraft();
      // 이 탭에 이전 초안이 없으면 서버에 있는지 확인한 뒤에 되살린다. 모르는 채 이어서 만들면 그 초안을 덮어쓴다.
      if (kept) await reviveWith(who, ask, kept);
      else if (!who.siteId) revive(who, ask, null);
      else await find(who);
      return;
    }
    // 아직 만든 적이 없는 계정은 불러올 초안도 없다.
    if (!who.siteId) return;
    publication.readFresh();
    const last = sessionStorage.getItem(TAB.job);
    const saved = sessionStorage.getItem(TAB.fix);
    if (saved) {
      // 고치던 중이었으면 고치기 전 초안을 되살리고 결과를 이어서 기다린다.
      const { job, fix, from } = JSON.parse(saved);
      setMade(from);
      setFix(fix);
      setId(job);
      wait(true);
      setPhase("fixing");
      asked.current = sessionStorage.getItem(TAB.prompt) || "";
      setMessages([
        ...finish(opening(asked.current)),
        ready,
        ...fixOpening(fix),
      ]);
    } else if (last) {
      // 새로 만들던 중이었으면 그동안 보이던 이전 초안도 되살린다.
      const kept = keptDraft();
      if (kept && kept.jobId !== last) setMade(kept);
      setId(last);
      wait(true);
      setPhase("making");
      asked.current = sessionStorage.getItem(TAB.prompt) || "";
      setMessages(opening(asked.current));
    } else await find(who);
  }
  // 이 탭에 이어 쓸 것이 없으면 서버에 저장한 초안을 연다. 없으면 지금처럼 첫 화면이다.
  // 확인하지 못하면 잠시 뒤 다시 확인한다. 없는 것으로 보고 첫 화면을 열면 새로 만들 때 서버의 초안을 덮어쓴다.
  // again은 사용자가 다시 시도한 것이다. 첫 확인이 실패하면 기다리지 않고 바로 알린다.
  async function find(who: Founder, again = false) {
    const turn = ++looking.current,
      live = () => turn === looking.current,
      since = Date.now(),
      pause = (ms: number) => new Promise((done) => setTimeout(done, ms));
    let saved: SavedDraft | null;
    // 바로 실패해도 다시 확인한 것이 보이도록 잠깐 둔다.
    if (again) await pause(600);
    else setFinding("checking");
    for (;;) {
      if (!live()) return;
      try {
        saved = await saving.load(
          who.siteId?.replace(/^founder-/, "") || "",
          live,
        );
        break;
      } catch {
        if (!live()) return;
        if (again || Date.now() - since >= GIVE_UP_MS) return setFinding("failed");
        await pause(RETRY_MS);
      }
    }
    if (!live()) return;
    setFinding("");
    // 만들기 전에 묻던 중이었으면 확인하는 동안 탭에 남겨 둔 요청을 이전 초안과 함께 되살린다.
    const ask = keptAsk();
    if (ask) {
      if (saved) keepDraft({ ...draftOf(saved), prompt: "" });
      return saved
        ? reviveWith(who, ask, draftOf(saved))
        : revive(who, ask, null);
    }
    if (!saved) return;
    // 탭에 남아 있던 초안처럼 연다. 그사이 다른 작업이 공개됐으면 두 내용 중에서 고르게 한다.
    keepDraft({ ...draftOf(saved), prompt: "" });
    setId(saved.jobId);
    wait(true);
    setPhase("making");
  }
  // 다른 창이 그사이 공개했으면 이전 초안의 내용부터 고르게 하고, 고른 뒤에 요청을 되살린다.
  // 고를 것이 없고 번호만 올랐으면 새 번호로 되살린다. 옛 번호로는 저장도 공개도 되지 않는다.
  async function reviveWith(who: Founder, ask: Asked, previous: Draft) {
    const turn = ++looking.current;
    setFinding("checking");
    const job = await builtOf(previous, who.siteId?.replace(/^founder-/, ""));
    if (turn !== looking.current) return;
    setFinding("");
    if (!job || !differs(previous, job)) {
      if (!job || job.revision === previous.revision) return revive(who, ask, previous);
      if (whose(previous, job) === "shipped") publication.shipped();
      const next: Draft = {
        ...previous,
        revision: job.revision,
        baseRelease: job.restoredBase ?? job.conflict?.releaseId,
      };
      keepDraft({ ...next, prompt: keptDraft()?.prompt ?? "" });
      return revive(who, ask, next);
    }
    heldAsk.current = ask;
    // 고르지 않고 첫 화면에서 같은 글을 보내도 같은 키로 간다.
    keepKey(who, ask);
    asked.current = ask.text;
    setId(previous.jobId);
    wait(true);
    setPhase("making");
  }
  // 고른 초안과 함께 미뤄 둔 요청을 되살린다.
  function reviveHeld(next: Draft) {
    const ask = heldAsk.current;
    heldAsk.current = undefined;
    if (!ask || !founder) return;
    // 답하는 동안에는 초안을 탭에 남기지 않는다. 지금 남겨야 새로고침할 때 또 고르지 않는다.
    keepDraft({ ...next, prompt: keptDraft()?.prompt ?? "" });
    sessionStorage.setItem(TAB.job, next.jobId);
    questions.close();
    revive(founder, ask, next);
  }
  // 보냈던 요청은 키와 처음 보낸 version만 이어 둔다. 스스로 다시 보내지 않는다.
  // 그대로 다시 보내면 같은 키와 본문으로 가서 작업이 하나다.
  function keepKey(who: Founder, { text, asked, key, version }: Asked) {
    if (!who.siteId || !key) return;
    const hash = hashOf(who.siteId.replace(/^founder-/, ""), text, !!asked);
    writes.current.set(hash, key);
    if (version !== undefined) versions.current.set(hash, version);
  }
  // 새로고침하거나 다시 로그인하기 전의 요청을 되살린다. previous는 그동안 보이던 이전 초안이다.
  function revive(who: Founder, ask: Asked, previous: Draft | null) {
    if (previous) setMade(previous);
    asked.current = ask.text;
    if (ask.asked) told.current = ask.text;
    setMessages([{ who: "me", text: ask.text }]);
    if (who.siteId && ask.list) {
      setDraft(ask.input || "");
      setPhase("asking");
      return questions.ask(ask.text, ask.list, ask);
    }
    keepKey(who, ask);
    // 물을 것을 다시 찾으면 하루 횟수를 또 쓴다. 멈춘 것처럼 요청을 입력창에 돌려놓는다.
    failed(ask.text, MAKE_STOPPED);
    // 이전 초안이 없으면 다시 보낼 때까지 남겨, 또 새로고침해도 돌려놓는다.
    if (!previous) {
      keepAsk(ask);
      setHomeText(ask.text);
    }
  }
  const retry = () => (founder ? find(founder, true) : verify());
  // 다른 탭이 저장한 초안을 불러온다. 되돌리기 기록은 이 초안에서 다시 시작한다.
  function openSaved(d: SavedDraft, baseRelease = d.baseRelease) {
    const next = { ...draftOf(d), baseRelease };
    setMade(next);
    // 답하는 동안에는 초안을 탭에 남기지 않는다. 지금 남겨야 새로고침한 뒤 옛 초안이 새 번호로 덮어쓰지 않는다.
    keepDraft({ ...next, prompt: keptDraft()?.prompt ?? "" });
    sessionStorage.setItem(TAB.job, d.jobId);
    setForm(undefined);
    setId(d.jobId);
    editing.reset();
    say("");
  }
  // 서버에서 로그아웃이 끝난 뒤에만 화면을 비우고 첫 화면(메인 홈)으로 보낸다. 실패하면 로그인 상태를 유지한다.
  function signOut() {
    return logout().then(() => {
      looking.current++;
      forget();
      location.hash = "";
      onSignedOut();
    });
  }
  // 로그인이 풀렸으면 화면을 비우고 로그인 화면으로 보낸다. 탭에 남은 초안은 다시 로그인하면 이어 쓴다.
  function expire() {
    looking.current++;
    onSignedOut();
  }
  // 결과를 더 기다리지 않는다.
  function settle() {
    wait(false);
    setSignal("");
  }
  // 만들기를 마친 초안을 화면에 연다.
  // shown은 다른 창에서 공개해 둘 중 하나를 고를 때 보여준 내용이다.
  function land(next: Draft, job: Built, shown?: Draft[]) {
    setMade(next);
    setForm(undefined);
    saving.sync(next, shown);
    // 실패하면 이전 초안이 남으므로 다 만든 뒤에 표시한다.
    publication.readFresh();
    editing.reset();
    setPhase("done");
    setMessages(finish);
    add({ ...ready, reason: job.reason, notes: job.notes });
    questions.open(job.questions);
    reviveHeld(next);
  }
  // 다른 창에서 이미 공개한 페이지라 어느 쪽을 골라도 새로 만든 페이지가 아니다.
  function pick(next: Draft, job: Built) {
    sessionStorage.removeItem(TAB.fix);
    const shown = choice && [choice.mine, choice.job];
    choose(undefined);
    publication.shipped();
    land(next, job, shown);
  }
  // 같은 작업의 새 revision과 다른 작업의 새 공개본을 모두 확인한다.
  async function canChoose(draft: Draft) {
    const job = await builtOf(draft);
    return !!job && differs(draft, job);
  }
  // 초안을 만든 작업의 지금 상태. 확인하지 못하면 undefined다.
  async function builtOf(draft: Draft, at = site): Promise<Built | undefined> {
    const job = await poll(at, draft.jobId).catch(() => undefined);
    return job && { ...job, spec: job.spec ?? draft.spec };
  }
  function differs(draft: Draft, job: Built) {
    if (job.restoredBase && job.restoredBase !== draft.baseRelease) return true;
    if (job.conflict && job.conflict.releaseId !== draft.baseRelease) return true;
    return whose(draft, job) === "ask";
  }
  // 새로고침하면 지금 초안을 직접 고친 내용까지 다시 연다. AI가 고치거나 되돌리면 작업이 바뀐다.
  useEffect(() => {
    if (!made || (phase !== "done" && phase !== "failed")) return;
    let prompt = asked.current;
    if (phase === "failed") {
      // 새로 만들지 못했으면 남아 있는 것은 이전 초안이다.
      prompt = keptDraft()?.prompt ?? "";
      publication.keepFresh();
    }
    keepDraft({ ...made, prompt });
    sessionStorage.setItem(TAB.job, made.jobId);
    sessionStorage.setItem(TAB.prompt, prompt);
    // 초안이 열려 있고 묻거나 만드는 중이 아니면 되살릴 요청은 없다.
    // 남겨 두면 다음 새로고침에서 옛 요청이 그 뒤에 고친 것보다 먼저 되살아난다.
    // 떠나면서 끊긴 요청만 한 번 남긴다.
    if (phase === "failed" && leaving.current) leaving.current = false;
    else sessionStorage.removeItem(TAB.ask);
  }, [made, phase]);
  // 답하는 중에 새로고침해도 이어 가도록 요청과 질문, 지금까지의 답을 남긴다.
  useEffect(() => {
    const now = questions.state;
    if (phase !== "asking" || !now?.before) return;
    keepAsk({
      text: now.before.first,
      list: now.list,
      at: now.at,
      answers: now.answers,
      input: draft,
    });
  }, [phase, questions.state, draft]);
  useEffect(() => {
    if (!id || !waiting || lost) return;
    // 사용자가 다시 시도한 첫 확인은 실패하면 기다리지 않고 바로 알린다.
    const manual = signal === "checking";
    let stopped = false,
      timer: ReturnType<typeof setTimeout>,
      // 확인에 실패하기 시작한 시각. 성공하면 비운다.
      since: number | undefined = manual ? -Infinity : undefined;
    async function refresh() {
      const now = Date.now();
      try {
        const j = await poll(site, id);
        if (stopped) return;
        since = undefined;
        setSignal("");
        if (j.status === "succeeded" && j.spec) {
          const job = { ...j, spec: j.spec },
            next = { spec: j.spec, jobId: id, revision: j.revision };
          const kept = keptDraft();
          if (j.restoredBase && kept?.baseRelease !== j.restoredBase) {
            const spec = kept?.jobId === id ? kept.spec : job.spec;
            wait(false);
            return choose({
              mine: { ...next, spec, baseRelease: j.restoredBase },
              mineJob: job,
              job,
            });
          }
          if (phase === "fixing" && fix) {
            wait(false);
            return fixed(fix, next, j.reason, j.form);
          }
          // 이 탭에서 직접 고친 내용이 있으면 이어 쓴다.
          const from = whose(kept, job);
          if (!kept || from === "server") {
            wait(false);
            return land(next, job);
          }
          const mine: Draft = { ...next, spec: kept.spec };
          if (j.restoredBase) mine.baseRelease = j.restoredBase;
          if (j.conflict) {
            mine.baseRelease = j.conflict.releaseId;
            if (kept.baseRelease !== j.conflict.releaseId) {
              const live = await poll(site, j.conflict.jobId).catch(() => undefined);
              if (stopped) return;
              wait(false);
              if (!live?.spec || live.conflict) {
                say("공개본이 바뀌었어요. 새로고침해 주세요.");
                return land({ ...mine, baseRelease: undefined }, job);
              }
              return choose({ mine, mineJob: job, job: { ...live, spec: live.spec } });
            }
          }
          wait(false);
          if (from === "ask") return choose({ mine, mineJob: job, job });
          if (from === "shipped") publication.shipped();
          land(mine, job);
        } else if (j.status === "failed") giveUp(j.errorCode);
        else timer = setTimeout(refresh, 500);
      } catch (e) {
        if (stopped) return;
        const status = statusOf(e);
        // 로그인이 풀렸으면 로그인 화면으로, 볼 수 없는 작업이면 실패로 끝낸다.
        if (status === 401) {
          expire();
        } else if (status && status < 500) giveUp(status);
        else {
          // 연결이 끊겼거나 서버가 잠깐 답하지 못한 것은 생성 실패가 아니다. 작업을 남기고 다시 확인한다.
          since ??= now;
          if (Date.now() - since >= GIVE_UP_MS) setSignal("lost");
          else timer = setTimeout(refresh, RETRY_MS);
        }
      }
    }
    function giveUp(why: string | number = "") {
      settle();
      if (phase === "fixing" && fix) return unfixed(fix, FIX_REASONS[why]);
      sessionStorage.removeItem(TAB.job);
      // 다시 열려던 초안이 서버에 없으면 이어 쓸 수 없다.
      if (keptDraft()?.jobId === id) sessionStorage.removeItem(TAB.draft);
      failed(asked.current, MAKE_REASONS[why], askedFiles.current);
    }
    // 바로 실패해도 다시 확인한 것이 보이도록 잠깐 둔다.
    if (manual) timer = setTimeout(refresh, 600);
    else refresh();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [id, waiting, site, lost]);
  // 모의 화면에서만 단계를 시간에 맞춰 넘긴다. 실제 API에는 아직 단계 정보가 없어 첫 단계에 머문다.
  useEffect(() => {
    if (!offline || !waiting || phase !== "making") return;
    const timer = setInterval(
      () => setStep((now) => Math.min(now + 1, STEPS.length - 1)),
      450,
    );
    return () => clearInterval(timer);
  }, [id, waiting, phase]);
  function uploadReason(e: unknown) {
    if (
      e instanceof Error &&
      (e.message.startsWith("첨부 파일은 ") || e.message.startsWith("첨부 파일이 "))
    )
      return e.message;
    const code = statusOf(e);
    if (code === 413)
      return "첨부 파일이 너무 커요(이미지는 5MB, 글 파일은 100KB 이하). 크기를 줄인 뒤 다시 보내 주세요.";
    if (code === 415)
      return "지원하지 않는 파일 형식이에요(JPG·PNG·WebP 이미지 또는 UTF-8 글 파일). 다른 파일로 다시 보내 주세요.";
    if (code === 422)
      return "빈 파일은 보낼 수 없어요. 내용을 확인한 뒤 다시 보내 주세요.";
    if (code === 410)
      return "첨부 파일 보관 기간이 지났어요. 파일을 다시 첨부해서 보내 주세요.";
    if (code === 429)
      return "지금 업로드 요청이 많아요. 잠시 후 다시 보내 주세요.";
    return "첨부 파일을 올리지 못했어요. 잠시 후 다시 보내 주세요.";
  }
  async function uploadAttachments(targetSite: string, files: File[]) {
    if (!files.length) return [];
    if (files.length > MAX_UPLOAD_FILES)
      throw Error(
        `첨부 파일은 한 번에 ${MAX_UPLOAD_FILES}개까지 보낼 수 있어요. 파일 수를 줄여서 다시 보내 주세요.`,
      );
    for (const file of files) {
      const limit = /\.(jpe?g|png|webp)$/i.test(file.name) ? 5_000_000 : 100_000;
      if (file.size > limit)
        throw Error(
          "첨부 파일이 너무 커요(이미지는 5MB, 글 파일은 100KB 이하). 크기를 줄인 뒤 다시 보내 주세요.",
        );
    }
    const ids: string[] = [];
    for (const file of files) {
      const cacheKey = attachmentKey.current(targetSite, file);
      const cached = uploadedFiles.current.get(cacheKey);
      if (cached) {
        ids.push(cached);
        continue;
      }
      let key = uploadKeys.current.get(cacheKey);
      if (!key) {
        key = crypto.randomUUID();
        uploadKeys.current.set(cacheKey, key);
      }
      try {
        const saved = await uploadFile(targetSite, file, key);
        uploadKeys.current.delete(cacheKey);
        uploadedFiles.current.set(cacheKey, saved.fileId);
        ids.push(saved.fileId);
      } catch (e) {
        const status = statusOf(e);
        if (status === 410) {
          // 이전 업로드가 만료돼 410이 오면 새 키로 한 번 자동 재업로드한다.
          const freshKey = crypto.randomUUID();
          uploadKeys.current.set(cacheKey, freshKey);
          const saved = await uploadFile(targetSite, file, freshKey);
          uploadKeys.current.delete(cacheKey);
          uploadedFiles.current.set(cacheKey, saved.fileId);
          ids.push(saved.fileId);
          continue;
        }
        if (status && status < 500) uploadKeys.current.delete(cacheKey);
        throw e;
      }
    }
    return ids;
  }
  function dropUploadedCache(targetSite: string, files?: File[]) {
    for (const file of files ?? []) {
      uploadedFiles.current.delete(
        attachmentKey.current(targetSite, file),
      );
    }
  }
  async function generate(text: string, fresh = false, files: File[] = []) {
    if (finding) return;
    if (fresh) setMessages([]);
    let target = site;
    const turn = ++run.current;
    // 만들던 중에 새로 시작하면 이전 작업은 쓰지 않는다.
    if (waiting) cancel(site, id);
    // 보내기 전에 멈출 때 이전 요청의 키를 버리지 않게 한다.
    sending.current = "";
    leaving.current = false;
    heldAsk.current = undefined;
    setHomeText("");
    asked.current = text;
    askedFiles.current = files;
    setRestoredFiles({ seq: 0, files: [] });
    sessionStorage.removeItem(TAB.fix);
    // 고르지 않고 첫 화면에서 새로 만들면 실패했을 때 이 창의 초안이 남게 한다.
    if (choice) {
      choose(undefined);
      publication.shipped();
      // 고른 것은 아니므로 다른 창의 공개본을 확인했다는 표시는 뺀다.
      const previous = { ...choice.mine, baseRelease: undefined };
      generationBase.current = {
        site: target, draft: previous, shown: [choice.mine, choice.job], localVersion: saving.currentVersion(),
      };
      setMade(previous);
    }
    // 답하는 동안 이전 초안의 자동 저장이 충돌해 generationBase가 비워져도 보낼 때의 값으로 만든다.
    makingBase.current = generationBase.current;
    lock(true);
    settle();
    say("");
    setView((now) => (now === "check" || now === "done" ? "a" : now));
    setPage(0);
    editing.clear();
    questions.close();
    setStep(0);
    let fileIds: string[] = [];
    // 이미 업로드한 fileId가 모두 캐시에 있으면 같은 본문 해시로 재시도 매칭을 유지한다.
    const cachedIds =
      target && files.length
        ? files.map((f) =>
            uploadedFiles.current.get(
              attachmentKey.current(target, f),
            ),
          )
        : [];
    if (cachedIds.length === files.length && cachedIds.every(Boolean)) {
      fileIds = cachedIds as string[];
    }
    // 접수됐는지 모르는 같은 요청이 남아 있으면 다시 묻지 않고 그때 본문 그대로 보낸다.
    const unsure =
      !files.length || fileIds.length === files.length
        ? [true, false].find((asked) =>
            writes.current.has(hashOf(target, text, asked, fileIds)),
          )
        : undefined;
    if (
      unsure !== undefined ||
      (phase === "failed" && told.current && text.includes(told.current))
    ) {
      const answered = unsure ?? true;
      add(...opening(text));
      // 재시도 업로드 중에도 멈추기 버튼을 쓸 수 있게 바로 making으로 전환한다.
      setPhase("making");
      if (files.length) {
        keepAsk({ text, asked: answered });
        try {
          if (!target) {
            const who = await openSite();
            if (turn !== run.current) return;
            sign(who);
            target = who.siteId?.replace(/^founder-/, "") || "";
          }
          fileIds = await uploadAttachments(target, files);
          if (turn !== run.current) return;
        } catch (e) {
          const left = await cutOff(e);
          if (turn !== run.current) return;
          lock(false);
          if (statusOf(e) === 401) return expire();
          return failed(text, uploadReason(e), files, left);
        }
      }
      return build(target, text, answered, files, fileIds);
    }
    setPhase("reading");
    keepAsk({ text });
    add({ who: "me", text });
    if (!target) {
      // 처음 만드는 계정이면 초안을 담을 비공개 작업공간부터 연다. 공개 사이트는 첫 공개 때 생긴다.
      try {
        const who = await openSite();
        if (turn !== run.current) return;
        sign(who);
        target = who.siteId?.replace(/^founder-/, "") || "";
      } catch (e) {
        const status = statusOf(e);
        const left = await cutOff(e);
        if (turn !== run.current) return;
        if (status === 401) return expire();
        lock(false);
        return failed(text, status === 403 ? NO_SITE : undefined, files, left);
      }
    }
    if (files.length) {
      try {
        fileIds = await uploadAttachments(target, files);
        if (turn !== run.current) return;
      } catch (e) {
        const left = await cutOff(e);
        if (turn !== run.current) return;
        lock(false);
        if (statusOf(e) === 401) return expire();
        return failed(text, uploadReason(e), files, left);
      }
    }
    // 첨부 파일이 있으면 사전 질문(파일 내용을 보지 못함)을 건너뛰고 바로 생성으로 넘겨
    // 첨부 내용을 읽은 모델이 필요할 때만 생성 후 질문을 하도록 한다.
    let left = false;
    const found = fileIds.length
      ? undefined
      : await askFirst(target, text).catch(async (e) => {
          left = await cutOff(e);
          return undefined;
        });
    if (turn !== run.current) return;
    if (left) {
      // 떠나는 화면이 만들기를 스스로 보내지 않게 한다.
      lock(false);
      return failed(text, MAKE_STOPPED, files, true);
    }
    if (found?.errorCode) {
      lock(false);
      return failed(text, MAKE_REASONS[found.errorCode], files);
    }
    if (found?.questions.length) {
      setPhase("asking");
      lock(false);
      return questions.ask(text, found.questions);
    }
    // 묻지 못했으면 표시하지 않는다. 그러면 지금처럼 만든 뒤에 묻는다.
    told.current = found ? text : "";
    add(...opening(""));
    return build(target, text, !!found, files, fileIds);
  }
  // 만들기를 접수한다.
  async function build(
    target: string,
    text: string,
    answered: boolean,
    files: File[] = [],
    fileIds: string[] = [],
  ) {
    const turn = run.current;
    lock(true);
    setPhase("making");
    const body = bodyOf(text, answered, fileIds);
    // 접수됐는지 모르는 채 끊긴 요청을 그대로 다시 보내면 같은 작업을 이어 받는다.
    const hash = hashOf(target, text, answered, fileIds);
    // 새로고침하면 첨부 파일은 남지 않아 본문이 달라진다. 첨부가 있던 요청의 키는 이어 쓰지 않는다.
    // 서버는 version까지 같은 본문이어야 같은 키를 받으므로 처음 보낸 version도 함께 남긴다.
    const keep = (key?: string, version?: number) =>
      keepAsk({ text, asked: answered, ...(!fileIds.length && { key, version }) });
    // 접수됐는지 모르는 요청은 보내기를 기다리는 중에 새로고침해도 같은 키를 남긴다.
    keep(writes.current.get(hash), versions.current.get(hash));
    let base = makingBase.current;
    // version 없이 남은 옛 키. 서버가 다른 창의 저장을 가리지 못하므로 먼저 저장해 확인한다.
    const unversioned = writes.current.has(hash) && !versions.current.has(hash);
    try {
      // 실패한 뒤 이 창에서 자동 저장한 경우에만 공개 선택 당시의 번호를 내려놓는다.
      // 접수 여부가 불확실한 요청은 requestAI에서 여전히 같은 키와 최초 버전으로 보낸다.
      if (base && await saving.savedHereSince(base.draft, base.localVersion)) {
        if (turn !== run.current) return;
        generationBase.current = base = undefined;
      }
      // 화면을 먼저 잠그고 남은 저장을 끝낸 뒤에 보낸다. 다른 탭이 먼저 저장했으면 보내지 않고 묻는다.
      const elsewhere = !versions.current.has(hash) && !base && (await saving.flush());
      // 저장은 실패를 안에서 처리해 끊겼는지 알 수 없다. 늘 거쳐 간다.
      await stillHere();
      if (turn !== run.current) return;
      if (elsewhere) return failed(text, SAVED_ELSEWHERE, files, leaving.current);
      // Starting from the unanswered publication choice must not flush the old draft.
      // Obtain a version only for the snapshot the user already saw. A later save
      // still makes the server's atomic version check fail.
      if (base && base.version === undefined && !versions.current.has(hash)) {
        const shownVersion = await saving.versionOfShown(target, base.shown);
        if (turn !== run.current) return;
        if (shownVersion === undefined) {
          await saving.changed(target);
          if (turn === run.current) failed(text, SAVED_ELSEWHERE, files, leaving.current);
          return;
        }
        base.version = shownVersion;
      }
      // 떠나려 한 뒤 저장되지 않았으면 저장도 끊긴 것으로 보고 만들기를 보내지 않는다.
      if ((leaving.current || (unversioned && !base)) && !saving.isSaved())
        return failed(text, MAKE_STOPPED, files, true);
      editing.reset();
      const j = await requestAI(
        hash,
        turn,
        target,
        (version, key) => {
          keep(key, version);
          return start(target, { ...body, version }, key);
        },
        base?.version,
      );
      if (!j) {
        // 떠나면서 충돌 확인이 끊겼을 수도 있다.
        await stillHere();
        if (turn === run.current) failed(text, SAVED_ELSEWHERE, files, leaving.current);
        return;
      }
      // 접수되기 전에 멈췄으면 작업 번호를 받은 지금 취소한다.
      if (turn !== run.current) {
        cancel(target, j.jobId);
        return;
      }
      setId(j.jobId);
      wait(true);
      sessionStorage.setItem(TAB.job, j.jobId);
      sessionStorage.setItem(TAB.prompt, text);
      sessionStorage.setItem(TAB.fresh, "1");
      sessionStorage.removeItem(TAB.ask);
    } catch (e) {
      const status = statusOf(e);
      if (status === 422 && detailOf(e) === "unknown file")
        dropUploadedCache(target, files);
      const left = await cutOff(e);
      if (turn !== run.current) return;
      const photo = stockPhotoIssue(e);
      if (status === 401) {
        // 거절된 요청의 키는 남기지 않는다. 요청 글은 다시 로그인하면 입력창에 돌려놓는다.
        keep();
        expire();
      } else if (detailOf(e)==="Trial credits exhausted") failed(text,"생성 체험 잔액을 모두 사용했어요. 계정에서 내역을 확인하세요.", files);
      else if (status === 409 && detailOf(e) === DRAFT_CHANGED) {
        await saving.changed(target);
        if (turn === run.current) failed(text, SAVED_ELSEWHERE, files, leaving.current);
      } else if (detailOf(e) === "INSUFFICIENT_CREDITS") {
        failed(text, "크레딧이 부족해요. 마켓에서 잔액을 확인해 주세요.", files);
      } else if (photo) failed(text, photo, files);
      else
        failed(
          text,
          status === 422 && detailOf(e) === "unknown file"
            ? "첨부 파일 보관 기간이 지났어요. 다시 보내면 새로 올려서 진행할게요."
            : status === 429
              ? detailOf(e) === "CANCELLED_JOBS_DRAINING"
                ? DRAINING
                : BUSY
              : MAKE_REASONS[status ?? ""],
          files,
          left,
        );
    } finally {
      if (turn === run.current) lock(false);
    }
  }
  // 지금 화면의 페이지를 채팅 요청대로 고친다. 결과가 올 때까지 편집과 공개를 잠근다.
  async function improve(from: Draft, next: Fix) {
    const turn = ++run.current;
    sending.current = "";
    setRestoredFiles({ seq: 0, files: [] });
    lock(true);
    setSignal("");
    go("a");
    setPage(0);
    setFix(next);
    setPhase("fixing");
    // 떠나려다 머문 뒤 남아 있던 만들기 요청이 새로고침할 때 이 수정보다 먼저 되살아나지 않게 한다.
    sessionStorage.removeItem(TAB.ask);
    editing.clear();
    add(...fixOpening(next));
    const { spec, jobId, revision } = from;
    const { files: attachedFiles, ...savedFix } = next;
    let fileIds: string[] = [];
    if (attachedFiles?.length) {
      try {
        fileIds = await uploadAttachments(site, attachedFiles);
        if (turn !== run.current) return;
      } catch (e) {
        if (turn !== run.current) return;
        lock(false);
        if (statusOf(e) === 401) return expire();
        return unfixed(next, uploadReason(e));
      }
    }
    const body = {
      revision,
      spec,
      baseRelease: from.baseRelease,
      request: next.text,
      selected: next.id,
      ...(fileIds.length ? { fileIds } : {}),
    };
    // 접수됐는지 모르는 채 끊긴 요청을 그대로 다시 보내면 같은 작업을 이어 받는다.
    const hash = JSON.stringify({ jobId, ...body });
    try {
      // 화면을 먼저 잠가야 저장을 기다리는 동안 고친 내용이 빠지거나 두 번 보내지지 않는다.
      const elsewhere = !versions.current.has(hash) && (await saving.flush());
      if (turn !== run.current) return;
      if (elsewhere) return unfixed(next, SAVED_ELSEWHERE);
      const j = await requestAI(hash, turn, site, (version, key) => edit(site, jobId, { ...body, version }, key));
      if (!j) {
        if (turn === run.current) unfixed(next, SAVED_ELSEWHERE);
        return;
      }
      if (turn !== run.current) {
        cancel(site, j.jobId);
        return;
      }
      setId(j.jobId);
      wait(true);
      sessionStorage.setItem(
        TAB.fix,
        JSON.stringify({ job: j.jobId, fix: savedFix, from }),
      );
    } catch (e) {
      const status = statusOf(e);
      if (status === 422 && detailOf(e) === "unknown file")
        dropUploadedCache(site, attachedFiles);
      if (turn !== run.current) return;
      if (status === 401) return expire();
      if (detailOf(e)==="Trial credits exhausted") return unfixed(next,"AI 수정 체험 잔액을 모두 사용했어요. 직접 편집은 계속할 수 있어요.");
      if (detailOf(e) === "INSUFFICIENT_CREDITS") {
        return unfixed(next, "크레딧이 부족해요. 마켓에서 잔액을 확인해 주세요.");
      }
      if (detailOf(e) === "PAGE_LINKS_NOT_ENABLED")
        return unfixed(next, PUBLISH_BLOCKS.PAGE_LINKS_NOT_ENABLED);
      if (status === 409 && detailOf(e) === DRAFT_CHANGED) {
        await saving.changed(site);
        if (turn === run.current) unfixed(next, SAVED_ELSEWHERE);
        return;
      }
      const issue = editIssue(e) ?? siteImageIssue(e);
      if (issue) return unfixed(next, issue);
      const other = status === 409 && (await canChoose(from));
      if (turn !== run.current) return;
      unfixed(
        next,
        other
          ? FIX_CHOICE
          : status === 422 && detailOf(e) === "unknown file"
            ? "첨부 파일 보관 기간이 지났어요. 다시 보내면 새로 올려서 진행할게요."
            : detailOf(e) === "CANCELLED_JOBS_DRAINING"
              ? DRAINING
              : FIX_REASONS[status ?? ""],
      );
    } finally {
      if (turn === run.current) lock(false);
    }
  }
  // 화면을 바로 멈추고 서버에도 취소를 요청한다. 접수 전이면 번호를 받은 뒤에 취소한다.
  function stop() {
    run.current++;
    leaving.current = false;
    // 아직 접수 응답을 기다리는 중이면 보내면서 잠근 것을 푼다.
    if (waiting) cancel(site, id);
    else {
      lock(false);
      // 멈춘 요청은 접수되는 대로 취소한다. 같은 문장을 다시 보내면 새 작업이 되도록 키를 버린다.
      writes.current.delete(sending.current);
      versions.current.delete(sending.current);
    }
    settle();
    if (phase === "asking") questions.close();
    if (phase === "fixing" && fix) unfixed(fix, "고치기를 멈췄어요.");
    else {
      // 접수 전이면 이 탭에 남은 작업은 이전 초안의 것이다.
      if (waiting) sessionStorage.removeItem(TAB.job);
      failed(asked.current, MAKE_STOPPED, askedFiles.current);
    }
    chat.current?.focus();
  }
  function ask(text: string, files: File[]) {
    if (restoring.current) return false;
    if (answering ? questions.over(text) : text.length > LIMIT) {
      setDraft(text);
      add({ who: "ai", text: TOO_LONG });
      return false;
    }
    if (files.length > MAX_UPLOAD_FILES) {
      setDraft(text);
      add({
        who: "ai",
        text: `첨부 파일은 한 번에 ${MAX_UPLOAD_FILES}개까지 보낼 수 있어요. 파일 수를 줄여서 다시 보내 주세요.`,
      });
      return false;
    }
    if (files.length && (answering || (analysis && !renews(text)))) {
      setDraft(text);
      add({
        who: "ai",
        text: "질문에 답하거나 분석 화면에서는 파일을 함께 보낼 수 없어요. 첨부를 빼고 보내거나 제작 화면에서 보내 주세요.",
      });
      return false;
    }
    // 이전 초안이 있으면 새로 만들기 전에 묻는다. 닫으면 쓴 글과 첨부가 그대로 남는다.
    if (!answering && made && renews(text)) {
      setDraft(text);
      pending.current = { text, files };
      renew.current?.showModal();
      return false;
    }
    submit(text, files);
    return true;
  }
  // 팝업에서 고른 대로 보낸다.
  function answerRenew(run: (text: string, files: File[]) => void) {
    const { text, files } = pending.current;
    renew.current?.close();
    setDraft("");
    clearFiles((now) => now + 1);
    run(text, files);
  }
  // 보내면 새로 만들게 되는 글인지
  function renews(text: string) {
    if (phase === "done" && made && !analysis && !picked) return !!newTopic(text);
    // 만들지 못해도 이전 초안은 남는다. 그 초안에서 고른 부분이 있으면 새로 만들지 않고 고친다.
    // 분석 화면에서 쓴 글은 질문이다. 만들지 못해 돌려놓은 요청을 다시 보낼 때만 새로 만든다.
    return (
      phase === "failed" &&
      !(made && picked) &&
      (!analysis || (!!asked.current && text.includes(asked.current)))
    );
  }
  // 남아 있는 초안을 채팅 요청대로 고친다.
  function revise(from: Draft, text: string, files: File[] = []) {
    // 만들지 못한 요청이 아니라 남아 있는 초안의 요청으로 되돌린다.
    if (phase === "failed") asked.current = keptDraft()?.prompt ?? "";
    return improve(from, {
      text,
      id: picked?.id,
      kind,
      about: picked && [kind, textOf(picked)].filter(Boolean).join(" · "),
      ...(files.length ? { files } : {}),
    });
  }
  function submit(text: string, files: File[] = []) {
    if (answering) return questions.answer(text);
    if (renews(text) || (view === "a" && !spec)) return generate(text, false, files);
    if (made && !analysis) return revise(made, text, files);
    // 분석에 대한 질문은 아직 받는 API가 없다.
    add(
      { who: "me", text, stage: "분석" },
      { who: "ai", text: "채팅으로 요청하는 기능은 준비하고 있어요." },
    );
  }
  async function resumeImprovement(site: string, offer: Proposal, url: string, requestId?: string) {
    const saved = await loadDraft(site).catch(() => null);
    const matches = saved && same(saved.spec, offer.candidate);
    publication.done(url, requestId, matches ? saved.spec : offer.candidate);
    if (matches && (!made || same(made.spec, offer.current))) {
      openSaved(saved);
      saving.sync(draftOf(saved));
    } else if (made) {
      // A separate draft is still open. Keep its version until the owner chooses.
      setId(made.jobId);
      wait(true);
    }
    report(site).then(stats).catch(() => say("게시했어요. 최신 기록은 대시보드를 다시 열어 확인해 주세요."));
  }
  async function send(site: string, body: object) {
    // 내 사이트 공개는 확인·완료 화면이, 개선 시안 적용은 비교 화면이 진행을 보여준다.
    if (waiting && "proposalId" in body) return;
    const own = "jobId" in body;
    lock(true);
    say("");
    // 공개를 내리기 전 같은 초안을 공개한 적이 있어도 새 승인에는 별도 접수 번호가 필요하다.
    const hash = JSON.stringify([site, body, own ? closed : undefined]);
    const key = keyFor(hash);
    try {
      // 남은 저장을 끝낸 뒤 지금처럼 초안을 직접 보낸다. 저장에 실패해도 공개한다.
      const improving = "proposalId" in body && String(body.proposalId).startsWith("reach-");
      if ((own || improving) && (await saving.flush() || choice || saving.conflict)) {
        say("다른 창에서 변경한 내용을 확인한 다음 공개해 주세요.");
        return;
      }
      if (own && made) keepSent(made);
      const result = await publish(site, body, key);
      if (result.status === "failed") {
        writes.current.delete(hash);
        if (result.errorCode === "DOMAIN_TAKEN") {
          sessionStorage.removeItem(TAB.sent);
          say("다른 사이트가 이 주소를 먼저 사용했어요. 새 주소를 선택해 다시 공개해 주세요.");
          return;
        }
        say(publishFailure(result, own));
        return;
      }
      if (result.status === "pending") {
        say(
          own
            ? PUBLISH_UNSURE + "\n접수 번호 " + result.requestId
            : "공개 확인 대기 중 · 다시 눌러 조회하세요 · " + result.requestId,
        );
        return;
      }
      if (own && result.status === "live") {
        sessionStorage.removeItem(TAB.sent);
        await extras.published();
        publication.done(localPages ? addressOf(site) : result.publicUrl, result.requestId);
        editing.published(made!.jobId);
        setView((now) => (now === "check" ? "done" : now));
        return;
      }
      if ("proposalId" in body && result.status === "live") {
        setApplied({ id: String(body.proposalId), url: result.publicUrl });
        if (improving && p) {
          await resumeImprovement(site, p, result.publicUrl, result.requestId);
        }
        return;
      }
      say("공개 요청 " + result.requestId + " · " + result.status);
    } catch (e) {
      const status = statusOf(e);
      const photo = stockPhotoIssue(e);
      if (photo) {
        if (own) sessionStorage.removeItem(TAB.sent);
        dropKey(hash, key);
        const page = own && heldPhotoPage(e);
        if (page && extras.pages.some((p) => p.path === page.path)) {
          const notice = "공개하지 못했어요. ‘더 고치기’를 누르면 해당 페이지로 돌아가요.\n" + photo;
          setPhotoPage({ path: page.path, notice, advice: photo });
          say(notice);
        } else say((own ? "공개하지 못했어요." : "개선 시안을 적용하지 못했어요.") + "\n" + photo);
        return;
      }
      // 다른 창에서 먼저 적용했으면 오류가 아니라 적용한 상태로 보여준다.
      if (
        "proposalId" in body &&
        status === 409 &&
        p &&
        (await isApplied(site, p.candidate))
      ) {
        setApplied({ id: p.proposalId, url: addressOf(site) });
        if (p.proposalId.startsWith("reach-")) {
          await resumeImprovement(site, p, addressOf(site));
        }
      } else if (own && detailOf(e) === "PAGES_CHANGED") {
        say("다른 창에서 페이지 목록을 변경했어요. 편집 내용을 보관하고 새로고침해 주세요.");
      } else if (own && detailOf(e) === "DOMAIN_TAKEN") {
        dropKey(hash,key);
        say("다른 사이트가 먼저 등록한 주소입니다. 새 주소를 입력해 주세요.");
      } else if (own && Object.hasOwn(PUBLISH_BLOCKS, detailOf(e))) {
        say(PUBLISH_BLOCKS[detailOf(e)]);
      } else if (own && status !== 401)
        say(
          status === 409 && made && (await canChoose(made))
            ? PUBLISH_CHOICE
            : (PUBLISH_REASONS[status ?? ""] ?? PUBLISH_UNSURE),
        );
      else
        error(
          e,
          status === 409
            ? "이미 적용됐거나 기준 버전이 달라졌습니다."
            : "개선 시안을 적용하지 못했어요.\n잠시 후 다시 눌러 주세요.",
        );
    } finally {
      lock(false);
    }
  }
  // 다시 열면 마지막으로 공개한 내용이 보인다. 고친 내용이 있으면 다시 공개할 수 있게 남는다.
  async function reopenSite(slug?: string) {
    lock(true);
    say("");
    const token = JSON.stringify(["reopen",site,closed,slug]);
    try {
      const until = await reopen(site, slug, keyFor(token));
      writes.current.delete(token);
      if (until) {
        publication.takeDown(until);
        if (!reopenExpired(until))
          say("게시가 진행 중이에요. 게시가 끝날 때까지 기다려 주세요.");
      } else {
        if (slug && (await domains(site)).primary !== slug) throw new PublicationUnknown();
        publication.reopen(slug ? namedAddress(slug) : undefined);
        if (slug) go("done");
      }
    } catch (e) {
      if (statusOf(e) === 401) return expire();
      const photo = stockPhotoIssue(e);
      if (statusOf(e) === 409 && /^STOCK_PHOTO_UNAVAILABLE(?::|$)/.test(detailOf(e))) {
        writes.current.delete(token);
        const target = heldPhotoPage(e);
        const where = target ? "/" + target.path + " 페이지 " + target.sections + "번째 섹션" :
          detailOf(e) === "STOCK_PHOTO_UNAVAILABLE" ? "메인 페이지" : "페이지";
        setHeldRelease({ site, until: closed, where });
        const index = target ? extras.pages.findIndex((p) => p.path === target.path) + 1 : 0;
        if (index !== page) {
          extras.editor.reset();
          editing.clear();
          setPage(index);
        }
        go("a");
        openView();
        return;
      }
      if (photo) return say("사이트를 다시 열지 못했어요.\n" + photo);
      const reason = detailOf(e);
      if (Object.hasOwn(PUBLISH_BLOCKS, reason)) say(PUBLISH_BLOCKS[reason]);
      else if (reason === "DOMAIN_TAKEN") say("이미 사용 중인 주소입니다. 다른 주소를 입력해 주세요.");
      else say(e instanceof PublicationUnknown ? e.message : "사이트를 다시 열지 못했어요. 잠시 후 다시 눌러주세요.");
    } finally {
      lock(false);
    }
  }
  if (screen === "#login")
    return (
      <Login
        failed={loginFailed}
        onLogin={(provider) => {
          setLoginFailed(false);
          login(provider);
          // FE 모의 실행은 페이지를 떠나지 않으니 여기서 상태를 다시 읽는다.
          if (offline) me().then(sign);
        }}
      />
    );
  if (!making)
    return (
      <Home
        busy={busy}
        founder={founder}
        session={session}
        finding={finding}
        restored={homeText}
        onRetry={retry}
        onLogin={() => {
          location.hash = "login";
        }}
        onLogout={signOut}
        hasDraft={!!spec || locked}
        onMySite={() => {
          go("a");
          location.hash = "make";
        }}
        onAccount={() => {
          go("me");
          // 좁은 화면에서는 계정 페이지가 화면 쪽에 열린다.
          location.hash = "view";
        }}
        onStart={(text, files) => {
          setView("a");
          setDraft("");
          location.hash = "make";
          generate(text, true, files);
        }}
      />
    );
  // 로그인한 계정과 만들던 초안이 있는지를 알기 전에는 제작 화면을 보여주지 않는다.
  if (!founder || finding)
    return (
      <SessionCheck
        draft={!!founder}
        failed={(founder ? finding : session) === "failed"}
        onRetry={retry}
      />
    );
  const tab = shipping
    ? undefined
    : view === "a" || view === "form" || view === "booking"
      ? "site"
      : view === "me"
        ? "me"
        : "data";
  function onTab(next: Tab) {
    openView();
    if (next === "site") return go("a");
    if (next === "me") return go("me");
    go("b");
    // 아직 만든 적이 없는 계정은 분석도 없다. 공개 전으로 보여준다.
    if (!site) return stats(null);
    const at = visit.current;
    report(site)
      .then(stats)
      .catch((e) =>
        statusOf(e) === 404
          ? stats(null)
          : error(
              e,
              "분석을 불러오지 못했어요.\n잠시 후 ‘대시보드’를 다시 눌러 주세요.",
              at,
            ),
      );
  }
  function openProposal() {
    if (!r || busy || waiting || !canAdvise(r)) return;
    const at = visit.current;
    lock(true);
    say("");
    proposal(site, r.reportId, r.journey?.move ? r.baseRelease : undefined)
      .then(async (value) => {
        // 새로고침하면 적용한 기록이 사라지므로 공개 이력에서 되살린다.
        if (await isApplied(site, value.candidate))
          setApplied({ id: value.proposalId, url: addressOf(site) });
        else if (p?.baseRelease !== value.baseRelease)
          setApplied(undefined);
        compare(value);
        openView();
        go("review");
        // 채팅에는 시안이 바뀔 때만 남긴다.
        if (proposed.current === value.proposalId) return;
        proposed.current = value.proposalId;
        add(
          { who: "me", text: "개선 시안 보기", stage: "분석" },
          {
            who: "ai",
            text: pitchOf(value, r).said + " 지금 화면과 번갈아 보면서 비교해 보세요.",
          },
        );
      })
      .catch((e) =>
        error(
          e,
          "개선 시안을 불러오지 못했어요.\n잠시 후 다시 눌러 주세요.",
          at,
        ),
      )
      .finally(() => lock(false));
  }
  function showView() {
    if (view === "me") go("a");
    openView();
  }
  return (
    <StudioPhotos site={site}>
      <StudioNav
        pane={pane}
        onView={showView}
        onChat={openChat}
        ready={!!spec}
        founder={founder}
        tab={tab}
        onTab={onTab}
        locked={busy}
        release={release}
        siteUrl={!shipping && open ? published?.url : undefined}
        checking={view === "check"}
        canPublish={!!spec && !busy && !locked && extras.ready && !choice && !saving.conflict}
        // 바로 공개하지 않고 공개할 화면을 먼저 보여준다.
        onPublish={() => {
          const warning = extras.enabled && spec && linkWarning(spec, extras.pages);
          if (warning) return say(warning);
          go("check");
        }}
        onTakeDown={askTakeDown}
        onReopen={() => domainPublishing ? go("check") : reopenSite()}
      />
      <div className="g-studio" data-pane={pane}>
        <Chat
          messages={messages}
          step={
            signal || !working || phase === "reading"
              ? -1
              : phase === "making"
                ? step
                : 0
          }
          suggest={phase === "done" && !analysis && !asking}
          busy={busy || working || waiting || !!extras.active}
          onStop={working ? stop : undefined}
          stopLabel={phase === "fixing" ? "고치기 멈추기" : "만들기 멈추기"}
          signal={signal}
          onRetry={() => setSignal("checking")}
          label={answering ? answering.label + " 답" : "바꾸고 싶은 점"}
          placeholder={
            extras.active ? "채팅 수정은 메인 페이지에서 할 수 있어요." : answering
              ? "여기에 답을 써주세요"
              : analysis
                ? "궁금한 점이나 적용할 방법을 말해보세요"
                : "바꾸고 싶은 점을 말해보세요"
          }
          value={draft}
          onChange={setDraft}
          onSend={ask}
          sent={sent}
          restored={restoredFiles}
          onRestored={() => setRestoredFiles({ seq: 0, files: [] })}
          input={chat}
          about={answering ? answering.label + " 답하기" : kind}
          // 만들기 전의 질문을 지우면 만들기를 멈추고 처음 요청을 돌려놓는다.
          onAboutClear={
            !answering
              ? editing.clear
              : phase === "asking"
                ? stop
                : questions.later
          }
          reading={phase === "reading"}
          questions={asking ? questions : undefined}
          onAnswers={() => {
            if (made)
              improve(made, {
                text: questions.request,
                answers: questions.count,
              });
          }}
          onAskReviews={() => {
            // 고른 요소가 있으면 입력창이 그 요소를 고치는 데 쓰여 후기가 수정 요청으로 간다. 먼저 푼다.
            editing.clear();
            questions.open([REVIEWS]);
          }}
          shown={pane === "chat"}
          preview={
            narrow && spec ? (
              <Landing spec={spec} label="미리보기" />
            ) : undefined
          }
          onView={() => {
            go("a");
            setPage(0);
            openView();
          }}
          onProposal={openProposal}
          onForm={() => openForm()}
          onBooking={openBooking}
        />
        <section ref={viewBox} className="g-view" aria-label="미리보기">
          {!shipping && (
            <ViewBar
              tab={tab}
              onTab={onTab}
              locked={busy}
              siteName={spec ? nameOfSite(spec) : "내 사이트"}
              renameLocked={busy || locked || !extras.ready || (extras.enabled && extras.readOnly)}
              onRename={(siteName) => {
                if (!made || locked || busy || !site) return;
                const next = { ...made, spec: renameSite(made.spec, siteName) };
                // 직접 고친 것이라 다른 편집처럼 자동 저장한다.
                editing.replace(next);
                if (extras.pages.length) {
                  extras.save(extras.pages.map((item) => ({
                    ...item, spec: renameSite(item.spec, siteName),
                  })));
                }
              }}
              pages={view === "a" && !!spec}
              page={page}
              formLocked={busy || locked}
              onForm={() => openForm()}
              onBooking={openBooking}
              pageNames={[...PAGES, ...extras.pages.map((item) => item.title)]}
              addPage={extras.enabled && spec && <>
                {extras.linksEnabled ? <PageSettings key={page} home={spec} pages={extras.pages} index={page - 1}
                  disabled={busy || locked || !extras.ready || extras.readOnly}
                  save={(next, home) => {
                    if (next.some((item, index) => item !== extras.pages[index])) extras.save(next);
                    if (home) editing.editor.change(home);
                    // 예전 편집 기록에 있던 링크가 새 설정을 덮어쓰지 않게 한다.
                    if (extras.active && (!extras.active.pageId ||
                        extras.active.spec.links !== next[page - 1].spec.links)) extras.editor.reset();
                  }}
                  remove={removePage}
                /> : extras.active && !extras.readOnly && (
                  <button type="button" disabled={busy || locked || !extras.ready}
                    onClick={() => {
                      if (window.confirm("선택한 페이지를 삭제할까요? 다음 공개부터 주소에서 제외됩니다.")) removePage();
                    }}>
                    현재 페이지 삭제
                  </button>
                )}
                {(!extras.readOnly || extras.writing) && <AddPage spec={spec} pages={extras.pages} linksEnabled={extras.linksEnabled}
                disabled={!extras.ready || busy || locked}
                onAdd={(next) => {
                  extras.editor.reset();
                  extras.save([...extras.pages,next]);
                  setPage(extras.pages.length + 1);
                }}/>}</>}
              onPage={(next) => {extras.editor.reset(); editing.clear(); setPage(next);}}
            />
          )}
          <main>
            {view === "b" && site && !offline && (
              <div className="g-history-link">
                <button className="g-btn" disabled={busy || locked} onClick={() => go("history")}>
                  공개 이력 보기
                </button>
              </div>
            )}
            {view === "a" && release === "closed" && (
              <ClosedNotice until={closed} />
            )}
            {view === "a" && closed && release === "draft" && (
              <div className="g-closed" role="status">
                {blockedAt ? <>
                  <b>이전 공개본의 {blockedAt}에 사용할 수 없는 공용 사진이 있어 다시 열지 못했어요.</b>
                  초안을 바꿔도 이전 공개본은 그대로예요. {spec
                    ? "초안에도 같은 사진이 있다면 ‘색과 사진 바꾸기’에서 승인된 사진으로 바꿔 주세요."
                    : "승인된 사진으로 새 초안을 만들어 주세요."}
                  {" "}‘공개하기’에서 현재 초안을 확인하고 새로 공개해 주세요.
                </> : "다시 열기 기한이 지났어요. ‘공개하기’로 현재 초안을 공개해 주세요."}
              </div>
            )}
            {view === "a" && shared && (
              <div className="g-closed" role="status">
                상단 메뉴와 하단 정보는 모든 페이지가 함께 써요. 메인 페이지에서 수정해 주세요.
              </div>
            )}
            {/* 오른쪽 내용은 AI 생성 화면이 정해질 때까지 기존 것을 그대로 쓴다. */}
            {view === "a" ? (
              <div
                className={
                  "g-sheet" +
                  (device === "phone" ? " g-sheet--phone" : "") +
                  (phase === "fixing" ? " g-sheet--fixing" : "")
                }
                data-tool={extras.active ? extras.editor.tool : editing.tool}
                onClick={(e) => {
                  if (!(e.target as HTMLElement).closest("[data-block]"))
                    (extras.active ? extras.editor : editing).clear();
                }}
              >
                {extras.active && visibleExtra ? (
                  <Landing key={extras.active.pageId ?? extras.active.path} spec={visibleExtra}
                    editor={locked || busy || extras.readOnly ? undefined :
                      { ...extras.editor.editor, sharedFrame: shared }}
                    label={extras.active.title}/>
                ) : spec ? (
                  <Landing
                    spec={spec}
                    editor={locked ? undefined : editing.editor}
                    fixing={phase === "fixing" ? { id: fix?.id } : undefined}
                    label="편집 중"
                  />
                ) : (
                  <div className="hero">
                    <small>PREVIEW</small>
                    <h2>
                      {phase === "making" ? "초안을 만들고 있어요" : "미리보기"}
                    </h2>
                    <p>생성이 끝나면 이곳에서 바로 수정할 수 있어요.</p>
                  </div>
                )}
              </div>
            ) : view === "form" ? (
              spec && (
                <FormSetup
                  site={site}
                  spec={spec}
                  form={form}
                  onForm={setForm}
                  request={formAsk}
                  onAsked={() => setFormAsk("")}
                  locked={busy || locked}
                  onSave={editing.editor.change}
                  onBack={() => go("a")}
                  onExpired={expire}
                />
              )
            ) : view === "booking" ? (
              <BookingSetup site={site} onBack={() => go("a")} onExpired={expire} />
            ) : view === "history" ? (
              <ReleaseHistory
                key={site}
                site={site}
                onBack={() => onTab("data")}
                onExpired={expire}
                onBusy={(active) => {
                  restoring.current = active;
                  lock(active);
                }}
                locked={locked || waiting}
                prepareDraft={async () => {
                  if (locked || waiting) return false;
                  if (!made) {
                    if (site === "b") return;
                    try {
                      const { jobId, revision, version } = await loadDraft(site);
                      return { jobId, revision, version };
                    } catch (e) {
                      if (statusOf(e) === 404) return;
                      throw e;
                    }
                  }
                  if (choice || await saving.flush() || !saving.isSaved() || !(await extras.saved()))
                    return false;
                  return { jobId: made.jobId, revision: made.revision, version: saving.version };
                }}
                onRestored={(url, hash, requestId) => {
                  if (made) editing.published(made.jobId);
                  void extras.published();
                  publication.restored(url, hash, requestId);
                  setApplied(undefined);
                  compare(undefined);
                }}
              />
            ) : view === "me" ? (
              <Account
                key={JSON.stringify([founder.userId, founder.siteId])}
                founder={founder}
                onLogout={signOut}
                open={open}
                siteName={spec ? nameOfSite(spec) : "내 사이트"}
                onTab={(next) => {
                  if (next === "site" && !founder.siteId) {
                    go("a");
                    openChat();
                    return;
                  }
                  onTab(next);
                }}
              >
                {(domainPublishing || !!sessionStorage.getItem("grigo-market-site")) && <SitePicker founder={founder}
                  flush={async () => !locked && !busy && !choice && await saving.canLeave() && await extras.saved()}/>}
              </Account>
            ) : view === "check" ? (
              (spec || release === "closed") && (
                <PublishCheck
                  site={site}
                  localPages={localPages}
                  pages={extras.pages}
                  spec={spec}
                  address={addressOf(site, published?.url)}
                  release={release}
                  busy={busy || waiting}
                  notice={notice}
                  collect={collect}
                  onCollect={record}
                  saving={!!storing}
                  onPublish={(slug) => {
                    if (release === "closed") return reopenSite(slug);
                    if (!made || !extras.ready || busy) return;
                    return send(site, { ...made, ...extras.fieldsForPublish(slug, !!made.spec.links?.length) });
                  }}
                  onForm={() => openForm()}
                  onBooking={openBooking}
                  onBack={() => {
                    go("a");
                    if (!photoPage || photoPage.notice !== notice) return;
                    const index = extras.pages.findIndex((p) => p.path === photoPage.path);
                    if (index < 0) return;
                    if (page !== index + 1) {
                      extras.editor.reset();
                      editing.clear();
                      setPage(index + 1);
                    }
                    say(photoPage.advice);
                  }}
                  onTakeDown={askTakeDown}
                />
              )
            ) : view === "done" ? (
              published && (
                <PublishDone
                  localPages={localPages}
                  address={addressOf(site, published.url)}
                  url={published.url}
                  collect={collect}
                  requestId={published.requestId}
                  onBack={() => go("a")}
                />
              )
            ) : view === "b" ? (
              <>
              {site && <SiteCard key={JSON.stringify([founder.userId, site, open])} founder={founder}
                name={spec ? nameOfSite(spec) : "내 사이트"} />}
              {stage === "off" ? (
                <NotCollecting onStart={() => record(true)} />
              ) : r ? (
                <Analysis
                  site={site}
                  report={r}
                  url={open ? published?.url : undefined}
                  proposing={busy}
                  aiPending={waiting}
                  onProposal={openProposal}
                  onDetail={
                    !offline && r.synthetic === false && site
                      ? (days) => reportDetail(site, days)
                      : undefined
                  }
                  onStop={open ? () => record(false) : undefined}
                />
              ) : (
                stage === "closed" && (
                  <NotOpen
                    onPublish={
                      release === "draft" && spec && !busy && !locked
                        ? () => go("check")
                        : undefined
                    }
                  />
                )
              )}
              </>
            ) : (
              p &&
              r && (
                <Compare
                  proposal={p}
                  report={r}
                  busy={busy || waiting}
                  notice={notice}
                  appliedUrl={
                    applied?.id === p.proposalId ? applied.url : undefined
                  }
                  onApply={() =>
                    send(site, {
                      proposalId: p.proposalId,
                      candidateHash: p.candidateHash,
                      baseRelease: p.baseRelease,
                    })
                  }
                  onBack={() => go("b")}
                />
              )
            )}
            {extras.error && <div className="notice" role="alert">{extras.error}
              {extras.changed && <button type="button" onClick={() => extras.save(extras.pages)}>다시 저장</button>}
            </div>}
            {(notice || saving.trouble) &&
              view !== "check" &&
              view !== "review" && (
                <div className="notice g-lines" role="status">
                  {lines(notice || saving.trouble)}
                </div>
              )}
          </main>
          {view === "a" && spec && (
            <EditBar
              site={site}
              on={extras.active ? extras.editor : editing}
              sharedPreview={shared ? visibleExtra : undefined}
              tools={(page === 0 || (!!extras.active && !extras.readOnly)) && !locked && !busy}
              device={device}
              onDevice={setDevice}
            />
          )}
        </section>
      </div>
      <Confirm
        pop={renew}
        title="새로 만들까요?"
        cancel="지금 사이트 고치기"
        onCancel={() =>
          answerRenew((text, files) => {
            if (made) revise(made, text, files);
          })
        }
        action="새로 만들기"
        onAction={() =>
          answerRenew((text, files) => {
            // 접수됐는지 모르는 요청을 그대로 다시 보낼 때는 잘라내지 않아야 같은 키로 간다.
            const unsure =
              !files.length &&
              [true, false].some((asked) => writes.current.has(hashOf(site, text, asked)));
            generate((!unsure && newTopic(text)) || text, false, files);
          })
        }
      >
        <p>지금 만들던 사이트가 새 사이트로 바뀌어요.</p>
      </Confirm>
      {saving.conflict && !working && (
        <Choose
          title="다른 창에서 고친 내용이 있어요"
          options={[
            ["이 창 내용 쓰기", saving.keepMine],
            [
              "새로 불러오기",
              async () => {
                const saved = await saving.reload();
                if (saved) openSaved(saved);
              },
            ],
          ]}
        >
          <p>새로 불러오면 이 창에서 고친 내용은 사라져요.</p>
        </Choose>
      )}
      {choice && (
        <Choose
          title={choice.mineJob.restoredBase ? "다른 창에서 이전 버전을 복원했어요" : "다른 창에서 공개한 내용이 있어요"}
          options={[
            [
              choice.mineJob.restoredBase ? "저장된 초안 불러오기" : "공개된 내용 쓰기",
              async () => {
                if (choice.mineJob.restoredBase) {
                  const saved = await saving.reload();
                  if (!saved) return;
                  sessionStorage.removeItem(TAB.fix);
                  choose(undefined);
                  openSaved(saved, choice.mineJob.restoredBase);
                  setPhase("done");
                  setMessages(finish);
                  reviveHeld({ ...draftOf(saved), baseRelease: choice.mineJob.restoredBase });
                  return;
                }
                pick({ jobId: choice.job.jobId, revision: choice.job.revision, spec: choice.job.spec }, choice.job);
              },
            ],
            [
              "이 창에서 고친 내용 쓰기",
              () => pick(choice.mine, choice.mineJob),
            ],
          ]}
        >
          <p>
            어떤 내용으로 이어서 고칠지 골라주세요.
            <br />
            고르지 않은 내용은 이 창에서 사라져요.
          </p>
        </Choose>
      )}
      <TakeDown
        pop={takeDown}
        onTakeDown={async () => {
          try {
            publication.takeDown(await unpublish(site));
            go("a");
          } catch (e) {
            // 로그인이 풀렸으면 로그인 화면으로 보내고, 나머지는 팝업이 알린다.
            if (statusOf(e) === 401) return expire();
            throw e;
          }
        }}
      />
    </StudioPhotos>
  );
}
