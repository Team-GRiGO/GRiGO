import { useEffect, useRef, useState } from "react";
import { contentOf, offline } from "@grigo/renderer";
import {
  DRAFT_CHANGED,
  detailOf,
  loadDraft,
  saveDraft,
  SavedDraft,
  statusOf,
} from "./api";
import type { Draft } from "./editor";
import { TAB } from "./tab";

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
const keptVersion = () => Number(sessionStorage.getItem(TAB.version) || 0);

// 다른 탭이 먼저 저장해 이 탭의 저장이 거절된 상태. server는 그때 서버에 있던 초안이다.
export type Conflict = { server?: SavedDraft };

// 지금 화면의 초안을 서버에 하나 저장한다. 저장은 한 번에 하나만 보내고, 그사이 고친 내용은 끝난 뒤에 보낸다.
// version은 되돌리기 기록에 넣지 않는다. 되돌려도 늘 마지막으로 받은 값을 보내야 다른 탭의 저장을 알아챈다.
export function useDraftSave({
  site,
  draft,
  paused,
  onExpired,
  canChoose,
}: {
  site: string;
  draft?: Draft;
  // 생성이나 AI 수정 중에는 저장하지 않는다.
  paused: boolean;
  onExpired: () => void;
  // 다른 창의 공개로 막혔을 때, 새로고침하면 두 내용 중에서 고를 수 있는지
  canChoose: (draft: Draft) => Promise<boolean>;
}) {
  const on = !offline && !!site;
  const latest = useRef(draft),
    version = useRef(0),
    // 서버에 있다고 아는 내용
    saved = useRef(""),
    // 서버가 형식 오류(422)로 거절한 내용. 다시 고치기 전에는 보내지 않는다.
    rejected = useRef(""),
    sending = useRef<Promise<void>>(undefined),
    syncing = useRef<Promise<void>>(undefined),
    timer = useRef<ReturnType<typeof setTimeout>>(undefined),
    fails = useRef(0),
    // 자동 저장을 멈춘 이유. 새 초안을 열면 다시 저장한다.
    halted = useRef<"" | "conflict" | "stopped">("");
  const [trouble, setTrouble] = useState(""),
    [conflict, setConflict] = useState<Conflict>();
  latest.current = draft;
  // 탭에 남은 값부터 쓴다. 새로고침해도 이 탭이 마지막으로 받은 version을 이어 보낸다.
  useEffect(() => {
    if (on) version.current = keptVersion();
  }, [on]);
  function keep(server: SavedDraft, accepted: Draft = server) {
    version.current = server.version;
    sessionStorage.setItem(TAB.version, String(server.version));
    saved.current = keyOf(accepted);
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
  // 지금 화면이 서버가 거절한 내용일 때만 알린다. 되돌리거나 다시 고쳐 저장하면 지운다.
  function tellRejected() {
    const d = latest.current;
    const now = !!d && keyOf(d) === rejected.current;
    setTrouble(now ? SAVE_REJECTED : "");
  }
  async function send(d: Draft) {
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
      fails.current = 0;
      tellRejected();
    } catch (e) {
      const status = statusOf(e);
      if (status === 401) {
        halt("stopped");
        return onExpired();
      }
      // 다른 탭이 먼저 저장했으면 묻는다. 고르면 덮어쓰거나 불러온다.
      if (status === 409 && detailOf(e) === DRAFT_CHANGED) {
        halt("conflict");
        const server = await loadDraft(site).catch(() => undefined);
        setConflict({ server });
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
        rejected.current = keyOf(d);
        return tellRejected();
      }
      // 일시적인 문제. 같은 내용을 다시 보내도 안전하다. 한 번 더 실패하면 알린다.
      // 저장됐는지 알 수 없어 서버에 있는 내용도 모른다. 되돌린 내용도 다시 보내고 그때까지 안내를 둔다.
      saved.current = "";
      if (++fails.current >= 2) setTrouble(SAVE_FAILED);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => void flush(), SAVE_RETRY_MS);
    }
  }
  // 남은 저장을 끝낸다. 생성이나 AI 수정, 공개를 보내기 전에 부른다.
  // 다른 탭이 먼저 저장해 묻는 중이면 true다. 그 밖의 실패는 그대로 진행한다.
  async function flush(): Promise<boolean> {
    if (!on) return false;
    clearTimeout(timer.current);
    await syncing.current;
    for (;;) {
      if (sending.current) {
        await sending.current;
        continue;
      }
      const d = latest.current;
      const key = d && keyOf(d);
      if (
        !d ||
        halted.current ||
        key === saved.current ||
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
    if (!on || !draft || paused || halted.current) return;
    const key = keyOf(draft);
    if (key === saved.current || key === rejected.current)
      return tellRejected();
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush(), SAVE_DELAY_MS);
  }, [on, draft, paused]);
  useEffect(() => () => clearTimeout(timer.current), []);
  function isSaved() {
    const draft = latest.current;
    return !draft || !on || saved.current === keyOf(draft);
  }
  return {
    trouble,
    conflict,
    flush,
    isSaved,
    // 다른 사이트로 넘어가기 전에 부른다. 남은 편집을 저장했을 때만 true다.
    // 거절된 뒤 다시 고쳤으면 안내가 남아 있어도 저장해 본다. 거절된 그대로면 isSaved가 막는다.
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
      syncing.current = loadDraft(site)
        .then((d) => {
          // 선택한 순간에는 본문 그대로 기준 공개본만 달라질 수 있다.
          const content = contentOf(d.spec);
          if ([next, ...shown].some((s) => s.jobId === d.jobId && contentOf(s.spec) === content))
            keep(d);
        })
        .catch(() => {})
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
      saved.current = keyOf(server);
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
