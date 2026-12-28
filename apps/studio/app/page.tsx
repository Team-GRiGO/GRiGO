"use client";
import { useEffect, useState, useRef } from "react";
import { Landing, offline, Spec } from "@grigo/renderer";
import {
  start,
  edit,
  cancel,
  poll,
  report,
  proposal,
  publish,
  publishedHash,
  hashOf,
  unpublish,
  reopen,
  addressOf,
  me,
  login,
  logout,
  statusOf,
  Founder,
  Report,
  Proposal,
} from "./api";
import { Home } from "./home";
import { Device, Draft, EditBar, useEditor } from "./editor";
import { Login } from "./login";
import { LATER, useQuestions } from "./questions";
import {
  ClosedNotice,
  PublishCheck,
  PublishDone,
  Release,
  TakeDown,
} from "./publish";
import {
  Account,
  Chat,
  Message,
  PAGES,
  SessionCheck,
  StudioNav,
  Tab,
  STEPS,
  ViewBar,
} from "./studio";

// 진행 상황을 확인하지 못하면 이 간격으로 다시 확인하고, 이 시간을 넘으면 멈추고 알린다.
const RETRY_MS = 2000,
  GIVE_UP_MS = 30_000;
const opening = (text: string): Message[] => [
  ...(text ? [{ who: "me" as const, text }] : []),
  {
    who: "ai",
    text: "좋아요, 사이트를 그려볼게요.",
    steps: STEPS,
  },
];
const ready: Message = {
  who: "ai",
  card: true,
  text: "첫 화면이 완성됐어요. 바꾸고 싶은 점이 있으면 편하게 말해주세요.",
};
// 채팅으로 보낸 수정 요청. 끝나지 않으면 보낸 그대로 입력창에 돌려놓는다.
type Fix = {
  text: string;
  // 미리보기에서 고른 요소. 없으면 페이지 전체를 고친다.
  id?: string;
  kind?: string;
  about?: string;
  // 질문에 답한 내용을 모아 보낸 것이면 그 개수
  answers?: number;
};
const fixOpening = ({
  text,
  kind = "페이지",
  about,
  answers,
}: Fix): Message[] => {
  if (answers)
    return [
      {
        who: "ai",
        text: "네, 답한 내용을 넣어볼게요.",
        steps: ["답한 내용 넣기"],
      },
    ];
  return [
    { who: "me", text, about },
    {
      who: "ai",
      text: "네, " + object(kind) + " 고쳐볼게요.",
      steps: [kind + " 고치기"],
    },
  ];
};
const object = (kind: string) => kind + (kind === "페이지" ? "를" : "을");
// 마지막 단계 목록을 끝까지 마친 것으로 표시한다. 뒤에 다른 요청이 와도 그대로 남는다.
const finish = (messages: Message[]) => {
  const last = messages.findLastIndex((m) => m.steps);
  return messages.map((m, i) => (i === last ? { ...m, done: true } : m));
};
// 서버와 화면은 블록의 필드 순서가 다를 수 있어 값만 비교한다.
const same = (a: Spec, b: Spec) => {
  const flat = (s: Spec) =>
    JSON.stringify(s.blocks.map((x) => [x.id, x.type, x.text, x.targetId]));
  return flat(a) === flat(b);
};
// 그대로 다시 보내도 또 실패할 수 있는 경우에는 할 일을 알려준다. 서버의 상태 코드나 실패 코드로 찾는다.
const FIX_REASONS: Record<string, string> = {
  INVALID_OUTPUT:
    "AI가 요청을 제대로 이해하지 못했어요. 조금 더 자세히 적어서 보내주세요.",
  GENERATION_TIMEOUT:
    "시간이 너무 오래 걸려서 고치지 못했어요. 한 번에 한 가지씩 나눠서 보내주세요.",
  403: "로그인한 계정이 바뀌어서 고치지 못했어요. 새로고침한 뒤 계정을 확인해주세요.",
  409: "이 페이지는 최신 상태가 아니에요. 새로고침한 뒤 다시 보내주세요.",
  422: "지금 페이지에 고칠 수 없는 내용이 있어요. 되돌리기를 누른 뒤 다시 보내주세요.",
};
const FIX_FAILED = "잠시 문제가 생겨서 고치지 못했어요. 다시 한번 보내주세요.";
// 고치던 요청과 고치기 전 초안을 탭에 남기는 이름. 새로고침하면 여기서 이어 간다.
const FIX_KEY = "grigo-edit";
// 지금 초안이 새로 만든 뒤 아직 공개하지 않은 페이지라는 표시. AI가 고치면 작업 번호가 바뀌어 번호로는 알 수 없다.
const NEW_KEY = "grigo-new";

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
  // a: 내 사이트, me: 계정, b·review: 분석, check·done: 공개 확인·완료
  const [view, setView] = useState("a"),
    [device, setDevice] = useState<Device>("pc"),
    [page, setPage] = useState(0);
  // 채팅 화면의 자리. API 명세가 정해지면 대화와 진행 단계를 응답 값으로 바꾼다.
  const [messages, setMessages] = useState<Message[]>([]),
    [draft, setDraft] = useState(""),
    [phase, setPhase] = useState<
      "idle" | "making" | "fixing" | "done" | "failed"
    >("idle"),
    [step, setStep] = useState(0);
  const [id, setId] = useState(""),
    [waiting, wait] = useState(false),
    // 지금 화면의 초안. 다시 만들거나 고치는 중이면 작업 번호가 id와 다르다.
    [made, setMade] = useState<Draft>(),
    [fix, setFix] = useState<Fix>();
  const spec = made?.spec,
    working = phase === "making" || phase === "fixing";
  const [r, stats] = useState<Report>(),
    [p, compare] = useState<Proposal>();
  const [selected, select] = useState(false),
    [notice, say] = useState(""),
    [busy, lock] = useState(false);
  const [url, link] = useState(""),
    // 마지막으로 공개한 내용과 주소. 공개를 내려도 다시 열 수 있게 남겨 둔다.
    // 새로고침한 뒤에는 서버의 이력에서 해시만 알 수 있고, 같은 초안을 찾으면 spec을 채운다.
    [published, setPublished] = useState<{
      url: string;
      spec?: Spec;
      hash?: string;
      requestId?: string;
    }>(),
    // 새로 만든 뒤 아직 공개하지 않은 페이지인지
    [fresh, setFresh] = useState(false),
    // 공개를 내렸으면 바로 다시 열 수 있는 마지막 시각
    [closed, setClosed] = useState("");
  const release: Release =
    !published || (closed && Date.now() > Date.parse(closed))
      ? "draft"
      : closed
        ? "closed"
        : published.spec === spec
          ? "live"
          : fresh
            ? "new"
            : "edited";
  const shipping = view === "check" || view === "done";
  const takeDown = useRef<HTMLDialogElement>(null),
    viewBox = useRef<HTMLElement>(null);
  // 좁은 화면은 채팅(#make)과 화면(#view)을 따로 보여준다. 넓은 화면은 둘 다 나란히 보인다.
  const [narrow, setNarrow] = useState(false);
  // 만드는 중에 진행 상황을 확인하지 못한 상태. lost는 멈추고 다시 시도를 기다리는 것, checking은 다시 확인하는 것이다.
  const [signal, setSignal] = useState<"" | "lost" | "checking">("");
  const lost = signal === "lost";
  // 마지막으로 보낸 요청 문장과 그 순번. 멈춘 요청의 늦은 응답은 순번이 달라 버려진다.
  const asked = useRef(""),
    run = useRef(0);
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
  // 미리보기에서 고른 요소는 채팅에도 담긴다. 메인 페이지를 보고 있을 때만 고른 것으로 본다.
  const picked =
    view === "a" && page === 0
      ? spec?.blocks.find((b) => b.id === editing.editor.selected)
      : undefined;
  const kind =
    picked &&
    (picked.type === "heading"
      ? "제목"
      : picked.type === "button"
        ? "버튼"
        : "글");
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
  });
  // 분석 화면을 보는 중. 나머지 화면의 채팅은 내 사이트를 고친다.
  const analysis = view === "b" || view === "review";
  const asking = phase === "done" && !analysis && !!questions.state;
  const answering =
    asking && !picked && questions.now?.type === "text"
      ? questions.now
      : undefined;
  const writes = useRef(new Map<string, string>());
  // 같은 내용을 다시 보내면 같은 키를 쓴다. 끝난 요청은 writes에서 지운다.
  function keyFor(hash: string) {
    const key = writes.current.get(hash) || crypto.randomUUID();
    writes.current.set(hash, key);
    return key;
  }
  // 늦은 응답이 그사이 새로 만든 키를 지우지 않게 자기 키일 때만 지운다.
  function dropKey(hash: string, key: string) {
    if (writes.current.get(hash) === key) writes.current.delete(hash);
  }
  // 접수 응답을 기다리는 수정 요청
  const sending = useRef("");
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
  function go(next: string) {
    setView(next);
    say("");
    link("");
  }
  function error(e: unknown) {
    say(String(e));
  }
  function add(...next: Message[]) {
    setMessages((now) => [...now, ...next]);
  }
  function failed(
    text: string,
    reason = "사이트를 만들지 못했어요. 내용을 확인하고 다시 보내주세요.",
  ) {
    setPhase("failed");
    // 다시 보낼 수 있게 요청 문장을 입력창에 돌려놓는다. 다시 보내면 처음부터 새로 만들므로
    // 기다리며 써 둔 글이 있으면 그 앞에 붙여 원래 요청이 빠지지 않게 한다.
    setDraft((now) =>
      !now.trim() ? text : now.includes(text) ? now : text + "\n" + now,
    );
    add({ who: "ai", text: reason });
  }
  // 고치지 못하면 페이지와 되돌리기 기록은 그대로 두고, 보낸 문장과 고른 부분을 돌려놓는다.
  function unfixed(from: Fix, text = FIX_FAILED) {
    sessionStorage.removeItem(FIX_KEY);
    setPhase("done");
    // 모아 보낸 답은 확인하는 자리에 그대로 있다. 새로고침해 질문이 없으면 문장으로 돌려놓는다.
    if (!from.answers || !questions.state) setDraft((now) => now || from.text);
    if (from.id) editing.select(from.id);
    add({ who: "ai", text });
  }
  function fixed(from: Fix, next: Draft, reason?: string) {
    sessionStorage.removeItem(FIX_KEY);
    setPhase("done");
    // 바뀐 내용이 없으면 되돌릴 것도 없으니 지금 초안을 그대로 쓴다.
    if (!made || same(made.spec, next.spec))
      return add({
        who: "ai",
        text: "이번 요청은 고치지 못했어요.",
        reason,
      });
    editing.replace(next);
    setMessages(finish);
    if (from.answers) questions.close();
    add({
      who: "ai",
      text: reason
        ? "고칠 수 있는 부분만 바꿨어요."
        : from.answers
          ? "답한 내용 " + from.answers + "개를 넣었어요."
          : object(from.kind || "페이지") + " 바꿨어요.",
      reason,
    });
  }
  useEffect(() => {
    const query = matchMedia("(max-width:860px)");
    const sync = () => setNarrow(query.matches);
    sync();
    query.addEventListener("change", sync);
    return () => query.removeEventListener("change", sync);
  }, []);
  // 새로고침하거나 다시 로그인해도 공개한 상태를 잊지 않게 서버의 공개 이력에서 되살린다.
  useEffect(() => {
    if (!site) return;
    const since = Date.now();
    let stopped = false,
      timer: ReturnType<typeof setTimeout>;
    async function restore() {
      try {
        const hash = await publishedHash(site);
        // 그사이 이 화면에서 공개했으면 그 기록이 더 새것이다.
        if (hash && !stopped)
          setPublished((now) => now ?? { url: addressOf(site), hash });
      } catch (e) {
        const status = statusOf(e);
        if (stopped || (status && status < 500)) return;
        if (Date.now() - since < GIVE_UP_MS)
          timer = setTimeout(restore, RETRY_MS);
      }
    }
    restore();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [site]);
  // 되살린 공개본이 지금 초안과 같은 내용이면 고친 것이 없는 상태다.
  useEffect(() => {
    if (!spec || !published?.hash || published.spec) return;
    let stopped = false;
    hashOf(spec).then((hash) => {
      if (stopped || hash !== published.hash) return;
      setPublished({ ...published, spec });
      settled();
    });
    return () => {
      stopped = true;
    };
  }, [spec, published]);
  // 공개 확인·완료 화면은 늘 처음부터 보여준다.
  useEffect(() => {
    if (shipping) viewBox.current?.scrollTo(0, 0);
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
  // 주소의 #login, #make, #view로 첫 화면과 로그인, 제작 화면을 나눠 브라우저 뒤로 가기가 동작하게 한다.
  useEffect(() => {
    const route = () => show(location.hash);
    route();
    addEventListener("hashchange", route);
    return () => removeEventListener("hashchange", route);
  }, []);
  // 처음 열 때와 로그인하고 돌아왔을 때, 새로고침할 때 관리 API에서 로그인 상태를 확인한다.
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    // 동의를 취소하고 돌아온 주소(/?denied=1)는 로그인 전 상태로 두고 주소만 정리한다.
    if (params.has("denied"))
      history.replaceState(null, "", location.pathname + location.hash);
    verify();
  }, []);
  async function verify() {
    let who: Founder | null;
    try {
      who = await me();
    } catch {
      // 확인하지 못한 것은 비로그인이 아니다. 이어서 볼 작업을 남겨 두고 다시 시도하게 한다.
      setSession("failed");
      return;
    }
    sign(who);
    setSession("ready");
    // 탭에 남은 생성 작업은 그 작업을 보낸 계정의 것이다. 계정이 바뀌었거나 로그인하지 않았으면 버린다.
    if (!who || sessionStorage.getItem("grigo-user") !== who.userId) forget();
    if (who) sessionStorage.setItem("grigo-user", who.userId);
    setFresh(!!sessionStorage.getItem(NEW_KEY));
    const last = sessionStorage.getItem("grigo-job");
    const saved = sessionStorage.getItem(FIX_KEY);
    if (saved) {
      // 고치던 중이었으면 고치기 전 초안을 되살리고 결과를 이어서 기다린다.
      const { job, fix, from } = JSON.parse(saved);
      setMade(from);
      setFix(fix);
      setId(job);
      wait(true);
      setPhase("fixing");
      setMessages([
        ...finish(opening(sessionStorage.getItem("grigo-prompt") || "")),
        ready,
        ...fixOpening(fix),
      ]);
    } else if (last) {
      setId(last);
      wait(true);
      setPhase("making");
      asked.current = sessionStorage.getItem("grigo-prompt") || "";
      setMessages(opening(asked.current));
    }
  }
  // 서버에서 로그아웃이 끝난 뒤에만 화면을 비우고 첫 화면(메인 홈)으로 보낸다. 실패하면 로그인 상태를 유지한다.
  function signOut() {
    return logout().then(() => {
      forget();
      location.hash = "";
      onSignedOut();
    });
  }
  function forget() {
    for (const key of [
      "grigo-user",
      "grigo-job",
      "grigo-prompt",
      FIX_KEY,
      NEW_KEY,
    ])
      sessionStorage.removeItem(key);
  }
  // 지금 초안을 공개했으니 다음부터는 같은 페이지를 고친 것이다.
  function settled() {
    setFresh(false);
    sessionStorage.removeItem(NEW_KEY);
  }
  // 로그인이 풀렸으면 화면을 비우고 로그인 화면으로 보낸다.
  function expire() {
    forget();
    onSignedOut();
  }
  // 결과를 더 기다리지 않는다.
  function settle() {
    wait(false);
    setSignal("");
  }
  // 새로고침하면 지금 초안의 작업을 다시 연다. AI가 고치거나 되돌리면 작업이 바뀐다.
  const madeId = made?.jobId;
  useEffect(() => {
    if (madeId && phase === "done") sessionStorage.setItem("grigo-job", madeId);
  }, [madeId, phase]);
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
          const next = { spec: j.spec, jobId: id, revision: j.revision };
          wait(false);
          if (phase === "fixing" && fix) return fixed(fix, next, j.reason);
          setMade(next);
          // 실패하면 이전 초안이 남으므로 다 만든 뒤에 표시한다.
          setFresh(!!sessionStorage.getItem(NEW_KEY));
          editing.reset();
          setPhase("done");
          setMessages(finish);
          add({ ...ready, notes: j.notes });
          questions.open(j.questions);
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
      sessionStorage.removeItem("grigo-job");
      failed(asked.current);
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
  async function generate(text: string, fresh = false) {
    const turn = ++run.current;
    // 만들던 중에 새로 시작하면 이전 작업은 쓰지 않는다.
    if (waiting) cancel(site, id);
    asked.current = text;
    sessionStorage.removeItem(FIX_KEY);
    lock(true);
    settle();
    say("");
    link("");
    setView((now) => (now === "check" || now === "done" ? "a" : now));
    setPage(0);
    editing.reset();
    questions.close();
    setPhase("making");
    setStep(0);
    if (fresh) setMessages(opening(text));
    else add(...opening(text));
    try {
      const j = await start(site, text, crypto.randomUUID());
      // 접수되기 전에 멈췄으면 작업 번호를 받은 지금 취소한다.
      if (turn !== run.current) {
        cancel(site, j.jobId);
        return;
      }
      setId(j.jobId);
      wait(true);
      sessionStorage.setItem("grigo-job", j.jobId);
      sessionStorage.setItem("grigo-prompt", text);
      sessionStorage.setItem(NEW_KEY, "1");
    } catch {
      if (turn === run.current) failed(text);
    } finally {
      if (turn === run.current) lock(false);
    }
  }
  // 지금 화면의 페이지를 채팅 요청대로 고친다. 결과가 올 때까지 편집과 공개를 잠근다.
  async function improve(from: Draft, next: Fix) {
    const turn = ++run.current;
    lock(true);
    setSignal("");
    go("a");
    setPage(0);
    setFix(next);
    setPhase("fixing");
    editing.clear();
    add(...fixOpening(next));
    const { spec, jobId, revision } = from;
    const body = { revision, spec, request: next.text, selected: next.id };
    // 접수됐는지 모르는 채 끊긴 요청을 그대로 다시 보내면 같은 작업을 이어 받는다.
    const hash = JSON.stringify({ jobId, ...body });
    const key = keyFor(hash);
    sending.current = hash;
    try {
      const j = await edit(site, jobId, body, key);
      // 접수된 뒤에 다시 보내는 것은 새 요청이다.
      dropKey(hash, key);
      if (turn !== run.current) {
        cancel(site, j.jobId);
        return;
      }
      setId(j.jobId);
      wait(true);
      sessionStorage.setItem(
        FIX_KEY,
        JSON.stringify({ job: j.jobId, fix: next, from }),
      );
    } catch (e) {
      const status = statusOf(e);
      if (status && status < 500) dropKey(hash, key);
      if (turn !== run.current) return;
      if (status === 401) {
        expire();
      } else unfixed(next, FIX_REASONS[status ?? ""]);
    } finally {
      if (turn === run.current) lock(false);
    }
  }
  // 화면을 바로 멈추고 서버에도 취소를 요청한다. 접수 전이면 번호를 받은 뒤에 취소한다.
  function stop() {
    run.current++;
    // 아직 접수 응답을 기다리는 중이면 보내면서 잠근 것을 푼다.
    if (waiting) cancel(site, id);
    else {
      lock(false);
      // 멈춘 요청은 접수되는 대로 취소한다. 같은 문장을 다시 보내면 새 작업이 되도록 키를 버린다.
      if (phase === "fixing") writes.current.delete(sending.current);
    }
    settle();
    if (phase === "fixing" && fix) unfixed(fix, "고치기를 멈췄어요.");
    else {
      // 접수 전이면 이 탭에 남은 작업은 이전 초안의 것이다.
      if (waiting) sessionStorage.removeItem("grigo-job");
      failed(
        asked.current,
        "만들기를 멈췄어요. 내용을 고쳐서 다시 보내주세요.",
      );
    }
    chat.current?.focus();
  }
  function ask(text: string) {
    if (answering) return questions.answer(text);
    if (phase === "failed" || (view === "a" && !spec)) return generate(text);
    if (made && !analysis)
      return improve(made, {
        text,
        id: picked?.id,
        kind,
        about: picked && kind + " · " + picked.text,
      });
    // 분석에 대한 질문은 아직 받는 API가 없다.
    add(
      { who: "me", text, stage: "분석" },
      { who: "ai", text: "채팅으로 요청하는 기능은 준비하고 있어요." },
    );
  }
  async function send(site: string, body: object) {
    // 내 사이트 공개는 확인 화면의 버튼과 완료 화면이 진행을 보여준다. 개선안 적용은 안내 문구로 알린다.
    const own = "jobId" in body;
    lock(true);
    say(own ? "" : "공개 요청 처리 중…");
    link("");
    const hash = JSON.stringify(body);
    const key = keyFor(hash);
    try {
      const result = await publish(site, body, key);
      if (result.status === "failed") {
        writes.current.delete(hash);
        say(
          own
            ? "공개하지 못했어요.\n방문자에게 보이는 화면은 바뀌지 않았어요.\n접수 번호 " +
                result.requestId
            : "공개 실패 · 기존 공개본 유지 · " + result.requestId,
        );
        return;
      }
      if (result.status === "pending") {
        say("공개 확인 대기 중 · 다시 눌러 조회하세요 · " + result.requestId);
        return;
      }
      // 개선안 적용은 초안과 상관없으니 공개본으로 기록하지 않는다.
      if (own && result.status === "live") {
        setPublished({
          spec: spec!,
          url: result.publicUrl,
          requestId: result.requestId,
        });
        settled();
        setClosed("");
        editing.published(made!.jobId);
        setView((now) => (now === "check" ? "done" : now));
        return;
      }
      say("공개 요청 " + result.requestId + " · " + result.status);
      if (result.status === "live") link(result.publicUrl);
    } catch (e) {
      error(e);
    } finally {
      lock(false);
    }
  }
  // 다시 열면 마지막으로 공개한 내용이 보인다. 고친 내용이 있으면 다시 공개할 수 있게 남는다.
  async function reopenSite() {
    lock(true);
    say("");
    try {
      await reopen();
      setClosed("");
    } catch {
      say("사이트를 다시 열지 못했어요. 잠시 후 다시 눌러주세요.");
    } finally {
      lock(false);
    }
  }
  const series = r?.dailyVisitors || [],
    today = series.at(-1) ?? 0,
    prev = series.at(-2) ?? 0;
  if (screen === "#login")
    return (
      <Login
        onLogin={(provider) => {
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
        onLogin={() => {
          location.hash = "login";
        }}
        onLogout={() => signOut().catch(() => {})}
        hasDraft={!!spec || phase === "making"}
        onMySite={() => {
          go("a");
          location.hash = "make";
        }}
        onAccount={() => {
          go("me");
          // 좁은 화면에서는 계정 페이지가 화면 쪽에 열린다.
          location.hash = narrow ? "view" : "make";
        }}
        onStart={(text) => {
          setView("a");
          setDraft("");
          location.hash = "make";
          generate(text, true);
        }}
      />
    );
  // 로그인한 계정을 알기 전에는 제작 화면을 보여주지 않는다.
  if (!founder)
    return <SessionCheck failed={session === "failed"} onRetry={verify} />;
  const tab = shipping
    ? undefined
    : view === "a"
      ? "site"
      : view === "me"
        ? "me"
        : "data";
  function onTab(next: Tab) {
    openView();
    if (next === "site") return go("a");
    if (next === "me") return go("me");
    go("b");
    report(site).then(stats).catch(error);
  }
  function showView() {
    if (view === "me") go("a");
    openView();
  }
  return (
    <>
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
        siteUrl={
          !shipping && ["live", "edited", "new"].includes(release)
            ? published?.url
            : undefined
        }
        checking={view === "check"}
        publishing={busy}
        canPublish={!!spec && !busy && !working}
        // 바로 공개하지 않고 공개할 화면을 먼저 보여준다.
        onPublish={() => go("check")}
        onTakeDown={() => takeDown.current?.showModal()}
        onReopen={reopenSite}
      />
      <div className="g-studio" data-pane={pane}>
        <Chat
          messages={messages}
          step={signal || !working ? -1 : phase === "making" ? step : 0}
          suggest={phase === "done" && !analysis && !asking}
          busy={busy || working}
          onStop={working ? stop : undefined}
          stopLabel={phase === "fixing" ? "고치기 멈추기" : "만들기 멈추기"}
          signal={signal}
          onRetry={() => setSignal("checking")}
          label={answering ? answering.label + " 답" : "바꾸고 싶은 점"}
          placeholder={
            answering
              ? "여기에 답을 써주세요"
              : analysis
                ? "궁금한 점이나 적용할 방법을 말해보세요"
                : "바꾸고 싶은 점을 말해보세요"
          }
          value={draft}
          onChange={setDraft}
          onSend={ask}
          input={chat}
          about={answering ? answering.label + " 답하기" : kind}
          onAboutClear={answering ? questions.later : editing.clear}
          questions={asking ? questions : undefined}
          onAnswers={() => {
            if (made)
              improve(made, {
                text: questions.request,
                answers: questions.count,
              });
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
        />
        <section ref={viewBox} className="g-view" aria-label="미리보기">
          {!shipping && (
            <ViewBar
              tab={tab}
              onTab={onTab}
              locked={busy}
              pages={view === "a" && !!spec}
              page={page}
              onPage={setPage}
            />
          )}
          <main>
            {view === "a" && release === "closed" && (
              <ClosedNotice until={closed} />
            )}
            {/* 오른쪽 내용은 AI 생성 화면이 정해질 때까지 기존 것을 그대로 쓴다. */}
            {view === "a" ? (
              <div
                className={
                  "g-sheet" +
                  (device === "phone" ? " g-sheet--phone" : "") +
                  (phase === "fixing" ? " g-sheet--fixing" : "")
                }
                data-tool={editing.tool}
                onClick={(e) => {
                  if (!(e.target as HTMLElement).closest("[data-block]"))
                    editing.clear();
                }}
              >
                {spec && page > 0 ? (
                  // 하위 페이지는 아직 생성하지 않는다. 이동만 확인하는 자리다.
                  <div className="g-page-empty">
                    <h1>{PAGES[page]}</h1>
                    <p>이 페이지의 내용은 아직 없어요.</p>
                  </div>
                ) : spec ? (
                  <Landing
                    spec={spec}
                    editor={working ? undefined : editing.editor}
                    fixing={phase === "fixing" ? { id: fix?.id } : undefined}
                    label="A / 편집 중"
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
            ) : view === "me" ? (
              <Account founder={founder} onLogout={signOut} />
            ) : view === "check" ? (
              spec && (
                <PublishCheck
                  spec={spec}
                  address={addressOf(site, published?.url)}
                  release={release}
                  busy={busy}
                  notice={notice}
                  onPublish={() => made && send(site, made)}
                  onBack={() => go("a")}
                  onTakeDown={() => takeDown.current?.showModal()}
                />
              )
            ) : view === "done" ? (
              published && (
                <PublishDone
                  address={addressOf(site, published.url)}
                  url={published.url}
                  requestId={published.requestId}
                  onBack={() => go("a")}
                />
              )
            ) : view === "b" ? (
              r && (
                <>
                  <small>
                    02 / DASHBOARD　·　창업자 B　·　합성 데이터 {r.asOf}
                  </small>
                  <h1>주말 코딩 클래스</h1>
                  <div className="hero">
                    <small>GRiGO ASSISTANT</small>
                    <h2>반갑습니다. 오늘 방문자는 {today}명입니다.</h2>
                    <p>
                      전일 {prev}명 대비{" "}
                      {prev
                        ? (((today - prev) / prev) * 100).toFixed(0) + "%"
                        : "비교 불가"}{" "}
                      · 결제 {r.payments}건입니다. 가장 많이 기록된 신청 코드
                      오류를 살펴볼까요?
                    </p>
                    <button
                      className="primary"
                      onClick={() =>
                        proposal(site, r.reportId)
                          .then((value) => {
                            compare(value);
                            select(false);
                            go("review");
                          })
                          .catch(error)
                      }
                    >
                      개선 시안 보기 →
                    </button>
                  </div>
                  <div className="grid">
                    <section className="panel">
                      <b>최근 7일 방문자 · 명</b>
                      <div className="chart">
                        {series.map((v, i) => (
                          <div
                            key={i}
                            style={{
                              height:
                                Math.max(
                                  18,
                                  (100 * v) / Math.max(...series, 1),
                                ) + "%",
                            }}
                          >
                            {v}
                          </div>
                        ))}
                      </div>
                    </section>
                    <section className="panel">
                      <b>유형별 발생 건수</b>
                      {Object.entries(r.incidents).map(([k, v]) => (
                        <p className="row" key={k}>
                          {
                            (
                              {
                                CODE_FORMAT_INVALID: "신청 코드 형식 오류",
                                PAGE_TIMEOUT: "페이지 응답 지연",
                                PAYMENT_FAILED: "결제 실패",
                              } as Record<string, string>
                            )[k]
                          }
                          <b>{v}건</b>
                        </p>
                      ))}
                    </section>
                  </div>
                </>
              )
            ) : (
              p && (
                <>
                  <small>03 / REVIEW　·　B　·　사전 준비 후보</small>
                  <h1>신청 전에 코드 형식을 알려주세요</h1>
                  <p>
                    형식 오류 {r?.incidents.CODE_FORMAT_INVALID}건이 기록됐어요.
                    버튼 앞에 예시를 보여주는 안입니다. 실제 효과는 적용 후
                    확인해야 합니다.
                  </p>
                  <div className="grid">
                    <Landing spec={p.current} label="V1 / 기존" />
                    <div className={selected ? "selected" : ""}>
                      <Landing spec={p.candidate} label="V2 / 후보" />
                    </div>
                  </div>
                  <div className="row">
                    <button onClick={() => go("b")}>← 보고서</button>
                    <button
                      className="primary"
                      disabled={busy}
                      onClick={() =>
                        selected
                          ? send(site, {
                              proposalId: p.proposalId,
                              candidateHash: p.candidateHash,
                              baseRelease: p.baseRelease,
                            })
                          : select(true)
                      }
                    >
                      {selected ? "V2 적용" : "개선안 선택"}
                    </button>
                  </div>
                </>
              )
            )}
            {notice && view !== "check" && (
              <div className="notice" role="status">
                {notice}{" "}
                {url && (
                  <a href={url} target="_blank" rel="noreferrer">
                    공개 페이지 확인 ↗
                  </a>
                )}
              </div>
            )}
          </main>
          {view === "a" && spec && (
            <EditBar
              on={editing}
              tools={page === 0 && !working}
              device={device}
              onDevice={setDevice}
            />
          )}
        </section>
      </div>
      <TakeDown
        pop={takeDown}
        onTakeDown={async () => {
          const { reopenUntil } = await unpublish();
          setClosed(reopenUntil);
          go("a");
        }}
      />
    </>
  );
}
