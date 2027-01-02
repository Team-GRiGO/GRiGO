import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { contentOf, offline } from "@grigo/renderer";
import {
  DRAFT_CHANGED,
  PAGE_LINKS_PAUSED,
  detailOf,
  loadDraft,
  saveDraft,
  SavedDraft,
  siteImageIssue,
  statusOf,
  stockPhotoIssue,
} from "./api";
import type { Draft } from "./editor";
import { keptDraft, TAB } from "./tab";

// 편집을 마치고 이만큼 지나면 서버에 저장한다.
export const SAVE_DELAY_MS = 1000;
// 일시적인 문제로 저장하지 못하면 이 간격으로 다시 저장한다.
export const SAVE_RETRY_MS = 5000;
// 저장이 계속 실패할 때 안내 줄에 띄우는 글
export const SAVE_FAILED =
  "저장하지 못했어요.\n고친 내용은 이 창에 남아 있고, 잠시 뒤 다시 저장해요.";
// 서버에 없는 작업이라 더 저장할 수 없을 때(404)
export const SAVE_STOPPED =
  "이 초안은 더 저장할 수 없어요.\n고친 내용은 이 창에 남아 있어요.";
// 서버가 형식 오류로 거절했을 때(422)
export const SAVE_REJECTED =
  "방금 고친 내용은 저장하지 못했어요.\n되돌리거나 다시 고치면 저장할 수 있어요.";
// 이 사이트를 쓸 수 없을 때(403). 채팅 수정과 공개의 403 안내와 맞춘다.
export const SAVE_ACCOUNT =
  "로그인한 계정이 바뀌어서 저장하지 못했어요.\n새로고침한 뒤 계정을 확인해주세요.";
// 다른 창의 공개로 막혔을 때(409). 채팅 수정과 공개에서 쓰는 안내를 그대로 쓴다.
export const SAVE_CHOICE =
  "다른 창에서 공개한 내용이 있어요.\n새로고침하면 어떤 내용으로 이어서 고칠지 고를 수 있어요.";
export const SAVE_STALE =
  "다른 창에서 이미 공개했어요.\n새로고침해도 안 되면 새로 만들어주세요.";

// revision은 공개할 때 바뀌어 비교하지 않는다.
const keyOf = ({ jobId, spec, baseRelease }: Draft) =>
  JSON.stringify([jobId, baseRelease, contentOf(spec)]);
// 저장한 초안의 표시. bare는 기준 공개본을 뺀 값이다.
type Mark = { key: string; bare: string; revision: number };
const markOf = (d: Draft): Mark => ({
  key: keyOf(d),
  bare: keyOf({ ...d, baseRelease: undefined }),
  revision: d.revision,
});
// 공개하면 서버가 revision을 올리고 고른 기준 공개본을 지운다. 그렇게 지워진 것만 같은 초안으로 본다.
// revision이 그대로거나 다른 기준 공개본이 있으면 다른 창이 바꾼 것일 수 있어 다르게 본다.
const same = (mark: Mark | undefined, d: Draft, key = keyOf(d)) =>
  !!mark &&
  (mark.key === key ||
    (!d.baseRelease && d.revision > mark.revision && mark.bare === key));
const keptVersion = () => Number(sessionStorage.getItem(TAB.version) || 0);
// 새로고침 전에 저장하지 못한 편집이 있는 초안인지
const leftUnsaved = (jobId: string) =>
  sessionStorage.getItem(TAB.unsaved) === jobId;
const markUnsaved = (jobId: string) =>
  sessionStorage.setItem(TAB.unsaved, jobId);
// 보냈지만 결과를 확정하지 못한 저장
type Sent = Mark & { version: number };
const sentSaves = (): Sent[] =>
  JSON.parse(sessionStorage.getItem(TAB.saving) || "[]");
const keepSaves = (list: Sent[]) =>
  sessionStorage.setItem(TAB.saving, JSON.stringify(list));
// 초안은 100KB를 넘을 수 있어 내용 대신 짧은 값(64비트와 길이)을 남긴다.
// 닫히는 화면에서는 crypto.subtle의 답을 기다릴 수 없어 바로 계산한다.
function shortOf(text: string) {
  let a = 0xdeadbeef,
    b = 0x41c6ce57;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    a = Math.imul(a ^ c, 2654435761);
    b = Math.imul(b ^ c, 1597334677);
  }
  a =
    Math.imul(a ^ (a >>> 16), 2246822507) ^
    Math.imul(b ^ (b >>> 13), 3266489909);
  b =
    Math.imul(b ^ (b >>> 16), 2246822507) ^
    Math.imul(a ^ (a >>> 13), 3266489909);
  return [text.length, a >>> 0, b >>> 0].join("-");
}

// 쓰던 글은 바깥을 눌렀을 때처럼 마친다. 섹션 페이지는 iframe 안에서 고친다.
function finishWriting() {
  const at = document.activeElement;
  const el =
    at instanceof HTMLIFrameElement ? at.contentDocument?.activeElement : at;
  if (el?.matches(".edit-text textarea, [contenteditable]"))
    flushSync(() => (el as HTMLElement).blur());
}

// 다른 탭이 먼저 저장해 이 탭의 저장이 거절된 상태. server는 그때 서버에 있던 초안이다.
export type Conflict = { server?: SavedDraft };

// 지금 화면의 초안을 서버에 하나 저장한다. 저장은 한 번에 하나만 보내고, 그사이 고친 내용은 끝난 뒤에 보낸다.
// version은 되돌리기 기록에 넣지 않는다. 되돌려도 늘 마지막으로 받은 값을 보내야 다른 탭의 저장을 알아챈다.
export function useDraftSave({
  site,
  checking,
  draft,
  hasUnsavedPages,
  paused,
  onExpired,
  canChoose,
}: {
  site: string;
  // 로그인 상태를 아직 확인하지 못해 site를 모른다.
  checking: boolean;
  draft?: Draft;
  hasUnsavedPages?: () => boolean;
  // 생성이나 AI 수정 중에는 저장하지 않는다.
  paused: boolean;
  onExpired: () => void;
  // 다른 창의 공개로 막혔을 때, 새로고침하면 두 내용 중에서 고를 수 있는지
  canChoose: (draft: Draft) => Promise<boolean>;
}) {
  const on = !offline && !!site;
  const latest = useRef(draft),
    version = useRef(0),
    // 서버에 있다고 아는 내용. 모르면 비운다.
    saved = useRef<Mark & { writtenHere?: boolean }>(undefined),
    // 서버가 형식 또는 사진 문제로 거절한 내용. 다시 고치기 전에는 보내지 않는다.
    rejected = useRef(""),
    rejectedMessage = useRef(""),
    sending = useRef<Promise<void>>(undefined),
    syncing = useRef<Promise<void>>(undefined),
    timer = useRef<ReturnType<typeof setTimeout>>(undefined),
    canAutosave = useRef(false),
    fails = useRef(0),
    // 자동 저장을 멈춘 이유. 새 초안을 열면 다시 저장한다.
    halted = useRef<"" | "conflict" | "stopped">(""),
    // 화면에 막 연 내용. 서버의 초안과 맞춰 보기 전에는 저장할 것이 있는지 모르므로 묻지 않는다.
    opened = useRef<string>(undefined);
  const [trouble, setTrouble] = useState(""),
    [conflict, setConflict] = useState<Conflict>();
  latest.current = draft;
  useEffect(() => {
    canAutosave.current = on && !paused;
    return () => {
      canAutosave.current = false;
      cancelScheduled();
    };
  }, [on, paused]);
  function cancelScheduled() {
    clearTimeout(timer.current);
    timer.current = undefined;
  }
  // 이전 저장의 응답이 AI 작업을 시작한 뒤에 와도 저장을 예약하지 않는다.
  function schedule(delay: number) {
    cancelScheduled();
    if (canAutosave.current)
      timer.current = setTimeout(() => void flush(true), delay);
  }
  // 탭에 남은 값부터 쓴다. 새로고침해도 이 탭이 마지막으로 받은 version을 이어 보낸다.
  useEffect(() => {
    if (on) version.current = keptVersion();
  }, [on]);
  function keep(server: SavedDraft, accepted?: Draft) {
    if (rejectedMessage.current !== SAVE_REJECTED) rejected.current = "";
    version.current = server.version;
    sessionStorage.setItem(TAB.version, String(server.version));
    saved.current = { ...markOf(accepted ?? server), writtenHere: !!accepted };
    opened.current = "";
    sessionStorage.removeItem(TAB.unsaved);
    // 이보다 낮은 번호로 보낸 것은 이제 서버가 받지 않는다. 같은 번호로 보낸 다른 내용은 아직 닿을 수 있다.
    const key = shortOf(saved.current.key);
    keepSaves(
      sentSaves().filter((s) => s.version >= server.version && s.key !== key),
    );
  }
  function halt(why: "conflict" | "stopped") {
    halted.current = why;
    clearTimeout(timer.current);
  }
  function resume() {
    halted.current = "";
    fails.current = 0;
    setTrouble("");
    setConflict(undefined);
  }
  async function changed(of: string, known?: (server: SavedDraft) => boolean) {
    halt("conflict");
    const current = latest.current;
    const server = await loadDraft(of).catch(() => undefined);
    if (server && known && (
      (current && latest.current === current && current.revision === server.revision && same(markOf(current), server)) ||
      known?.(server)
    )) {
      keep(server);
      resume();
      return false;
    }
    setConflict({ server });
    return true;
  }
  // 지금 화면이 서버가 거절한 내용일 때만 알린다. 되돌리거나 다시 고쳐 저장하면 지운다.
  function tellRejected() {
    const d = latest.current;
    const now = !!d && keyOf(d) === rejected.current;
    setTrouble(now ? rejectedMessage.current : "");
  }
  async function send(d: Draft) {
    // 저장을 시도한 내용은 서버에 없는 것이다. 실패하면 닫을 때 묻는다.
    opened.current = "";
    markUnsaved(d.jobId);
    const mark = markOf(d),
      known = saved.current,
      // 이번 것보다 먼저 보내고 결과를 확정하지 못한 것. 새로고침하기 전에 보낸 것도 있다.
      before = sentSaves(),
      mine = {
        version: version.current,
        key: shortOf(mark.key),
        bare: shortOf(mark.bare),
        revision: mark.revision,
      };
    // 답을 받을 때까지는 서버의 내용을 모른다. 그사이 되돌려도 저장할 것이 있는 것으로 본다.
    saved.current = undefined;
    keepSaves([
      ...before.filter((s) => s.version !== mine.version || s.key !== mine.key),
      mine,
    ]);
    try {
      const response = await saveDraft(site, {
        jobId: d.jobId,
        revision: d.revision,
        spec: d.spec,
        baseRelease: d.baseRelease,
        version: version.current,
      });
      // 이전 API는 기준 공개본을 응답에서 생략한다. 성공한 요청의 초안을 저장한 것으로 본다.
      keep(response, d);
      // 서버가 지금 내용을 확인해 줬다. 더 늦게 닿는 내 저장과 다른 탭의 같은 편집은 가릴 수 없으므로,
      // 확실하지 않으면 덮어쓰지 않고 묻는다.
      keepSaves([]);
      fails.current = 0;
      tellRejected();
    } catch (e) {
      const status = statusOf(e),
        changed = status === 409 && detailOf(e) === DRAFT_CHANGED;
      // 4xx는 서버가 받지 않은 것이 분명하다. 5xx와 연결 끊김은 닿았을 수 있어 목록에 남긴다.
      if (status && status < 500) {
        keepSaves(before);
        // 다른 탭이 먼저 저장했으면 서버의 내용은 이 탭이 알던 것이 아니다.
        if (!changed) {
          saved.current = known;
          // 보내는 중에 저장한 내용으로 되돌렸으면 남은 편집이 없다.
          const now = latest.current;
          if (now && same(known, now))
            sessionStorage.removeItem(TAB.unsaved);
        }
      }
      if (status === 401) {
        halt("stopped");
        return onExpired();
      }
      if (detailOf(e) === "PAGE_LINKS_NOT_ENABLED") {
        rejected.current = keyOf(d);
        rejectedMessage.current = PAGE_LINKS_PAUSED;
        return tellRejected();
      }
      const photo = stockPhotoIssue(e);
      if (status === 409 && photo) {
        // 같은 사진으로 반복 저장하지 않고, 다음 편집부터 자동 저장을 이어 간다.
        if (latest.current && same(saved.current, latest.current)) return;
        rejected.current = keyOf(d);
        rejectedMessage.current = "초안을 저장하지 못했어요.\n" + photo;
        tellRejected();
        return;
      }
      // 다른 탭이 먼저 저장했으면 묻는다. 고르면 덮어쓰거나 불러온다.
      if (changed) {
        halt("conflict");
        const server = await loadDraft(site).catch(() => undefined);
        const at = server && shortOf(keyOf(server));
        // 서버의 초안이 이 탭이 먼저 보낸 것이 그대로 저장된 것이면 남의 저장이 아니다. 그 번호를 받고 flush가 다시 보낸다.
        // 저장마다 번호가 1 오르므로, 그 뒤에 누가 저장했으면 내용이 같아도 번호가 다르다.
        if (
          server &&
          before.some(
            (s) => s.version + 1 === server.version && same(s, server, at),
          )
        ) {
          keep(server, server);
          halted.current = "";
          return;
        }
        setConflict({ server });
        return;
      }
      // 사진 한도나 사라진 사진은 다른 창과의 충돌이 아니다. 다음 교체부터 저장을 이어 간다.
      const image = siteImageIssue(e);
      if (image) {
        if (latest.current && same(saved.current, latest.current)) return;
        rejected.current = keyOf(d);
        rejectedMessage.current = "초안을 저장하지 못했어요. " + image;
        tellRejected();
        return;
      }
      // 다른 공개나 복원으로 막힌 것은 덮어써도 다시 막힌다. 저장을 멈추고 새로고침을 안내한다.
      if (status === 409) {
        halt("stopped");
        setTrouble((await canChoose(d)) ? SAVE_CHOICE : SAVE_STALE);
        return;
      }
      // 이 사이트를 쓸 수 없거나 없는 작업이면 다시 보내도 같다.
      if (status === 403 || status === 404) {
        halt("stopped");
        setTrouble(status === 403 ? SAVE_ACCOUNT : SAVE_STOPPED);
        return;
      }
      // 원본에 없는 블록이나 형식 오류. 편집 내용은 그대로 두고, 다시 고치면 그 내용으로 저장한다.
      if (status === 422) {
        rejectedMessage.current = SAVE_REJECTED;
        rejected.current = keyOf(d);
        return tellRejected();
      }
      // 일시적인 문제. 같은 내용을 다시 보내도 안전하다. 한 번 더 실패하면 알린다.
      if (++fails.current >= 2 || photo)
        setTrouble(photo ? "공용 사진을 확인하지 못했어요. 잠시 뒤 다시 저장해요." : SAVE_FAILED);
      schedule(SAVE_RETRY_MS);
    }
  }
  // 남은 저장을 끝낸다. 생성이나 AI 수정, 공개를 보내기 전에 부른다.
  // 다른 탭이 먼저 저장해 묻는 중이면 true다. 그 밖의 실패는 그대로 진행한다.
  async function flush(automatic = false): Promise<boolean> {
    if (!on) return false;
    cancelScheduled();
    await syncing.current;
    for (;;) {
      // 예약 이후 동기화나 전송을 기다리는 동안에도 작업이 시작될 수 있다.
      if (automatic && !canAutosave.current) return false;
      if (sending.current) {
        await sending.current;
        continue;
      }
      const d = latest.current;
      const key = d && keyOf(d);
      if (
        !d ||
        halted.current ||
        same(saved.current, d) ||
        key === rejected.current
      )
        return halted.current === "conflict";
      const before = fails.current;
      sending.current = send(d).finally(() => (sending.current = undefined));
      await sending.current;
      // 실패했으면 다음 시도는 타이머에 맡긴다.
      if (fails.current > before) return false;
    }
  }
  // 편집을 마치고 1초 뒤에 저장한다. 그사이 또 고치면 다시 1초를 기다린다.
  useEffect(() => {
    cancelScheduled();
    if (!on || !draft || paused) return;
    const key = keyOf(draft);
    // 저장한 내용으로 되돌리면 이전 사진 오류와 닫기 경고를 함께 지운다.
    if (same(saved.current, draft)) {
      if (rejected.current && !halted.current) {
        if (rejectedMessage.current !== SAVE_REJECTED) rejected.current = "";
        setTrouble("");
      }
      return sessionStorage.removeItem(TAB.unsaved);
    }
    if (halted.current) return;
    if (key === rejected.current) return tellRejected();
    schedule(SAVE_DELAY_MS);
  }, [on, draft, paused]);
  // 새로고침해 되살린 초안처럼 sync 없이 열린 첫 내용
  useEffect(() => {
    if (draft)
      opened.current ??= leftUnsaved(draft.jobId)
        ? ""
        : keyOf(draft);
  }, [draft]);
  // 서버에 없는 편집이 이 창에 있는지. 저장을 멈췄거나 거절된 내용도 탭을 닫으면 사라진다.
  function unsaved() {
    const d = latest.current;
    // 새로고침한 뒤 초안이 열리기 전에는 저장하지 못한 편집이 탭에만 있다.
    if (!d) {
      const kept = keptDraft();
      return !!kept && leftUnsaved(kept.jobId);
    }
    return !same(saved.current, d) && keyOf(d) !== opened.current;
  }
  // 탭을 닫거나 새로고침하면 브라우저가 묻게 하고, 기다리던 저장은 바로 보낸다.
  // 휴대폰은 닫을 때 묻지 못하는 브라우저가 있어 화면이 가려질 때도 바로 저장한다.
  // AI가 만드는 중에 저장하면 번호가 올라 결과가 초안으로 남지 않으므로 보내지 않는다.
  useEffect(() => {
    // 로그인을 확인하는 동안에도 탭에 남은 편집은 닫으면 사라진다.
    if (!on && (offline || !checking)) return;
    function ask(e: BeforeUnloadEvent) {
      finishWriting();
      // 추가 페이지 저장은 이미 시작됐다. 메인 초안에 미저장 표시를 남기지 않는다.
      if (hasUnsavedPages?.()) e.preventDefault();
      if (!unsaved()) return;
      // 저장을 보내기 전에 화면이 사라질 수 있다.
      if (latest.current) markUnsaved(latest.current.jobId);
      e.preventDefault();
      if (!paused) void flush();
    }
    function hide() {
      if (!document.hidden || paused) return;
      finishWriting();
      if (unsaved()) void flush();
    }
    addEventListener("beforeunload", ask);
    document.addEventListener("visibilitychange", hide);
    return () => {
      removeEventListener("beforeunload", ask);
      document.removeEventListener("visibilitychange", hide);
    };
  });
  function isSaved() {
    const draft = latest.current;
    return !draft || !on || same(saved.current, draft);
  }
  return {
    trouble,
    conflict,
    flush,
    cancelScheduled,
    get version() { return version.current; },
    changed,
    currentVersion: () => version.current,
    // 재시도 전에 이미 보낸 자동 저장만 기다린다. 서버에서 읽은 같은 내용은 이 창의 저장이 아니다.
    async savedHereSince(d: Draft, previous: number) {
      await sending.current;
      return latest.current === d && version.current > previous &&
        !!saved.current?.writtenHere && same(saved.current, d);
    },
    // Read, but never save over a draft while the publication choice is unanswered.
    // Only a draft already shown to the user may supply the new generation's CAS version.
    async versionOfShown(of: string, shown: Draft[]): Promise<number | undefined> {
      if (offline) return version.current;
      await syncing.current;
      await sending.current;
      let d: SavedDraft;
      try {
        d = await loadDraft(of);
      } catch (e) {
        // Older releases can predate drafts. Version 0 still rejects a concurrent first save.
        if (statusOf(e) === 404) return 0;
        throw e;
      }
      if (shown.some((v) => v.revision === d.revision && v.jobId === d.jobId && contentOf(v.spec) === contentOf(d.spec)))
        return d.version;
    },
    isSaved,
    async canLeave() {
      return (!trouble || trouble === SAVE_REJECTED) && !(await flush()) && isSaved();
    },
    // 생성이나 AI 수정이 끝나 새 초안을 열었다. 서버의 초안이 같은 내용이면 version을 맞춘다.
    // 작업 번호가 다르면 그 결과는 초안으로 저장되지 않은 것이라 다음 저장에서 알게 된다.
    // shown은 사용자가 고를 때 본 내용들이다. 서버의 초안이 그중 하나면 덮어쓰도록 그 번호를 받는다.
    // 고르는 사이 다른 탭이 또 저장한 내용이면 받지 않는다. 다음 저장이 거절되어 다시 묻는다.
    sync(next: Draft, shown: Draft[] = []) {
      if (!on) return;
      resume();
      // 새로 연 작업이면 앞 초안의 표시는 지운다. 새로고침해 되살린 것이면 처음부터 저장 안 된 것으로 본다.
      const left = leftUnsaved(next.jobId);
      if (!left) sessionStorage.removeItem(TAB.unsaved);
      opened.current = left ? "" : keyOf(next);
      syncing.current = loadDraft(site)
        .then((d) => {
          // 선택한 순간에는 본문 그대로 기준 공개본만 달라질 수 있다.
          const content = contentOf(d.spec);
          if ([next, ...shown].some((s) => s.jobId === d.jobId && contentOf(s.spec) === content)) {
            keep(d);
            // 새로고침 전에 보낸 다른 내용이 아직 닿는 중일 수 있다. 지금 내용을 한 번 더 보내 확인한다.
            if (left && sentSaves().length) {
              saved.current = undefined;
              markUnsaved(next.jobId);
              schedule(SAVE_DELAY_MS);
            }
          }
        })
        .catch(() => {})
        // 서버와 다르거나 확인하지 못했으면 저장할 것이 있는 것으로 본다.
        .then(() => {
          opened.current = "";
        })
        .finally(() => (syncing.current = undefined));
    },
    // 탭에 이어 쓸 것이 없을 때 서버의 초안을 연다. 없거나(404) 이 사이트를 쓸 수 없으면(403) null이다.
    // 확인하지 못한 것(408, 429, 5xx, 연결 끊김 등)은 없는 것이 아니라 오류를 그대로 던진다.
    // 로그인을 막 확인한 때라 화면의 사이트가 아직 비어 있을 수 있어 사이트를 받는다.
    // live가 false면 로그아웃했거나 다시 확인한 것이라 늦은 응답으로 아무것도 바꾸지 않는다.
    async load(of: string, live: () => boolean): Promise<SavedDraft | null> {
      if (offline || !of) return null;
      try {
        const d = await loadDraft(of);
        if (live()) keep(d);
        return d;
      } catch (e) {
        const status = statusOf(e);
        if (status === 401) {
          if (live()) onExpired();
          return null;
        }
        if (status === 403 || status === 404) return null;
        throw e;
      }
    },
    // 409 팝업에서 이 창의 내용을 고른 것. 다른 탭의 저장 위에 덮어쓴다.
    // 서버의 초안을 읽지 못했으면 팝업을 그대로 두고 다시 고르게 한다.
    async keepMine() {
      const server =
        (await loadDraft(site).catch(() => undefined)) ?? conflict?.server;
      if (!server) return;
      version.current = server.version;
      sessionStorage.setItem(TAB.version, String(server.version));
      saved.current = markOf(server);
      resume();
      tellRejected();
      void flush();
    },
    // 409 팝업에서 새로 불러오기를 고른 것. 서버의 초안을 돌려주면 화면이 연다.
    async reload(): Promise<SavedDraft | undefined> {
      const d =
        (await loadDraft(site).catch(() => undefined)) ?? conflict?.server;
      if (!d) return;
      keep(d);
      resume();
      return d;
    },
  };
}
