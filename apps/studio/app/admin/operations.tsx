import { useCallback, useEffect, useRef, useState } from "react";
import { control } from "../api";
import { photoRestoreIssue } from "../held-photos";
import styles from "./page.module.css";
import { Card, Grid, Note, Pair, Pill, Shielded, Table, Top } from "./ui";

export type Blocks = { ai: boolean; publish: boolean };
export type Overview = {
  asOf: string;
  blocked: Blocks;
  page?: {
    offset: number;
    limit: number;
    total: number;
    nextOffset: number | null;
    blockedCounts: Record<keyof Blocks, number>;
  };
  sites: {
    siteId: string;
    blocked: Blocks;
    siteBlocked?: Blocks;
    publication?: { status: "never" | "live" | "unpublished" };
    releaseId?: string | null;
    jobs?: Record<string, number>;
    releases?: Record<string, number>;
  }[];
};

export const overviewPath = (offset = 0, siteId?: string) =>
  "overview?limit=50&" + (siteId ? "siteId=" + encodeURIComponent(siteId) : "offset=" + offset);

function SitePager({ page, busy, move }: {
  page: NonNullable<Overview["page"]>;
  busy: boolean;
  move: (offset: number) => void;
}) {
  const { offset, limit, nextOffset, total } = page;
  return (
    <div className={styles.pager} role="group" aria-label="사이트 목록 페이지">
      <span aria-live="polite">전체 {total}곳{offset < total
        ? " 중 " + (offset + 1) + "~" + Math.min(offset + limit, total) + "번째" : " · 이 페이지에 사이트 없음"}</span>
      <button type="button" className={styles.btn} disabled={busy || !offset}
        onClick={() => move(Math.max(0, offset - limit))}>이전</button>
      <button type="button" className={styles.btn} disabled={busy || nextOffset === null}
        onClick={() => nextOffset !== null && move(nextOffset)}>다음</button>
    </div>
  );
}

// 현황에서는 전체 건수를 항상 보인다. 이 페이지의 개별 중지만 목록에 나누어 표시한다.
export function SiteStops({ initial, onAccessError }: {
  initial: Overview;
  onAccessError: () => void;
}) {
  const [overview, set] = useState(initial);
  const [filter, choose] = useState("");
  const [busy, loading] = useState(false);
  const [error, fail] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  async function move(offset: number) {
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    loading(true);
    fail(false);
    try {
      const next = await adminRequest<Overview>(overviewPath(offset), { signal: request.signal });
      if (!request.signal.aborted) set(next);
    } catch (error) {
      if (request.signal.aborted) return;
      if (isAccessError(error)) onAccessError();
      else fail(true);
    } finally {
      if (!request.signal.aborted) loading(false);
    }
  }
  const { page } = overview;
  const entries = (["ai", "publish"] as const).flatMap((target) => {
    const name = targets[target];
    if (!page && overview.blocked[target])
      return [<Pair key={target} name={name}><Pill kind="off">중지</Pill></Pair>];
    return overview.sites.filter((site) =>
      (!filter || filter === target) && (page ? site.siteBlocked : site.blocked)?.[target],
    ).map(({ siteId }) => (
      <Pair key={target + siteId} name={name + " · " + siteId}><Pill kind="off">중지</Pill></Pair>
    ));
  });
  if (!page) return <>{entries}</>;
  return (
    <div className={styles.siteStops}>
      {(["ai", "publish"] as const).map((target) => (
        <Pair key={target} name={targets[target]}>
          <span>전체 {overview.blocked[target] ? "중지" : "정상"} · 개별 중지 {page.blockedCounts[target]}곳</span>
        </Pair>
      ))}
      <div className={styles.row}>
        <label htmlFor="stops">이 페이지의 개별 중지</label>
        <select id="stops" value={filter} onChange={(event) => choose(event.target.value)}>
          <option value="">모든 작업</option>
          <option value="ai">AI 생성</option>
          <option value="publish">게시</option>
        </select>
      </div>
      <SitePager page={page} busy={busy} move={move} />
      {busy ? <Note>사이트를 조회하고 있어요.</Note> :
        entries.length ? entries : <Note>이 페이지에는 조건에 맞는 중지 항목이 없어요.</Note>}
      {error && <p role="alert" className={styles.error}>이전 조회 결과를 표시하고 있어요. 다시 시도해 주세요.</p>}
    </div>
  );
}

const supportStatuses = {
  open: "접수",
  in_progress: "처리 중",
  resolved: "완료",
};
const supportPills = { open: "wait", in_progress: "run", resolved: "ok" } as const;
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
  if (!response.ok) {
    if (/^incidents\/[^/]+\/restore$/.test(path) && [409, 503].includes(response.status)) {
      const body = await response.json?.().catch(() => undefined);
      const photo = photoRestoreIssue(response.status, body?.detail);
      if (photo) throw photo;
    }
    throw response.status;
  }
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

export function kstDay(value: string | number) {
  return new Date(value).toLocaleDateString("en-CA", { timeZone: "Asia/Seoul" });
}

// 표는 폭이 좁아 월·일과 24시간 시각만 쓴다.
export function shortTime(value: string) {
  return new Intl.DateTimeFormat("ko-KR", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "Asia/Seoul",
  }).format(new Date(value));
}

export function Support({
  rows, canEdit, operatorId, onRefresh, onAccessError,
}: {
  rows: SupportRow[];
  canEdit: boolean;
  operatorId: string;
  onRefresh: () => void;
  onAccessError: () => void;
}) {
  const [selected, setSelected] = useState<string | null>(null);
  const [updates, setUpdates] = useState<Record<string, SupportRow>>({});
  const [detail, setDetail] = useState<SupportDetail | null>(null);
  const [reply, setReply] = useState("");
  const [nextStatus, setNextStatus] = useState<SupportStatus>("open");
  const [loadError, setLoadError] = useState(false);
  const [actionError, setActionError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  const path = selected && "support/requests/" + encodeURIComponent(selected);
  const list = rows.map((row) => updates[row.id]?.version > row.version ? updates[row.id] : row);

  const show = useCallback((result: SupportDetail) => {
    setDetail(result);
    setNextStatus(result.status);
    setUpdates((current) => ({ ...current, [result.id]: result }));
  }, []);

  useEffect(() => {
    if (!path) return;
    const request = new AbortController();
    adminRequest<SupportDetail>(path, { signal: request.signal }).then((result) => {
      if (!request.signal.aborted) show(result);
    }).catch((error) => {
      if (request.signal.aborted) return;
      if (isAccessError(error)) onAccessError();
      else setLoadError(true);
    });
    return () => request.abort();
  }, [path, refresh, show, onAccessError]);

  function canLeave() {
    return !reply.trim() || window.confirm("작성 중인 답변이 사라져요. 계속할까요?");
  }

  function open(id: string) {
    if (id === selected || !canLeave()) return;
    setSelected(id);
    setDetail(null);
    setReply("");
    setLoadError(false);
    setActionError("");
  }

  async function update(action: SupportAction) {
    if (!path || !detail || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setActionError("");
    try {
      show(await post<SupportDetail>(path, { ...action, version: detail.version }));
      if (action.action === "reply") setReply("");
    } catch (error) {
      if (isAccessError(error)) {
        setDetail(null);
        onAccessError();
      } else if (error === 409) {
        setActionError("요청이 변경되어 최신 내용을 불러와요. 처리 이력을 확인한 뒤 다시 시도해 주세요.");
        setDetail(null);
        setRefresh((value) => value + 1);
      } else {
        setActionError("변경 결과를 확인하지 못했어요. 다시 시도해 주세요.");
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  return (
    <>
      <Top title="고객지원" note="KST 기준" disabled={busy} onRefresh={() => { if (canLeave()) onRefresh(); }} />
      {!canEdit && <Shielded>조회 전용 · 운영 조치와 변경이 제한돼요.</Shielded>}
      <Grid columns="11">
        <Card title="지원 요청함" note={"접수 " + list.length + "건"}>
          {!list.length ? <Note>접수된 지원 요청이 없어요.</Note> : (
            <Table label="지원 요청함" columns={["접수", "요청", "담당자", "상태"]}>
              {list.map((row) => (
                <tr key={row.id} aria-selected={row.id === selected}>
                  <td>{shortTime(row.createdAt)}</td>
                  <td>
                    {canEdit ? (
                      <button type="button" className={styles.open} aria-label={"요청 상세 " + row.id} aria-pressed={row.id === selected} disabled={busy} onClick={() => open(row.id)}>
                        <span className={styles.id} title={row.id}>{row.id}</span>
                      </button>
                    ) : <span className={styles.id} title={row.id}>{row.id}</span>}
                  </td>
                  <td>{row.assigned ? "배정됨" : "미배정"}</td>
                  <td><Pill kind={supportPills[row.status]}>{supportStatuses[row.status]}</Pill></td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
        <Card title="요청 상세" note={selected} label="요청 상세">
          {actionError && <p role="alert" className={styles.error}>{actionError}</p>}
          {!canEdit ? <Shielded>답변과 문의 내용은 처리 권한이 필요해요.</Shielded>
            : !selected ? <Note>요청함에서 요청을 골라 주세요.</Note>
            : loadError ? (
              <>
                <p role="alert" className={styles.error}>지원 요청을 불러오지 못했어요.</p>
                <div className={styles.row}>
                  <button type="button" className={styles.btn} onClick={() => { setLoadError(false); setRefresh((value) => value + 1); }}>다시 시도</button>
                </div>
              </>
            ) : !detail ? <p role="status" className={styles.note}>지원 요청을 불러오고 있어요.</p> : (
              <>
                <h4>문의 내용</h4>
                <p className={styles.note + " " + styles.message}>{detail.message}</p>
                <h4>담당자</h4>
                <p className={styles.note}>{detail.assignee ?? "미배정"}</p>
                <div className={styles.row}>
                  <button type="button" className={styles.btn} disabled={busy || detail.assignee === operatorId} onClick={() => void update({ action: "assign" })}>
                    {detail.assigned && detail.assignee !== operatorId ? "담당 넘겨받기" : "나에게 배정"}
                  </button>
                  <button type="button" className={styles.btn} disabled={busy || !detail.assigned} onClick={() => void update({ action: "unassign" })}>배정 해제</button>
                </div>
                <h4>처리 상태</h4>
                <div className={styles.row}>
                  <select aria-label="처리 상태" value={nextStatus} disabled={busy} onChange={(event) => setNextStatus(event.target.value as SupportStatus)}>
                    {Object.entries(supportStatuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </select>
                  <button type="button" className={styles.btn} disabled={busy || nextStatus === detail.status} onClick={() => void update({ action: "status", status: nextStatus })}>상태 저장</button>
                </div>
                <h4>답변</h4>
                {detail.replies.length
                  ? detail.replies.map((item, index) => <p className={styles.note + " " + styles.message} key={index}>{item}</p>)
                  : <Note>등록된 답변이 없어요.</Note>}
                <form onSubmit={(event) => {
                  event.preventDefault();
                  if (reply.trim()) void update({ action: "reply", reply: reply.trim() });
                }}>
                  <label className={styles.field} htmlFor="support-reply">새 답변</label>
                  <textarea id="support-reply" value={reply} disabled={busy} onChange={(event) => setReply(event.target.value)} maxLength={2000} required />
                  <div className={styles.row}><button className={styles.primary} disabled={busy || !reply.trim()}>답변 등록</button></div>
                </form>
              </>
            )}
        </Card>
      </Grid>
      <Grid>
        <Card title="처리 이력" note="답변 원문 제외" label="처리 이력">
          {!canEdit ? <Shielded>처리 이력은 처리 권한이 필요해요.</Shielded>
            : !detail ? <Note>요청을 고르면 처리 이력을 보여 드려요.</Note>
            : !detail.history.length ? <Note>처리 이력이 없어요.</Note>
            : [...detail.history].reverse().map((entry, index) => (
              <Pair key={index} name={historyActions[entry.action] + " · " + supportStatuses[entry.status]}>
                {(entry.actor ?? "고객") + " · " + localTime(entry.at) + " KST"}
              </Pair>
            ))}
        </Card>
      </Grid>
    </>
  );
}

const targets = { ai: "AI 생성", publish: "게시" };
type Target = keyof typeof targets;
type ControlBody = { target: Target; blocked: boolean; siteId: string | null; reason: string };
// 사유는 대상마다 따로 두어 다른 대상의 변경에 섞이지 않게 한다.
const noReasons: Record<Target, string> = { ai: "", publish: "" };
export type ControlChange = ControlBody & { before: boolean; userId: string; at: string };

export function controlLabel(change: ControlChange) {
  return targets[change.target] + (change.blocked ? " 중지" : " 재개") + " · " + (change.siteId ?? "전체 사이트");
}

function impact(target: Target, blocked: boolean) {
  if (target === "ai") {
    return blocked
      ? "새 AI 생성과 AI 수정을 거절하고, 대기 중인 AI 호출을 취소해요. 이미 시작한 모델 호출과 직접 편집은 계속할 수 있어요."
      : "새 AI 생성과 AI 수정을 다시 허용해요. 취소된 작업은 다시 요청해야 해요.";
  }
  return blocked
    ? "새 게시를 거절하고, 공개 전환을 기다리는 작업을 취소해요. 이미 공개된 페이지는 유지되며 내리기와 다시 열기는 계속할 수 있어요."
    : "새 게시를 다시 허용해요. 취소된 작업은 다시 요청해야 해요.";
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
      <p role="alert" className={styles.error}>조치 기록을 불러오지 못했어요.</p>
      <div className={styles.row}><button type="button" className={styles.btn} onClick={onRetry}>이력 다시 조회</button></div>
    </>
  );
  if (!changes) return <p role="status" className={styles.note}>조치 기록을 불러오고 있어요.</p>;
  if (!changes.length) return <Note>아직 실행한 조치가 없어요.</Note>;
  return changes.map((change, index) => (
    <Pair key={index} name={<>{controlLabel(change)}<br /><small className={styles.message}>{change.reason}</small></>}>
      {change.userId + " · " + localTime(change.at) + " KST"}
    </Pair>
  ));
}

function Setting({ blocked }: { blocked: boolean | undefined }) {
  if (blocked === undefined) return <Pill kind="off">조회 정보 없음</Pill>;
  return blocked ? <Pill kind="off">중지</Pill> : <Pill kind="ok">정상</Pill>;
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
  // 빈 문자열은 운영자가 선택한 전체 범위, null은 페이지 전환 후 선택 전이다.
  const [siteId, setSiteId] = useState<string | null>(selection?.siteId ?? "");
  const [lookup, setLookup] = useState("");
  const [open, setOpen] = useState<Target | null>(selection?.target ?? null);
  const [reasons, setReasons] = useState(noReasons);
  const [pending, setPending] = useState<{ key: string; body: ControlBody } | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [stale, setStale] = useState(false);
  const [busy, setBusy] = useState(false);
  const [historyVersion, setHistoryVersion] = useState(0);
  const submitting = useRef(false);
  const site = overview.sites.find((item) => item.siteId === siteId);
  const reason = open ? reasons[open] : "";
  const needsRetry = Boolean(pending && error);

  function reloadHistory() {
    setHistoryVersion((value) => value + 1);
  }

  async function reload(offset = overview.page?.offset ?? 0, selected = siteId) {
    // 설정이 바뀌면 중지와 재개가 뒤바뀌므로 확인 영역을 닫는다.
    setOpen(null);
    setStale(true);
    reloadHistory();
    try {
      const next = await adminRequest<Overview>(overviewPath(offset, selected ?? undefined));
      setOverview(next);
      setSiteId(selected);
      setStale(false);
    } catch (error) {
      if (isAccessError(error)) onAccessError();
      else if (error === 404 || error === 422)
        setError("해당 사이트를 찾지 못했어요. 사이트 ID를 확인해 주세요.");
    }
  }

  async function browse(offset: number, requested: string | null = null) {
    if (busy || pending) return;
    setBusy(true);
    setError("");
    setNotice("");
    setReasons(noReasons);
    setSiteId(null);
    try {
      await reload(offset, requested);
    } finally {
      setBusy(false);
    }
  }

  async function refresh() {
    setBusy(true);
    setError("");
    try { await reload(); } finally { setBusy(false); }
  }

  async function apply(request: { key: string; body: ControlBody }) {
    if (!canEdit || submitting.current) return;
    submitting.current = true;
    setPending(request);
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const change = await post<ControlChange>("controls", request.body, request.key);
      setPending(null);
      setReasons(noReasons);
      setNotice(change.before === change.blocked
        ? `이미 ${change.blocked ? "중지된" : "재개된"} 상태라 바뀐 내용이 없어요. 입력한 사유는 이력에 남지 않았어요.`
        : "작업 제어를 적용했어요.");
      await reload();
    } catch (error) {
      if (isAccessError(error)) {
        setPending(null);
        onAccessError();
      } else if (error === 409) {
        setPending(null);
        setError("변경이 충돌했어요. 최신 설정을 확인한 뒤 다시 시도해 주세요.");
        await reload();
      } else {
        setError("적용 결과를 확인하지 못했어요. 같은 요청으로 다시 시도할 수 있어요.");
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  return (
    <>
      <Top title="작업 제어" note={localTime(overview.asOf) + " 조회 · KST"} disabled={busy || Boolean(pending)} onRefresh={() => void refresh()}>
        <select aria-label="적용 범위" value={siteId ?? "none"} disabled={Boolean(pending) || busy} onChange={(event) => {
          setSiteId(event.target.value);
          setError("");
          setNotice("");
          setLookup("");
          setReasons(noReasons);
          setOpen(null);
        }}>
          {siteId === null && <option value="none" disabled>적용 범위를 선택해 주세요</option>}
          <option value="">전체 사이트</option>
          {siteId && !site && <option value={siteId}>{siteId} (조회 정보 없음)</option>}
          {overview.sites.map((item) => (
            <option value={item.siteId} key={item.siteId}>{item.siteId}
              {item.siteBlocked?.ai ? " · AI 중지" : ""}{item.siteBlocked?.publish ? " · 게시 중지" : ""}
            </option>
          ))}
        </select>
      </Top>
      {overview.page &&
        <div className={styles.sitePicker}>
          <SitePager page={overview.page} busy={busy || !!pending} move={(offset) => {
            setLookup("");
            void browse(offset);
          }} />
          <form aria-label="사이트 찾기" onSubmit={(event) => {
            event.preventDefault();
            if (lookup.trim()) void browse(0, lookup.trim());
          }}>
            <input aria-label="사이트 ID" placeholder="사이트 ID 전체 입력" type="search" value={lookup}
              disabled={busy || !!pending} maxLength={40} autoComplete="off" required
              onChange={(event) => setLookup(event.target.value)} />
            <button type="submit" className={styles.btn} disabled={!lookup.trim() || busy || !!pending}>찾기</button>
          </form>
        </div>}
      {!canEdit && <Shielded>조회 전용 · 운영 조치와 변경이 제한돼요.</Shielded>}
      {error && <p role="alert" className={styles.error}>{error}</p>}
      {notice && <p role="status" className={styles.notice}>{notice}</p>}
      {stale && (
        <>
          <p role="status" className={styles.notice}>{busy ? "최신 설정을 확인하고 있어요." : "최신 설정을 확인해야 변경할 수 있어요."}</p>
          <div className={styles.row}><button type="button" className={styles.btn} disabled={busy} onClick={() => void refresh()}>설정 다시 조회</button></div>
        </>
      )}
      <Grid columns="11">
        {(Object.keys(targets) as Target[]).map((target) => {
          const blocked = siteId === "" ? overview.blocked[target] : site?.siteBlocked?.[target];
          const action = blocked ? "재개" : "중지";
          return (
            <Card key={target} title={targets[target]} label={targets[target]}
              note={siteId === null ? "적용 범위를 선택해 주세요." : (siteId || "전체 범위") + " · 현재 공개본 유지"}>
              <Pair name="요청 처리"><Setting blocked={siteId ? site?.blocked[target] : blocked} /></Pair>
              {siteId && (
                <>
                  <Pair name="사이트 자체 설정"><Setting blocked={blocked} /></Pair>
                  <Pair name="전체 설정"><Setting blocked={overview.blocked[target]} /></Pair>
                  <Pair name="실제 적용"><Setting blocked={site?.blocked[target]} /></Pair>
                </>
              )}
              {siteId && !site && <Note>이 사이트의 제어 정보를 확인할 수 없어요.</Note>}
              {canEdit && blocked !== undefined && (open !== target ? (
                <div className={styles.row}>
                  <button type="button" className={blocked ? styles.primary : styles.btn} aria-label={targets[target] + " " + action} disabled={stale || busy || Boolean(pending)} onClick={() => {
                    setError("");
                    setNotice("");
                    setOpen(target);
                  }}>{action}</button>
                </div>
              ) : (
                <form aria-label={targets[target] + " " + action + " 확인"} onSubmit={(event) => {
                  event.preventDefault();
                  if (pending) return void apply(pending);
                  if (stale || busy || !reason.trim() || siteId === null || (siteId && !site)) return;
                  void apply({
                    key: crypto.randomUUID(),
                    body: { target, blocked: !blocked, siteId: siteId || null, reason: reason.trim() },
                  });
                }}>
                  <label className={styles.field} htmlFor="control-reason">변경 사유</label>
                  <textarea id="control-reason" autoFocus value={reason} disabled={busy || Boolean(pending)} onChange={(event) => setReasons({ ...reasons, [target]: event.target.value })} required maxLength={500} />
                  {site && blocked && overview.blocked[target]
                    ? <Note>이 사이트의 자체 설정을 재개해요. 전체 중지는 계속 적용돼요.</Note>
                    : <Note>{impact(target, !blocked)}</Note>}
                  {blocked && !site && <Note>사이트 자체 중지는 계속 적용돼요.</Note>}
                  <div className={styles.row}>
                    <button className={styles.primary} disabled={stale || busy || !reason.trim()}>
                      {needsRetry ? "같은 요청 다시 시도" : "확인 · " + action}
                    </button>
                    <button type="button" className={styles.btn} disabled={busy || Boolean(pending)} onClick={() => {
                      setReasons({ ...reasons, [target]: "" });
                      setOpen(null);
                    }}>취소</button>
                  </div>
                </form>
              ))}
            </Card>
          );
        })}
      </Grid>
      <Grid>
        <Card title="조치 기록" note="최근 20건" label="조치 기록">
          <ControlHistory key={historyVersion} onRetry={reloadHistory} onAccessError={onAccessError} />
        </Card>
      </Grid>
    </>
  );
}
