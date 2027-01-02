import { useEffect, useRef, useState } from "react";
import { control } from "../api";
import { PhotoRestoreError } from "../held-photos";
import { adminRequest, isAccessError, localTime, post, shortTime } from "./operations";
import styles from "./page.module.css";
import { Card, Grid, More, NoData, Note, Pair, Pill, Shielded, Table, Top, type PillKind } from "./ui";

export const returnTabKey = "grigo-admin-tab";

export const incidentStatuses = {
  checking: "확인 중",
  confirmed: "장애 확인",
  awaiting_approval: "승인 대기",
  restoring: "복구 중",
  manual: "수동 조치 필요",
  closed: "종료",
};
const statusPills: Record<keyof typeof incidentStatuses, PillKind> = {
  checking: "run",
  confirmed: "bad",
  awaiting_approval: "wait",
  restoring: "run",
  manual: "wait",
  closed: "off",
};
// 비교 결과는 종료하면 reason에서 사라지므로 이벤트에서 읽는다.
const comparisons: Partial<Record<keyof typeof eventLabels, string>> = {
  shared_failure: "함께 실패",
  no_comparison: "없음",
  awaiting_approval: "정상",
  no_good_version: "정상",
};
const blockedReasons: Record<string, string> = {
  SHARED_FAILURE: "공용 경로나 다른 사이트에도 문제가 있어 복원할 수 없어요.",
  NO_COMPARISON: "비교할 정상 사이트가 없어 공용 장애인지 알 수 없어요.",
  NO_GOOD_VERSION: "브라우저 확인을 통과한 이전 버전이 없어요.",
  RESTORE_FAILED: "복원 결과가 정상으로 확인되지 않았어요. 자동으로 다시 복원하지 않아요.",
  SWITCH_INTERRUPTED: "복원 중 주소 전환이 멈췄어요. 서버 담당자가 공개 주소를 확인하고 복구해야 해요.",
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
  status: keyof typeof incidentStatuses;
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
export type Feed = { asOf: string; mfaUntil: string | null; checkedAt: string | null; uncheckedSites: number; incidents: Incident[] };

const mfaMessage = "최근 5분 안에 인증 앱으로 확인해야 복원할 수 있어요.";

function MfaLink({ className }: { className?: string }) {
  return (
    <a className={className} href={control() + "/v1/admin/cognito/start"} onClick={() => {
      try {
        sessionStorage.setItem(returnTabKey, "장애 관리");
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

export function isOpen(incident: Incident) {
  return incident.status !== "closed";
}

// 점검기가 최근에 작동했는지. 기기 시계가 틀려도 맞게 판단하도록 서버 시각과 비교한다.
function checkerRuns({ asOf, checkedAt }: Feed) {
  return checkedAt !== null && Date.parse(asOf) - Date.parse(checkedAt) <= 5 * 60_000;
}

// 모든 사이트를 점검할 수 있으면 null
export function checkerPill(feed: Feed) {
  if (!feed.checkedAt) return <Pill kind="off">점검 기록 없음</Pill>;
  if (!checkerRuns(feed)) return <Pill kind="off">점검 중단</Pill>;
  return feed.uncheckedSites ? <Pill kind="off">{feed.uncheckedSites}곳 점검 못 함</Pill> : null;
}

function Release({ releaseId, generation }: { releaseId: string; generation: number }) {
  return <><span className={styles.id} title={releaseId}>{releaseId}</span> · 세대 {generation}</>;
}

function IncidentPill({ incident }: { incident: Incident }) {
  return incident.reason === "RECOVERED"
    ? <Pill kind="ok">복구 완료</Pill>
    : <Pill kind={statusPills[incident.status]}>{incidentStatuses[incident.status]}</Pill>;
}

// 먼저 볼 장애: 승인 대기, 수동 조치, 그 밖의 진행 중, 종료 순서
function urgency({ status }: Incident) {
  return status === "awaiting_approval" ? 0 : status === "manual" ? 1 : status === "closed" ? 3 : 2;
}

function lastEventAt(incident: Incident) {
  return Date.parse(incident.events.at(-1)?.at ?? incident.openedAt);
}

export function Incidents({
  canEdit, onAccessError, onOpenCount,
}: {
  canEdit: boolean;
  onAccessError: () => void;
  // null이면 조회 실패
  onOpenCount: (count: number | null) => void;
}) {
  const [feed, setFeed] = useState<Feed | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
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
        onOpenCount(null);
      }
      timer = setTimeout(() => void load(true), 15_000);
    }
    void load(false);
    return () => {
      request.abort();
      clearTimeout(timer);
    };
  }, [pending, refresh, onAccessError, onOpenCount]);

  useEffect(() => {
    if (feed) onOpenCount(feed.incidents.filter(isOpen).length);
  }, [feed, onOpenCount]);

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
      // 응답을 놓친 승인을 다시 보내면 새로 복원하지 않고 지금 상태만 돌아온다.
      setNotice(result.status === "restoring"
        ? "복원을 승인했어요. 게시한 뒤 같은 주소를 다시 확인해요."
        : "이미 처리된 승인이라 새로 복원하지 않았어요. 현재 상태를 확인해 주세요.");
    } catch (error) {
      if (isAccessError(error)) {
        setPending(null);
        onAccessError();
      } else if (error instanceof PhotoRestoreError) {
        setPending(null);
        setError(error.message);
      } else if (error === 428) {
        setFeed((current) => current && { ...current, mfaUntil: null });
        setPending(null);
        setError(mfaMessage);
      } else if (error === 409) {
        setPending(null);
        setError("사이트 상태가 바뀌어 복원하지 않았어요. 최신 상태를 불러와요.");
      } else if (error === 503) {
        setError("게시가 중지되어 복원할 수 없어요. 작업 제어에서 게시 설정을 확인해 주세요.");
      } else {
        setRetryable(true);
        setError("승인 결과를 확인하지 못했어요. 같은 요청으로 다시 시도할 수 있어요.");
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  const readOnly = !canEdit && <Shielded>조회 전용 · 운영 조치와 변경이 제한돼요.</Shielded>;
  if (!feed) return (
    <>
      <Top title="장애 관리" note="KST 기준" onRefresh={reload} />
      {readOnly}
      {loadError ? (
        <>
          <p role="alert" className={styles.error}>장애 기록을 불러오지 못했어요.</p>
          <div className={styles.row}><button type="button" className={styles.btn} onClick={reload}>다시 시도</button></div>
        </>
      ) : <p role="status" className={styles.notice}>장애 기록을 불러오고 있어요.</p>}
    </>
  );

  const { asOf, mfaUntil, checkedAt } = feed;
  const checker = checkerPill(feed);
  const unknown = loadError ? <Pill kind="bad">조회 실패</Pill> : checker;
  // 기기 시계가 틀려도 맞게 판단하도록 서버 시각과 비교한다.
  const mfaValid = mfaUntil !== null && Date.parse(mfaUntil) > Date.parse(asOf);
  const incidents = [...feed.incidents].sort((a, b) => lastEventAt(b) - lastEventAt(a));
  const open = incidents.filter(isOpen);
  const waiting = open.filter((item) => item.status === "awaiting_approval").length;
  const urgent = [...incidents].sort((a, b) => urgency(a) - urgency(b))[0];
  const incident = incidents.find((item) => item.id === selectedId) ?? urgent;
  const reasons = incident?.events.findLast((event) => event.reasons?.length)?.reasons;
  const compared = incident?.events.findLast((event) => comparisons[event.kind]);
  const { siteId, target } = incident ?? {};

  return (
    <>
      <Top
        title="장애 관리"
        note={"마지막 조회 " + localTime(asOf, "medium") + " KST"}
        state={(
          <span role="status">
            {(open.length > 0 || !unknown) && <Pill kind={!open.length ? "ok" : statusPills[urgent.status]}>진행 중 {open.length}건{waiting > 0 && " · 승인 대기 " + waiting + "건"}</Pill>}
            {" "}{unknown}
          </span>
        )}
        disabled={Boolean(pending)}
        onRefresh={reload}
      />
      {readOnly}
      {loadError && <p role="status" className={styles.error}>최신 상태를 불러오지 못했어요. 아래 내용은 이전 정보일 수 있어요.</p>}
      {checker && (
        <p className={styles.notice}>
          {checkerRuns(feed)
            ? "사이트 " + feed.uncheckedSites + "곳을 점검하지 못해 정상인지 알 수 없어요. 점검기가 계속 다시 확인해요."
            : "점검기가 실행 중인지 확인되지 않아 공개 사이트가 정상인지 알 수 없어요."
              + (checkedAt ? " 마지막 작동 시각은 " + localTime(checkedAt) + " KST예요." : "")}
        </p>
      )}
      {notice && <p role="status" className={styles.notice}>{notice}</p>}
      {error && !pending && (
        <div role="alert" className={styles.error} ref={alert} tabIndex={-1}>
          <p>{error}</p>
          {error === mfaMessage && <MfaLink />}
        </div>
      )}
      <Grid columns="11">
        {!incident ? (
          <Card title="공개 사이트" note="게시 후 점검">
            <Pair name="현재 상태">{unknown ?? <Pill kind="ok">감지된 장애 없음</Pill>}</Pair>
            <Note>게시한 직후에 확인하고, 통과한 페이지는 다시 점검하지 않아요.</Note>
          </Card>
        ) : (
          <Card
            title={siteId + " · 게시 후 오류"}
            label="선택한 장애"
            note={reasons?.map((reason) => failureReasons[reason] ?? reason).join(", ")}
          >
            <Pair name="현재 상태"><IncidentPill incident={incident} /></Pair>
            <Pair name="실패 공개본"><Release {...incident} /></Pair>
            <Pair name="검증된 복원 대상">{target ? <Release {...target} /> : "없음"}</Pair>
            <Pair name="비교 사이트">{compared ? comparisons[compared.kind] : "확인 전"}</Pair>
            {incident.reason && blockedReasons[incident.reason] && <Note>{blockedReasons[incident.reason]}</Note>}
            {incident.reason === "RECOVERED" && incident.recoveredAt && (
              <div className={styles.row}><Pill kind="ok">복구 완료 · {duration(incident.openedAt, incident.recoveredAt)}</Pill></div>
            )}
            {incident.status === "awaiting_approval" && target && (
              <>
                <Note>게시 세대·내용·공개 상태가 바뀌면 승인을 막아요.</Note>
                {canEdit && !pending && (
                  <div className={styles.row}>
                    <button type="button" className={styles.primary} aria-label={siteId + " 복원 검토"} onClick={() => {
                      setError("");
                      setNotice("");
                      setRetryable(false);
                      setSelectedId(incident.id);
                      setPending({ id: incident.id, version: incident.version, key: crypto.randomUUID() });
                    }}>복원 검토</button>
                  </div>
                )}
                {canEdit && pending && (
                  <section className={styles.detail} aria-label={siteId + " 복원 확인"}>
                    <h4>세대 {incident.generation} → 세대 {target.generation}</h4>
                    <Note>세대 {target.generation}의 내용을 새 세대로 게시해요. 창업자의 초안과 다른 사이트는 그대로 유지돼요. 게시한 뒤 같은 주소를 다시 확인해요.</Note>
                    {error && <p role="alert" className={styles.error}>{error}</p>}
                    {!mfaValid && <Note>{mfaMessage}</Note>}
                    <div className={styles.row}>
                      {mfaValid ? (
                        <button type="button" className={styles.primary} aria-label={siteId + (retryable ? " 같은 요청 다시 시도" : " 복원 승인")} disabled={busy} onClick={() => void approve()}>
                          {retryable ? "같은 요청 다시 시도" : "복원 승인"}
                        </button>
                      ) : <MfaLink className={styles.primary} />}
                      <button type="button" className={styles.btn} aria-label={siteId + " 복원 " + (retryable ? "확인 닫기" : "취소")} disabled={busy} onClick={() => {
                        setError("");
                        setPending(null);
                      }}>{retryable ? "닫기" : "취소"}</button>
                    </div>
                  </section>
                )}
              </>
            )}
          </Card>
        )}
        <Card title="장애 타임라인" note="종료 후 90일 보관 · KST" label="장애 타임라인">
          {!incident ? <Note>표시할 장애 기록이 없어요.</Note> : incident.events.map((event, index) => (
            <Pair key={index} name={<time dateTime={event.at}>{localTime(event.at, "medium")}</time>}>
              {eventLabels[event.kind]}
              <br />
              <small>
                {[
                  "세대 " + event.generation,
                  ...(event.reasons ?? []).map((reason) => failureReasons[reason] ?? reason),
                  ...(event.actor ? ["운영자 " + event.actor] : []),
                ].join(" · ")}
              </small>
            </Pair>
          ))}
          <More summary="AWS 이벤트와 검사 결과"><Pair name="AWS 이벤트"><NoData /></Pair></More>
        </Card>
      </Grid>
      <Grid>
        <Card title="장애 이력" note="최근 점검">
          {!incidents.length ? <Note>감지된 장애 이력이 없어요.</Note> : (
            <Table label="장애 이력" columns={["사이트", "발생", "결과", "정상화"]}>
              {incidents.map((item) => (
                <tr key={item.id} aria-selected={item.id === incident.id}>
                  <td>
                    <button type="button" className={styles.open} aria-label={item.siteId + " 장애 보기"} aria-pressed={item.id === incident.id} disabled={Boolean(pending)} onClick={() => setSelectedId(item.id)}>
                      <span className={styles.id} title={item.siteId}>{item.siteId}</span>
                    </button>
                  </td>
                  <td>{shortTime(item.openedAt)}</td>
                  <td><IncidentPill incident={item} /></td>
                  <td>{item.recoveredAt ? duration(item.openedAt, item.recoveredAt) : "–"}</td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
      </Grid>
    </>
  );
}
