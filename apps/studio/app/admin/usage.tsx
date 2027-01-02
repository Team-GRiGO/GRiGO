import { useEffect, useState, type ReactNode } from "react";
import { adminRequest, isAccessError, kstDay, localTime, shortTime } from "./operations";
import styles from "./page.module.css";
import { Card, Grid, Kpi, LookupFailed, NoData, Note, Pair, Pill, Shielded, Table, Top, type PillKind } from "./ui";

type Totals = {
  // input에 캐시가 이미 들어 있고 total은 input + output이다. 캐시를 다시 더하지 않는다.
  // 모르는 cacheWrite가 합계에서는 0이 되므로 화면에서는 호출별 내역에만 쓴다.
  tokens: { input: number; cacheRead: number; cacheWrite: number; output: number; total: number };
  tasks: number;
  calls: number;
  unconfirmed: number;
  running: number;
};
export type Usage = {
  asOf: string;
  since: string;
  start: string;
  end: string;
  total: Totals;
  kinds: (Totals & { kind: string })[];
  days: (Totals & { date: string })[];
  sites: (Totals & { siteId: string | null })[];
};
type Call = {
  attemptId: string;
  order: number;
  kind: string;
  model: string;
  startedAt: string;
  status: keyof typeof callStatuses;
  result: string | null;
  input: number | null;
  cacheRead: number | null;
  cacheWrite: number | null;
  output: number | null;
  latencyMs: number | null;
};
// start와 end는 직접 지정할 때만 쓴다. end는 포함하지 않는다.
export type Period = { name: "today" | "month" | "custom"; start: string; end: string };

const DAY = 86_400_000;
const periods = { today: "오늘", month: "이번 달", custom: "직접 지정" };
const callKinds: Record<string, string> = {
  generate: "페이지 생성", edit: "AI 수정", questions: "생성 전 질문", form: "신청 양식", analyze: "개선 분석",
  sections: "섹션 생성", "sections-edit": "섹션 수정",
};
const callStatuses = {
  confirmed: ["ok", "확인"], partial: ["wait", "일부 확인"], unknown: ["wait", "미확인"], running: ["run", "진행 중"],
} as const satisfies Record<string, readonly [PillKind, string]>;
const callResults: Record<string, string> = {
  ok: "완료", invalid: "답변 형식 오류", timeout: "시간 초과", not_page: "페이지 요청 아님", error: "호출 오류",
  refused: "모델이 거절", incomplete: "답변이 잘림",
};

export const count = (value: number | null) => value === null ? "모름" : value.toLocaleString("ko-KR");
const gaps = (totals: Pick<Totals, "unconfirmed" | "running">) =>
  `미확인 ${count(totals.unconfirmed)}건 · 진행 중 ${count(totals.running)}건`;
const dayAfter = (day: string, days: number) => new Date(Date.parse(day) + days * DAY).toISOString().slice(0, 10);
export const isBefore = (a: string, b: string) => Date.parse(a) < Date.parse(b);

// 확인된 호출이 하나도 없으면 합계 0은 모르는 값으로 본다. 집계 API가 null을 0으로 더해 실제 0과 나눌 수 없다.
function amount(value: number, { calls, unconfirmed, running }: Pick<Totals, "calls" | "unconfirmed" | "running">) {
  return count(value === 0 && calls > 0 && calls === unconfirmed + running ? null : value);
}

// 기간이 모두 집계 시작 전이면 0건이 아니라 수집 전이다.
const notCollected = (usage: Usage) => !usage.total.calls && !isBefore(usage.since, usage.end);

export function TodayCalls({ usage }: { usage: Usage | null }) {
  if (!usage) return <>호출 수 <LookupFailed /></>;
  if (notCollected(usage)) return <>호출 수 <NoData /></>;
  return (
    <>
      <span>호출 {count(usage.total.calls)}회 · 토큰 {amount(usage.total.tokens.total, usage.total)}</span>
      <span>{gaps(usage.total)}</span>
      {isBefore(usage.start, usage.since) && <span>{shortTime(usage.since)}부터 집계</span>}
    </>
  );
}

// totals가 null이면 수집 전인 줄이다.
function UsageTable({ label, first, rows }: {
  label: string;
  first: string;
  rows: { name: string; totals: Totals | null }[];
}) {
  return (
    <Table label={label} columns={[first, "작업", "호출", "미확인", "진행 중", "입력", "캐시 읽기", "출력", "합계"]}>
      {rows.map(({ name, totals }) => (
        <tr key={name}>
          <td><span className={styles.id} title={name}>{name}</span></td>
          {!totals ? <td colSpan={8}><NoData /></td> : (
            <>
              <td>{count(totals.tasks)}</td>
              <td>{count(totals.calls)}</td>
              <td>{count(totals.unconfirmed)}</td>
              <td>{count(totals.running)}</td>
              <td>{amount(totals.tokens.input, totals)}</td>
              <td>{amount(totals.tokens.cacheRead, totals)}</td>
              <td>{amount(totals.tokens.output, totals)}</td>
              <td><b>{amount(totals.tokens.total, totals)}</b></td>
            </>
          )}
        </tr>
      ))}
    </Table>
  );
}

const none: Totals = {
  tokens: { input: 0, cacheRead: 0, cacheWrite: 0, output: 0, total: 0 }, tasks: 0, calls: 0, unconfirmed: 0, running: 0,
};

// days에는 호출이 있던 날만 있다. 나머지 날을 수집 전과 0건으로 나눠 채우고 아직 오지 않은 날은 뺀다.
function everyDay(usage: Usage) {
  const rows = [];
  const last = Math.min(Date.parse(usage.end), Date.parse(usage.asOf));
  for (let at = Date.parse(usage.start); at < last; at += DAY) {
    const name = kstDay(at);
    const found = usage.days.find((day) => day.date === name);
    rows.push({ name, totals: found ?? (at + DAY <= Date.parse(usage.since) ? null : none) });
  }
  return rows;
}

function UsageDetail({ usage }: { usage: Usage }) {
  const { total } = usage;
  if (notCollected(usage)) {
    return (
      <Grid>
        <Card title="AI 사용량">
          <div className={styles.empty}><NoData /><p>{localTime(usage.since)} KST부터 집계했어요. 그 전 기간의 사용량은 알 수 없어요.</p></div>
        </Card>
      </Grid>
    );
  }
  const days = everyDay(usage);
  return (
    <>
      {isBefore(usage.start, usage.since) && (
        <p className={styles.notice}>{localTime(usage.since)} KST부터 집계했어요. 그 전은 수집 전이라 합계에 없어요.</p>
      )}
      <Grid columns="4">
        <Kpi icon="coin" label="확인된 토큰" value={amount(total.tokens.total, total)} sub={gaps(total)} />
        <Kpi icon="login" label="입력" value={amount(total.tokens.input, total)}
          sub={`캐시 읽기 ${amount(total.tokens.cacheRead, total)} 포함`} />
        <Kpi icon="logout" label="출력" value={amount(total.tokens.output, total)} sub="AI가 쓴 답변" />
        <Kpi icon="bolt" label="AI 호출" value={count(total.calls)} unit="회" sub={`작업 ${count(total.tasks)}건`} />
      </Grid>
      <Grid>
        <Card title="종류별 사용량" note="캐시는 입력에 포함돼요. 합계는 입력과 출력만 더해요.">
          {usage.kinds.length
            ? <UsageTable label="종류별 사용량" first="종류" rows={usage.kinds.map((row) => ({ name: callKinds[row.kind] ?? row.kind, totals: row }))} />
            : <Note>이 기간에 기록된 AI 호출이 없어요.</Note>}
          <Note>미확인은 토큰을 일부만 알거나 모르는 호출이에요. 확인된 토큰만 합계에 더해요.</Note>
        </Card>
        {usage.sites.length > 0 && (
          <Card title="사이트별 사용량">
            <UsageTable label="사이트별 사용량" first="사이트" rows={usage.sites.map((row) => ({ name: row.siteId ?? "사이트 미기록", totals: row }))} />
          </Card>
        )}
        {days.length > 1 && (
          <Card title="날짜별 사용량" note="KST 기준">
            <UsageTable label="날짜별 사용량" first="날짜" rows={days} />
          </Card>
        )}
      </Grid>
    </>
  );
}

function PeriodForm({ period, onPeriod }: { period: Period; onPeriod: (period: Period) => void }) {
  const [start, setStart] = useState(period.start);
  const [end, setEnd] = useState(period.end);
  return (
    <form className={styles.period} aria-label="조회 기간" onSubmit={(event) => {
      event.preventDefault();
      onPeriod({ name: "custom", start, end });
    }}>
      <label>시작일<input type="date" required min="2000-01-01" max={kstDay(Date.now())} value={start} onChange={(event) => setStart(event.target.value)} /></label>
      <label>종료일(제외)<input type="date" required min={start && dayAfter(start, 1)} max={start && dayAfter(start, 31)} value={end} onChange={(event) => setEnd(event.target.value)} /></label>
      <button className={styles.btn}>조회</button>
      <small>최대 31일</small>
    </form>
  );
}

export type PeriodProps = {
  canEdit: boolean;
  period: Period;
  onPeriod: (period: Period) => void;
  onRefresh: () => void;
  onAccessError: () => void;
};

// 기간을 골라 집계를 조회하는 화면의 공통 틀. children은 조회 결과와 관계없이 늘 보인다.
export function PeriodView<T extends { asOf: string; start: string; end: string }>({
  title, path, subject, state, detail, children, canEdit, period, onPeriod, onRefresh, onAccessError,
}: PeriodProps & {
  title: string;
  path: string;
  // 조사까지 붙인 조회 대상
  subject: string;
  state?: (found: T) => ReactNode;
  detail: (found: T) => ReactNode;
  children: ReactNode;
}) {
  const query = period.name !== "custom" ? "period=" + period.name
    : period.start && period.end ? `period=custom&start=${period.start}&end=${period.end}` : null;
  // 어느 기간의 결과인지 함께 두어 기간을 바꾼 직후 이전 합계가 보이지 않게 한다.
  const [result, setResult] = useState<{ query: string; found: T | null } | null>(null);
  const [retry, setRetry] = useState(0);
  const current = result && result.query === query ? result : null;
  const found = current?.found;

  useEffect(() => {
    setResult(null);
    if (!query) return;
    const request = new AbortController();
    adminRequest<T>(path + "?" + query, { signal: request.signal }).then((found) => {
      if (!request.signal.aborted) setResult({ query, found });
    }).catch((error) => {
      if (request.signal.aborted) return;
      if (isAccessError(error)) onAccessError();
      else setResult({ query, found: null });
    });
    return () => request.abort();
    // period는 조회를 누를 때마다 새 객체다. 같은 날짜로 눌러도 다시 불러온다.
  }, [path, period, query, retry, onAccessError]);

  const first = found && kstDay(found.start);
  const last = found && kstDay(Date.parse(found.end) - 1);
  return (
    <>
      <Top title={title} onRefresh={onRefresh} state={found ? state?.(found) : current && <LookupFailed />}
        note={found ? (first === last ? first : first + " ~ " + last) + " · " + localTime(found.asOf) + " 조회 · KST" : "한국 시간 기준"}>
        <select aria-label="조회 기간" value={period.name} onChange={(event) => onPeriod({ ...period, name: event.target.value as Period["name"] })}>
          {Object.entries(periods).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </Top>
      {!canEdit && <Shielded>조회 전용 · 운영 조치와 변경이 제한돼요.</Shielded>}
      {period.name === "custom" && <PeriodForm period={period} onPeriod={onPeriod} />}
      {found ? detail(found)
        : current ? (
          <>
            <p role="alert" className={styles.error}>{subject} 불러오지 못했어요.</p>
            <div className={styles.row}><button type="button" className={styles.btn} onClick={() => setRetry((value) => value + 1)}>다시 시도</button></div>
          </>
        ) : <p role="status" className={styles.notice}>{query ? subject + " 불러오고 있어요." : "시작일과 종료일을 정하고 조회해 주세요."}</p>}
      {children}
    </>
  );
}

export function CostView(props: PeriodProps) {
  return (
    <PeriodView<Usage> {...props} title="사용량과 비용" path="usage" subject="AI 사용량을" detail={(usage) => <UsageDetail usage={usage} />}>
      <Grid columns="11">
        <Card title="AI 추정 비용" note="토큰만 집계하고 금액은 아직 계산하지 않아요.">
          <Pair name="확인분"><NoData /></Pair>
          <Pair name="미산정"><NoData /></Pair>
        </Card>
        <Card title="AWS 귀속 비용" note="GRiGO 태그 기준">
          <Pair name="직접 귀속"><NoData /></Pair>
          <Pair name="공유 전체"><NoData /></Pair>
          <Pair name="태그 누락"><NoData /></Pair>
        </Card>
      </Grid>
    </PeriodView>
  );
}

// 작업 하나의 AI 호출을 차례대로 보여 준다. 작업마다 key를 달리해 새로 그린다.
export function TaskCalls({
  taskId, createdAt, onAccessError,
}: {
  taskId: string;
  createdAt: string | null;
  onAccessError: () => void;
}) {
  const [found, setFound] = useState<{ since: string; calls: Call[] } | null>(null);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const request = new AbortController();
    adminRequest<{ since: string; calls: Call[] }>("usage/calls?taskId=" + encodeURIComponent(taskId), { signal: request.signal }).then((result) => {
      if (!request.signal.aborted) setFound(result);
    }).catch((error) => {
      if (request.signal.aborted) return;
      if (isAccessError(error)) onAccessError();
      else setFailed(true);
    });
    return () => request.abort();
  }, [taskId, retry, onAccessError]);

  if (failed) return (
    <>
      <p role="alert" className={styles.error}>AI 호출 내역 조회 실패</p>
      <div className={styles.row}>
        <button type="button" className={styles.btn} onClick={() => { setFailed(false); setRetry((value) => value + 1); }}>호출 다시 조회</button>
      </div>
    </>
  );
  if (!found) return <p role="status" className={styles.note}>AI 호출 내역을 불러오고 있어요.</p>;
  const { since, calls } = found;
  const early = createdAt !== null && isBefore(createdAt, since);
  if (!calls.length) {
    if (early) return <Pair name="AI 호출"><NoData /></Pair>;
    return <Note>기록된 AI 호출이 없어요.{!createdAt && " 시작 시각이 없어 수집 전 작업인지 확인할 수 없어요."}</Note>;
  }
  const totals = {
    calls: calls.length,
    unconfirmed: calls.filter(({ status }) => status === "partial" || status === "unknown").length,
    running: calls.filter(({ status }) => status === "running").length,
  };
  const known = calls.flatMap(({ input, output }) => [input, output]).filter((value) => value !== null);
  const tokens = known.length ? known.reduce((sum, value) => sum + value, 0) : null;
  return (
    <>
      <Pair name={`AI 호출 ${count(calls.length)}회 · ${gaps(totals)}`}>확인된 토큰 {count(tokens)}</Pair>
      <Table label="AI 호출 내역" columns={["순서", "종류", "시작", "결과", "토큰 확인", "입력", "캐시 읽기", "캐시 쓰기", "출력", "걸린 시간", "모델"]}>
        {calls.map((call) => {
          const [kind, label] = callStatuses[call.status];
          return (
            <tr key={call.attemptId}>
              <td>{call.order}</td>
              <td>{callKinds[call.kind] ?? call.kind}</td>
              <td>{shortTime(call.startedAt)}</td>
              <td>{call.result ? callResults[call.result] ?? call.result : call.status === "running" ? "진행 중" : "모름"}</td>
              <td><Pill kind={kind}>{label}</Pill></td>
              <td>{count(call.input)}</td>
              <td>{count(call.cacheRead)}</td>
              <td>{count(call.cacheWrite)}</td>
              <td>{count(call.output)}</td>
              <td>{call.latencyMs === null ? "모름" : (call.latencyMs / 1000).toFixed(1) + "초"}</td>
              <td><span className={styles.id} title={call.model}>{call.model}</span></td>
            </tr>
          );
        })}
      </Table>
      <Note>캐시는 입력에 포함돼요.{early && ` ${localTime(since)} KST 전의 호출은 수집 전이라 빠졌을 수 있어요.`}</Note>
    </>
  );
}
