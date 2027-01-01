import { useEffect, useRef, useState } from "react";
import { control } from "../api";
import { adminRequest, isAccessError, localTime, post } from "./operations";
import styles from "./page.module.css";

export const returnTabKey = "grigo-admin-tab";

const statuses = {
  checking: "확인 중",
  confirmed: "장애 확인",
  awaiting_approval: "승인 대기",
  restoring: "복구 중",
  manual: "수동 조치 필요",
  closed: "종료",
};
const blockedReasons: Record<string, string> = {
  SHARED_FAILURE: "공용 경로나 다른 사이트에도 문제가 있어 복원할 수 없습니다.",
  NO_COMPARISON: "비교할 정상 사이트가 없어 공용 장애인지 알 수 없습니다.",
  NO_GOOD_VERSION: "브라우저 확인을 통과한 이전 버전이 없습니다.",
  RESTORE_FAILED: "복원 결과가 정상으로 확인되지 않았습니다. 자동으로 다시 복원하지 않습니다.",
  SWITCH_INTERRUPTED: "복원 중 주소 전환이 멈췄습니다. 서버 담당자가 공개 주소를 확인하고 복구해야 합니다.",
};
const eventLabels = {
  check_failed: "공개 페이지 확인 실패",
  check_passed: "공개 페이지 확인 통과",
  checker_error: "확인 도구 오류, 사이트 장애로 보지 않음",
  shared_failure: "비교 사이트도 확인 실패",
  no_comparison: "비교할 사이트 없음",
  awaiting_approval: "복원 승인 요청",
  no_good_version: "복원할 버전 없음",
  restore_approved: "복원 승인",
  restore_published: "복원 버전 게시",
  restore_failed: "복원 실패",
  switch_interrupted: "주소 전환 중단, 담당자 확인 필요",
  version_changed: "다른 버전이 게시되어 종료",
  unpublished: "게시를 내려 종료",
  recovered: "정상 복구 확인",
};
const failureReasons: Record<string, string> = {
  PAGE_UNAVAILABLE: "페이지가 열리지 않음",
  WRONG_VERSION: "게시한 버전과 다른 페이지가 표시됨",
  BLOCK_MISSING: "페이지 일부가 표시되지 않음",
  CTA_BROKEN: "주요 버튼이 동작하지 않음",
};

type Incident = {
  id: string;
  siteId: string;
  generation: number;
  releaseId: string;
  status: keyof typeof statuses;
  reason: string | null;
  target: { generation: number; releaseId: string } | null;
  version: number;
  openedAt: string;
  recoveredAt: string | null;
  events: {
    kind: keyof typeof eventLabels;
    at: string;
    actor: string | null;
    generation: number;
    reasons: string[] | null;
  }[];
};
type Feed = { asOf: string; mfaUntil: string | null; incidents: Incident[] };

const mfaMessage = "최근 5분 안에 인증 앱으로 확인해야 복원할 수 있습니다.";

function MfaLink() {
  return (
    <a href={control() + "/v1/admin/cognito/start"} onClick={() => {
      try {
        sessionStorage.setItem(returnTabKey, "장애");
      } catch {
        // 저장소를 쓸 수 없으면 로그인 후 현황 탭이 열린다.
      }
    }}>인증 앱으로 다시 확인</a>
  );
}

function duration(from: string, to: string) {
  const seconds = Math.max(0, Math.round((Date.parse(to) - Date.parse(from)) / 1000));
  const minutes = Math.floor(seconds / 60);
  return (minutes ? minutes + "분 " : "") + (seconds % 60) + "초";
}

export function Incidents({ canEdit, onAccessError }: { canEdit: boolean; onAccessError: () => void }) {
  const [feed, setFeed] = useState<Feed | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [pending, setPending] = useState<{ id: string; version: number; key: string } | null>(null);
  const [retryable, setRetryable] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  const alert = useRef<HTMLDivElement>(null);

  // 승인 확인이 열려 있으면 조회를 멈추고, 닫히면 바로 최신 상태를 불러온다.
  useEffect(() => {
    if (pending) return;
    const request = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load(background: boolean) {
      try {
        const result = await adminRequest<Feed>("incidents", {
          signal: request.signal,
          ...(background ? { headers: { "X-GRIGO-Background": "1" } } : {}),
        });
        if (request.signal.aborted) return;
        setFeed(result);
        setLoadError(false);
      } catch (error) {
        if (request.signal.aborted) return;
        if (isAccessError(error)) return onAccessError();
        setLoadError(true);
      }
      timer = setTimeout(() => void load(true), 15_000);
    }
    void load(false);
    return () => {
      request.abort();
      clearTimeout(timer);
    };
  }, [pending, refresh, onAccessError]);

  // 확인 영역이 닫히면 초점이 사라지므로 오류 안내로 옮긴다.
  useEffect(() => {
    if (error && !pending) alert.current?.focus();
  }, [error, pending]);

  function reload() {
    setLoadError(false);
    setRefresh((value) => value + 1);
  }

  async function approve() {
    if (!canEdit || !pending || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    setRetryable(false);
    try {
      const result = await post<Incident>(
        "incidents/" + encodeURIComponent(pending.id) + "/restore",
        { version: pending.version },
        pending.key,
      );
      setFeed((current) => current && {
        ...current,
        incidents: current.incidents.map((item) => item.id === result.id ? result : item),
      });
      setPending(null);
      setNotice("복원을 승인했습니다. 게시한 뒤 같은 주소를 다시 확인합니다.");
    } catch (error) {
      if (isAccessError(error)) {
        setPending(null);
        onAccessError();
      } else if (error === 428) {
        setFeed((current) => current && { ...current, mfaUntil: null });
        setPending(null);
        setError(mfaMessage);
      } else if (error === 409) {
        setPending(null);
        setError("사이트 상태가 바뀌어 복원하지 않았습니다. 최신 상태를 불러옵니다.");
      } else if (error === 503) {
        setError("게시가 중지되어 복원할 수 없습니다. 작업 제어에서 게시 설정을 확인해 주세요.");
      } else {
        setRetryable(true);
        setError("승인 결과를 확인하지 못했습니다. 같은 요청으로 다시 시도할 수 있습니다.");
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  if (!feed) return loadError ? (
    <>
      <p role="alert">장애 기록을 불러오지 못했습니다.</p>
      <button onClick={reload}>다시 시도</button>
    </>
  ) : <p role="status">장애 기록을 불러오는 중입니다.</p>;

  const { asOf, mfaUntil, incidents } = feed;
  // 기기 시계가 틀려도 맞게 판단하도록 서버 시각과 비교한다.
  const mfaValid = mfaUntil !== null && Date.parse(mfaUntil) > Date.parse(asOf);
  // 같은 시각이면 나중에 기록된 이벤트가 위로 온다.
  const timeline = incidents
    .flatMap((incident) => incident.events.map((event, index) => ({ incident, event, index })).reverse())
    .sort((a, b) => Date.parse(b.event.at) - Date.parse(a.event.at));

  return (
    <>
      <p role="status">
        승인 대기 {incidents.filter((item) => item.status === "awaiting_approval").length}건 · 진행 중 {incidents.filter((item) => item.status !== "closed").length}건
      </p>
      <div className={styles.actions}>
        <span>마지막 조회 {localTime(asOf, "medium")} KST</span>
        <button disabled={Boolean(pending)} onClick={reload}>새로고침</button>
      </div>
      {loadError && <p role="status">최신 상태를 불러오지 못했습니다. 아래 내용은 이전 정보일 수 있습니다.</p>}
      {notice && <p role="status">{notice}</p>}
      {error && !pending && (
        <div role="alert" ref={alert} tabIndex={-1}>
          <p>{error}</p>
          {error === mfaMessage && <MfaLink />}
        </div>
      )}
      {!timeline.length ? <p>감지된 장애가 없습니다.</p> : (
        <ol className={styles.tasks} aria-label="장애 기록">
          {timeline.map(({ incident, event, index }) => {
            const { siteId, target } = incident;
            const latest = index === incident.events.length - 1;
            const approval = incident.status === "awaiting_approval" && target
              && index === incident.events.map((item) => item.kind).lastIndexOf("awaiting_approval");
            return (
              <li key={incident.id + ":" + index}>
                <time dateTime={event.at}>{localTime(event.at, "medium")} KST</time>
                <strong>{eventLabels[event.kind]}</strong>
                <span>{siteId} · 버전 {event.generation}</span>
                {Boolean(event.reasons?.length) && (
                  <span>실패 이유 · {event.reasons?.map((reason) => failureReasons[reason] ?? reason).join(", ")}</span>
                )}
                {event.actor && <span>운영자 · {event.actor}</span>}
                {event.kind === "recovered" && incident.recoveredAt && (
                  <span>복구까지 {duration(incident.openedAt, incident.recoveredAt)}</span>
                )}
                {latest && incident.status !== "closed" && (
                  <>
                    <span>현재 상태 · {statuses[incident.status]}</span>
                    {incident.reason && blockedReasons[incident.reason] && <span>{blockedReasons[incident.reason]}</span>}
                  </>
                )}
                {approval && (
                  <>
                    <span>장애 버전 {incident.generation} · {incident.releaseId}</span>
                    <span>복원할 버전 {target.generation} · {target.releaseId}</span>
                    {canEdit && pending?.id !== incident.id && (
                      <button aria-label={siteId + " 복원 검토"} disabled={Boolean(pending)} onClick={() => {
                        setError("");
                        setNotice("");
                        setRetryable(false);
                        setPending({ id: incident.id, version: incident.version, key: crypto.randomUUID() });
                      }}>복원 검토</button>
                    )}
                    {canEdit && pending?.id === incident.id && (
                      <section className={styles.panel} aria-label={siteId + " 복원 확인"}>
                        <h3>복원 확인</h3>
                        <p>사이트 · {siteId}</p>
                        <p>버전 {incident.generation} → 버전 {target.generation}</p>
                        <p>버전 {target.generation}의 내용으로 새 버전을 게시합니다. 창업자의 초안과 다른 사이트는 그대로 유지됩니다. 게시한 뒤 같은 주소를 다시 확인합니다.</p>
                        {error && <p role="alert">{error}</p>}
                        {!mfaValid && <p>{mfaMessage}</p>}
                        <div className={styles.actions}>
                          <button aria-label={siteId + " 복원 " + (retryable ? "확인 닫기" : "취소")} disabled={busy} onClick={() => {
                            setError("");
                            setPending(null);
                          }}>{retryable ? "닫기" : "취소"}</button>
                          {mfaValid ? (
                            <button aria-label={siteId + (retryable ? " 같은 요청 다시 시도" : " 복원 승인")} disabled={busy} onClick={() => void approve()}>
                              {retryable ? "같은 요청 다시 시도" : "복원 승인"}
                            </button>
                          ) : <MfaLink />}
                        </div>
                      </section>
                    )}
                  </>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </>
  );
}
