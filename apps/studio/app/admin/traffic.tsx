import { useEffect, useState } from "react";
import { adminRequest, isAccessError, localTime, shortTime } from "./operations";
import styles from "./page.module.css";
import { Card, Grid, Kpi, LookupFailed, NoData, Note, Pair, Pill, Table, type PillKind } from "./ui";
import { count, isBefore } from "./usage";

const services = { control: "관리 API", public: "공개 API", login: "로그인", admin: "운영자 API" };
const states = {
  off: ["off", "수집 꺼짐"], waiting: ["run", "집계 중"], ok: ["ok", "정상 수집"], delayed: ["wait", "반영 지연"],
  failed: ["bad", "수집 확인 실패"], stale: ["bad", "갱신 실패"], unavailable: ["bad", "조회 불가"],
} as const satisfies Record<string, readonly [PillKind, string]>;
export type Traffic = {
  start: string;
  end: string;
  status: keyof typeof states;
  // 모은 적이 없으면 null
  since: string | null;
  // 마지막으로 조회에 성공한 시각
  updatedAt: string | null;
  // 이 시각까지 모은 값이 들어 있다.
  collectedAt: string | null;
  covered: { start: string; end: string } | null;
  missingMinutes: number;
  // null은 모은 구간이 하나도 없다는 뜻이다. 0건과 다르다.
  landing: number | null;
  days: { date: string; landing: number | null; missingMinutes: number }[];
  services: { service: keyof typeof services; requests: number | null }[];
};
// undefined는 불러오는 중, null은 조회 실패
type Found = Traffic | null | undefined;

// 이 조회가 늦거나 실패해도 화면의 다른 값은 그대로 보이도록 따로 불러온다.
// live는 열어 두는 동안 계속 갱신한다. 기간 화면은 자정에 다른 값과 날짜가 어긋나므로 쓰지 않는다.
export function useTraffic(query: string | null, onAccessError: () => void, live = false) {
  const [found, setFound] = useState<Found>();
  useEffect(() => {
    setFound(undefined);
    if (!query) return;
    const request = new AbortController();
    const load = (background = false) => void adminRequest<Traffic>("traffic?" + query, {
      signal: request.signal,
      ...(background ? { headers: { "X-GRIGO-Background": "1" } } : {}),
    }).then((result) => {
      if (!request.signal.aborted) setFound(result);
    }).catch((error) => {
      if (request.signal.aborted) return;
      if (isAccessError(error)) onAccessError();
      else setFound(null);
    });
    load();
    const timer = live ? window.setInterval(() => load(true), 5 * 60_000) : undefined;
    return () => { window.clearInterval(timer); request.abort(); };
  }, [query, onAccessError, live]);
  return found;
}

const duration = (minutes: number) => {
  const hours = Math.floor(minutes / 60);
  return [hours && count(hours) + "시간", minutes % 60 && minutes % 60 + "분"].filter(Boolean).join(" ") || "0분";
};

function State({ found }: { found: Found }) {
  if (found === undefined) return <Pill kind="run">불러오는 중</Pill>;
  if (!found) return <LookupFailed />;
  const { status, since, end, missingMinutes } = found;
  if (status === "waiting" && (since === null || !isBefore(since, end))) return <NoData />;
  const [kind, label] = states[status];
  return <><Pill kind={kind}>{label}</Pill>{missingMinutes > 0 && <Pill kind="wait">데이터 누락</Pill>}</>;
}

function Notices({ found }: { found: Found }) {
  if (!found) return null;
  const { status, updatedAt, collectedAt, covered, missingMinutes, start } = found;
  return (
    <>
      {status === "off" && <Note>서버에서 방문과 요청 집계를 꺼 두었어요.</Note>}
      {status === "unavailable" && <Note>집계한 값을 가져오지 못했어요. 0건이라는 뜻은 아니에요.</Note>}
      {status === "stale" && updatedAt && <Note>새 값을 가져오지 못해 {localTime(updatedAt)} KST에 조회한 값을 보여 드려요.</Note>}
      {status === "failed" && <Note>서버가 집계를 보내고 있는지 확인이 필요해요.</Note>}
      {collectedAt && <Note>{localTime(collectedAt)} KST까지 모은 값이에요. 서버에서 5분마다 새로 모아요.</Note>}
      {covered && isBefore(start, covered.start) && <Note>{localTime(covered.start)} KST부터의 값이에요. 그 전은 수치에 없어요.</Note>}
      {missingMinutes > 0 && <Note>{duration(missingMinutes)} 동안의 값은 모으지 못해 수치에 없어요. 실제는 더 많을 수 있어요.</Note>}
    </>
  );
}

const known = (found: Found, value?: number | null) => found && value !== undefined ? value : null;

export function LandingKpi({ found }: { found: Found }) {
  const landing = known(found, found?.landing);
  return (
    <Kpi icon="home" label="랜딩 조회" value={landing === null ? null : count(landing)} unit="회"
      sub={<><State found={found} />{found?.collectedAt && <span>{shortTime(found.collectedAt)}까지</span>}</>} />
  );
}

export function LandingCard({ found }: { found: Found }) {
  return (
    <Card title="랜딩 조회" note="날짜별 · KST 기준">
      {found?.days.length ? (
        <Table label="날짜별 랜딩 조회" columns={["날짜", "조회", "데이터 누락"]}>
          {found.days.map((day) => (
            <tr key={day.date}>
              <td>{day.date}</td>
              <td>{day.landing === null ? "모름" : count(day.landing)}</td>
              <td>{day.missingMinutes ? duration(day.missingMinutes) : "없음"}</td>
            </tr>
          ))}
        </Table>
      ) : <div className={styles.empty}><State found={found} /><p>보여 드릴 날짜별 조회 수가 없어요.</p></div>}
      <Notices found={found} />
    </Card>
  );
}

export function ApiRequests({ onAccessError }: { onAccessError: () => void }) {
  const found = useTraffic("period=today", onAccessError, true);
  const counts = found?.services.map(({ requests }) => requests).filter((requests) => requests !== null) ?? [];
  return (
    <Grid columns="11">
      <Card title="API 요청" note="오늘 서버에 도달한 요청 · 실패한 요청 포함">
        <Pair name="오늘 합계">{counts.length ? count(counts.reduce((sum, value) => sum + value, 0)) + "건" : "–"}</Pair>
        <Pair name="수집 상태"><State found={found} /></Pair>
        <Notices found={found} />
      </Card>
      <Card title="서비스별 요청" note="오늘 · KST 기준">
        {(Object.keys(services) as (keyof typeof services)[]).map((service) => {
          const requests = known(found, found?.services.find((row) => row.service === service)?.requests);
          return <Pair key={service} name={services[service] + " 요청"}>{requests === null ? "–" : count(requests) + "건"}</Pair>;
        })}
      </Card>
    </Grid>
  );
}
