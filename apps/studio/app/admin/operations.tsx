import { useEffect, useRef, useState } from "react";
import { control } from "../api";
import styles from "./page.module.css";

export type Blocks = { ai: boolean; publish: boolean };
export type Overview = {
  asOf: string;
  blocked: Blocks;
  sites: { siteId: string; blocked: Blocks; siteBlocked?: Blocks }[];
};

const supportStatuses = {
  open: "접수",
  in_progress: "처리 중",
  resolved: "완료",
};
const historyActions = {
  created: "요청 접수",
  assigned: "담당자 배정",
  unassigned: "담당자 해제",
  replied: "답변 등록",
  status: "상태 변경",
};
type SupportStatus = keyof typeof supportStatuses;
export type SupportRow = {
  id: string;
  status: SupportStatus;
  assigned: boolean;
  version: number;
  createdAt: string;
  updatedAt: string;
};
type SupportDetail = SupportRow & {
  message: string;
  replies: string[];
  assignee: string | null;
  history: {
    action: keyof typeof historyActions;
    at: string;
    actor: string | null;
    status: SupportStatus;
  }[];
};
type SupportAction =
  | { action: "assign" | "unassign" }
  | { action: "reply"; reply: string }
  | { action: "status"; status: SupportStatus };

export async function adminRequest<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(control() + "/v1/admin/" + path, {
    credentials: "include",
    cache: "no-store",
    ...options,
  });
  if (!response.ok) throw response.status;
  return response.json();
}

export function post<T>(path: string, body: object, key?: string) {
  return adminRequest<T>(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(key ? { "Idempotency-Key": key } : {}),
    },
    body: JSON.stringify(body),
  });
}

export function isAccessError(error: unknown) {
  return error === 401 || error === 403;
}

export function localTime(value: string, timeStyle: "short" | "medium" = "short") {
  return new Intl.DateTimeFormat("ko-KR", {
    dateStyle: "medium",
    timeStyle,
    timeZone: "Asia/Seoul",
  }).format(new Date(value));
}

export function SupportList({
  rows, canEdit, onOpen,
}: {
  rows: SupportRow[];
  canEdit: boolean;
  onOpen: (id: string) => void;
}) {
  if (!rows.length) return <p>접수된 지원 요청이 없습니다.</p>;
  return (
    <ul className={styles.tasks}>
      {rows.map((row) => (
        <li key={row.id}>
          <strong>{row.id}</strong>
          <span>{supportStatuses[row.status]} · {row.assigned ? "담당자 배정" : "담당자 미배정"}</span>
          <span>접수 {localTime(row.createdAt)} KST · 변경 {localTime(row.updatedAt)} KST</span>
          {canEdit && <button onClick={() => onOpen(row.id)}>요청 상세 {row.id}</button>}
        </li>
      ))}
    </ul>
  );
}

export function SupportRequest({
  id, operatorId, onBack, onAccessError,
}: {
  id: string;
  operatorId: string;
  onBack: () => void;
  onAccessError: () => void;
}) {
  const path = "support/requests/" + encodeURIComponent(id);
  const [detail, setDetail] = useState<SupportDetail | null>(null);
  const [reply, setReply] = useState("");
  const [nextStatus, setNextStatus] = useState<SupportStatus>("open");
  const [loadError, setLoadError] = useState(false);
  const [actionError, setActionError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);

  useEffect(() => {
    const request = new AbortController();
    adminRequest<SupportDetail>(path, { signal: request.signal }).then((result) => {
      if (request.signal.aborted) return;
      setDetail(result);
      setNextStatus(result.status);
    }).catch((error) => {
      if (request.signal.aborted) return;
      if (isAccessError(error)) onAccessError();
      else setLoadError(true);
    });
    return () => request.abort();
  }, [path, refresh, onAccessError]);

  async function update(action: SupportAction) {
    if (!detail || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setActionError("");
    try {
      const result = await post<SupportDetail>(path, { ...action, version: detail.version });
      setDetail(result);
      setNextStatus(result.status);
      if (action.action === "reply") setReply("");
    } catch (error) {
      if (isAccessError(error)) {
        setDetail(null);
        onAccessError();
      } else if (error === 409) {
        setActionError("요청이 변경되어 최신 내용을 불러옵니다. 처리 이력을 확인한 뒤 다시 시도해 주세요.");
        setDetail(null);
        setRefresh((value) => value + 1);
      } else {
        setActionError("변경 결과를 확인하지 못했습니다. 다시 시도해 주세요.");
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  return (
    <>
      <button onClick={onBack} disabled={busy}>요청 목록</button>
      <h3>지원 요청 {id}</h3>
      {actionError && <p role="alert">{actionError}</p>}
      {loadError ? (
        <>
          <p role="alert">지원 요청을 불러오지 못했습니다.</p>
          <button onClick={() => { setLoadError(false); setRefresh((value) => value + 1); }}>다시 시도</button>
        </>
      ) : !detail ? (
        <p role="status">지원 요청을 불러오는 중입니다.</p>
      ) : (
        <>
          <h4>고객 요청</h4>
          <p className={styles.message}>{detail.message}</p>
          <h4>담당자</h4>
          <p>{detail.assignee ?? "미배정"}</p>
          <div className={styles.actions}>
            <button disabled={busy || detail.assignee === operatorId} onClick={() => void update({ action: "assign" })}>
              {detail.assigned && detail.assignee !== operatorId ? "담당 넘겨받기" : "나에게 배정"}
            </button>
            <button disabled={busy || !detail.assigned} onClick={() => void update({ action: "unassign" })}>배정 해제</button>
          </div>
          <h4>처리 상태</h4>
          <p>현재 상태 · {supportStatuses[detail.status]}</p>
          <div className={styles.actions}>
            <select aria-label="처리 상태" value={nextStatus} disabled={busy} onChange={(event) => setNextStatus(event.target.value as SupportStatus)}>
              {Object.entries(supportStatuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            <button disabled={busy || nextStatus === detail.status} onClick={() => void update({ action: "status", status: nextStatus })}>상태 저장</button>
          </div>
          <h4>답변</h4>
          {detail.replies.length ? (
            <ul className={styles.tasks}>
              {detail.replies.map((item, index) => <li className={styles.message} key={index}>{item}</li>)}
            </ul>
          ) : <p>등록된 답변이 없습니다.</p>}
          <form className={styles.form} onSubmit={(event) => {
            event.preventDefault();
            if (reply.trim()) void update({ action: "reply", reply: reply.trim() });
          }}>
            <label htmlFor="support-reply">새 답변</label>
            <textarea id="support-reply" value={reply} disabled={busy} onChange={(event) => setReply(event.target.value)} maxLength={2000} required />
            <button disabled={busy || !reply.trim()}>답변 등록</button>
          </form>
          <h4>처리 이력</h4>
          {detail.history.length ? (
            <ul className={styles.tasks}>
              {detail.history.map((entry, index) => (
                <li key={index}>
                  <strong>{historyActions[entry.action]} · {supportStatuses[entry.status]}</strong>
                  <span>{entry.actor ?? "고객"} · {localTime(entry.at)} KST</span>
                </li>
              ))}
            </ul>
          ) : <p>처리 이력이 없습니다.</p>}
        </>
      )}
    </>
  );
}

const targets = { ai: "AI 생성", publish: "게시" };
type Target = keyof typeof targets;
type ControlBody = { target: Target; blocked: boolean; siteId: string | null; reason: string };
type ControlChange = ControlBody & { before: boolean; userId: string; at: string };

function impact(target: Target, blocked: boolean) {
  if (target === "ai") {
    return blocked
      ? "새 AI 생성과 AI 수정을 거절하고, 대기 중인 AI 호출을 취소합니다. 이미 시작한 모델 호출과 직접 편집은 계속할 수 있습니다."
      : "새 AI 생성과 AI 수정을 다시 허용합니다. 취소된 작업은 다시 요청해야 합니다.";
  }
  return blocked
    ? "새 게시를 거절하고, 공개 전환을 기다리는 작업을 취소합니다. 이미 공개된 페이지는 유지되며 내리기와 다시 열기는 계속할 수 있습니다."
    : "새 게시를 다시 허용합니다. 취소된 작업은 다시 요청해야 합니다.";
}

function ControlHistory({
  onRetry, onAccessError,
}: {
  onRetry: () => void;
  onAccessError: () => void;
}) {
  const [changes, setChanges] = useState<ControlChange[] | null>(null);
  const [loadError, setLoadError] = useState(false);

  useEffect(() => {
    const request = new AbortController();
    adminRequest<ControlChange[]>("controls?limit=20", { signal: request.signal }).then((result) => {
      if (!request.signal.aborted) setChanges(result);
    }).catch((error) => {
      if (request.signal.aborted) return;
      if (isAccessError(error)) onAccessError();
      else setLoadError(true);
    });
    return () => request.abort();
  }, [onAccessError]);

  if (loadError) return (
    <>
      <p role="alert">변경 이력을 불러오지 못했습니다.</p>
      <button onClick={onRetry}>이력 다시 조회</button>
    </>
  );
  if (!changes) return <p role="status">변경 이력을 불러오는 중입니다.</p>;
  if (!changes.length) return <p>변경 이력이 없습니다.</p>;
  return (
    <ul className={styles.tasks}>
      {changes.map((change, index) => (
        <li key={index}>
          <strong>{targets[change.target]} {change.blocked ? "중지" : "재개"} · {change.siteId ?? "전체 사이트"}</strong>
          <span className={styles.message}>{change.reason}</span>
          <span>{change.userId} · {localTime(change.at)} KST</span>
        </li>
      ))}
    </ul>
  );
}

export function WorkControls({
  initial, selection, canEdit, onAccessError,
}: {
  initial: Overview;
  selection: { siteId: string; target: Target } | null;
  canEdit: boolean;
  onAccessError: () => void;
}) {
  const [overview, setOverview] = useState(initial);
  const [siteId, setSiteId] = useState(selection?.siteId ?? "");
  const [target, setTarget] = useState<Target>(selection?.target ?? "ai");
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState<{ key: string; body: ControlBody } | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [stale, setStale] = useState(false);
  const [busy, setBusy] = useState(false);
  const [historyVersion, setHistoryVersion] = useState(0);
  const submitting = useRef(false);
  const site = overview.sites.find((item) => item.siteId === siteId);
  const blocked = siteId ? site?.siteBlocked?.[target] : overview.blocked[target];
  const label = targets[target] + (blocked ? " 재개" : " 중지");
  const needsRetry = Boolean(pending && error);

  function reloadHistory() {
    setHistoryVersion((value) => value + 1);
  }

  async function reload() {
    setStale(true);
    reloadHistory();
    try {
      setOverview(await adminRequest<Overview>("overview"));
      setStale(false);
    } catch (error) {
      if (isAccessError(error)) onAccessError();
    }
  }

  async function apply() {
    if (!canEdit || !pending || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const change = await post<ControlChange>("controls", pending.body, pending.key);
      setPending(null);
      setReason("");
      setNotice(change.before === change.blocked
        ? `이미 ${change.blocked ? "중지된" : "재개된"} 상태라 바뀐 내용이 없습니다. 입력한 사유는 이력에 남지 않았습니다.`
        : "작업 제어를 적용했습니다.");
      await reload();
    } catch (error) {
      if (isAccessError(error)) {
        setPending(null);
        onAccessError();
      } else if (error === 409) {
        setPending(null);
        setError("변경이 충돌했습니다. 최신 설정을 확인한 뒤 다시 시도해 주세요.");
        await reload();
      } else {
        setError("적용 결과를 확인하지 못했습니다. 같은 요청으로 다시 시도할 수 있습니다.");
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  return (
    <>
      <div className={styles.actions}>
        <label className={styles.form}>작업 종류
          <select value={target} disabled={Boolean(pending) || busy} onChange={(event) => setTarget(event.target.value as Target)}>
            {Object.entries(targets).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
          </select>
        </label>
        <label className={styles.form}>적용 범위
          <select value={siteId} disabled={Boolean(pending) || busy} onChange={(event) => setSiteId(event.target.value)}>
            <option value="">전체 사이트</option>
            {siteId && !site && <option value={siteId}>{siteId} (조회 정보 없음)</option>}
            {overview.sites.map((item) => <option key={item.siteId}>{item.siteId}</option>)}
          </select>
        </label>
      </div>
      <p>전체 설정 · {overview.blocked[target] ? "중지" : "허용"}</p>
      {site && (
        <>
          <p>사이트 자체 설정 · {site.siteBlocked ? (site.siteBlocked[target] ? "중지" : "허용") : "조회 정보 없음"}</p>
          <p>사이트에 적용 중 · {site.blocked[target] ? "중지" : "허용"}</p>
        </>
      )}
      {siteId && !site && <p>이 사이트의 제어 정보를 확인할 수 없습니다.</p>}
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {stale && (
        <>
          <p role="status">{busy ? "최신 설정을 확인하는 중입니다." : "최신 설정을 확인해야 변경할 수 있습니다."}</p>
          <button disabled={busy} onClick={async () => {
            setBusy(true);
            try { await reload(); } finally { setBusy(false); }
          }}>설정 다시 조회</button>
        </>
      )}
      {canEdit && !pending && blocked !== undefined && (
        <form className={styles.form} onSubmit={(event) => {
          event.preventDefault();
          if (stale || busy || !reason.trim()) return;
          setError("");
          setNotice("");
          setPending({
            key: crypto.randomUUID(),
            body: { target, blocked: !blocked, siteId: siteId || null, reason: reason.trim() },
          });
        }}>
          <label htmlFor="control-reason">변경 사유</label>
          <textarea id="control-reason" value={reason} onChange={(event) => setReason(event.target.value)} required maxLength={500} />
          <button disabled={stale || busy || !reason.trim()}>{label} 검토</button>
        </form>
      )}
      {canEdit && pending && (
        <section className={styles.panel} aria-label="작업 제어 확인">
          <h3>{label} 확인</h3>
          <p>범위 · {pending.body.siteId ?? "전체 사이트"}</p>
          <p className={styles.message}>사유 · {pending.body.reason}</p>
          {pending.body.blocked
            ? <p>{impact(target, true)}</p>
            : site && overview.blocked[target]
              ? <p>이 사이트의 자체 설정을 재개합니다. 전체 중지는 계속 적용됩니다.</p>
              : (
                <>
                  <p>{impact(target, false)}</p>
                  {!site && <p>사이트 자체 중지는 계속 적용됩니다.</p>}
                </>
              )}
          <div className={styles.actions}>
            <button disabled={busy || needsRetry} onClick={() => setPending(null)}>취소</button>
            <button disabled={busy} onClick={() => void apply()}>
              {needsRetry ? "같은 요청 다시 시도" : label + " 실행"}
            </button>
          </div>
        </section>
      )}
      <h3>변경 이력</h3>
      <ControlHistory key={historyVersion} onRetry={reloadHistory} onAccessError={onAccessError} />
    </>
  );
}
