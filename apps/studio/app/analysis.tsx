import {JourneyPanel} from "./journey";
import {CreditPanel} from "./credits";
import {
  type CSSProperties,
  type ReactNode,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import type { Spec } from "@grigo/renderer";
import type {
  ButtonStat,
  HourStat,
  Reaction,
  ReleaseStat,
  Report,
  ReportDetail,
} from "./api";
import { statusOf } from "./api";
import { reactionOf, siteNameOf } from "./example";
import { Star } from "./logo";
import { nameOfSite } from "./proposal";
import { objectOf } from "./talk";

// 기준일에서 며칠 전의 날짜. 보는 사람의 시간대에 따라 하루가 밀리지 않게 UTC로만 계산한다.
const dayOf = (asOf: string, ago = 0) => {
  const day = new Date(asOf + "T00:00:00Z");
  day.setUTCDate(day.getUTCDate() - ago);
  return {
    year: day.getUTCFullYear(),
    month: day.getUTCMonth() + 1,
    date: day.getUTCDate(),
  };
};
// 큰 숫자는 세 자리마다 쉼표를 찍는다.
const num = (n: number) => n.toLocaleString("ko-KR");
// 눈금은 좁은 자리에 들어가게 만 단위로 줄인다.
const tick = (n: number) =>
  n >= 10000 ? `${+(n / 10000).toFixed(1)}만명` : `${num(n)}명`;
const lastTwo = (r: Report) => [
  r.dailyVisitors.at(-1) ?? 0,
  r.dailyVisitors.at(-2) ?? 0,
];
// 전날보다 늘고 준 비율(%). 전날 방문자가 있을 때만 부른다.
const growth = (today: number, prev: number) =>
  Math.round(((today - prev) / prev) * 100);
// 전날과 비교한 말
const change = (today: number, prev: number) => {
  if (!prev) return "전날 방문자가 없어 비교할 수 없어요";
  const rate = growth(today, prev);
  if (!rate) return "전날과 비슷해요";
  return `전날보다 ${Math.abs(rate)}% ${rate > 0 ? "늘었어요" : "줄었어요"}`;
};
// 7일 그래프 제목. 전날 방문자가 있을 때만 부른다. 결론 부분은 형광펜으로 칠한다.
const compared = (today: number, prev: number): ReactNode => {
  if (today === prev)
    return (
      <>
        오늘은 <mark>전날과 같은 수</mark>가 왔어요
      </>
    );
  const rate = Math.abs(growth(today, prev));
  return (
    <>
      오늘은 전날보다{" "}
      <mark>
        {rate ? rate + "% " : ""}더 {today > prev ? "많이" : "적게"}
      </mark>{" "}
      왔어요
    </>
  );
};

// 기록이 모인 정도. closed는 공개하지 않은 것, waiting은 공개했지만 방문자가 없는 것,
// first는 오늘 처음 방문자가 와서 비교할 날이 없는 것, off는 공개했지만 기록을 꺼 둔 것이다.
export type Stage = "closed" | "off" | "waiting" | "first" | "ready";
export const stageOf = (r: Report): Stage => {
  const days = r.dailyVisitors;
  if (!days.some(Boolean)) return "waiting";
  return days.at(-1) && !days.slice(0, -1).some(Boolean) ? "first" : "ready";
};

// 개선 제안은 최근 7일 방문자를 더해 10명부터 한다(2026-12-29 사용자 확정). 첫날에는 하지 않는다.
const ENOUGH = 10;
export const canAdvise = (r: Report) =>
  (r.synthetic !== false || !!r.journey?.move) &&
  stageOf(r) === "ready" &&
  r.dailyVisitors.reduce((sum, count) => sum + count, 0) >= ENOUGH;

// 서버에 아직 기록이 없는 사이트의 보고. 모두 0명이고, 버튼이 없는 페이지는 버튼을 말하지 않는다.
export const emptyReport = (spec?: Spec): Report => ({
  reportId: "",
  asOf: new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" }),
  dailyVisitors: Array(7).fill(0),
  siteName: spec && nameOfSite(spec),
  cta: spec?.blocks.some((b) => b.type === "button" || b.props)
    ? { seen: 0, clicked: 0 }
    : undefined,
});

type Reach = NonNullable<Reaction["reach"]>;
// 다음 부분으로 넘어가지 않은 사람이 가장 많은 곳
function stopOf(reach: Reach = []) {
  let at = -1,
    count = 0;
  reach.forEach((part, i) => {
    const left = part.seen - (reach[i + 1]?.seen ?? part.seen);
    if (left > count) [at, count] = [i, left];
  });
  return at < 0 ? undefined : { at, count, name: reach[at].name };
}
// 버튼을 본 사람 중 누른 비율(%). 반올림은 보여줄 때만 한다.
const rateOf = (cta: Reaction["cta"]) =>
  cta?.seen ? (cta.clicked / cta.seen) * 100 : undefined;

// 전날과 비교하는 숫자 하나. before는 전날의 같은 숫자다.
type Fact = {
  label: string;
  value: number;
  before: number;
  // 늘면 나쁜 숫자. 줄어든 사람은 늘수록 빨강으로 보여준다.
  worse?: boolean;
};

// 끝까지 본 사람과 가장 많이 줄어든 구간을 전날과 비교한다. 구간은 같은 이름끼리만 비교한다.
function factsOf(now: Reach, was: Reach = []): Fact[] {
  const stop = stopOf(now),
    last = was.at(-1);
  if (!stop || !last) return [];
  const from = was[stop.at],
    next = was[stop.at + 1];
  const facts: Fact[] = [
    { label: "끝까지 본 사람", value: now.at(-1)!.seen, before: last.seen },
  ];
  if (from?.name === stop.name && next)
    facts.push({
      label: `${stop.name} 다음에 줄어든 사람`,
      value: stop.count,
      before: from.seen - next.seen,
      worse: true,
    });
  return facts;
}

// 전날과의 차이. 화살표는 늘고 준 방향, 색은 좋고 나쁨(파랑, 빨강)을 따른다.
function Delta({
  diff,
  unit,
  worse,
}: {
  diff: number;
  unit: string;
  worse?: boolean;
}) {
  if (!diff) return <em>전날과 같아요</em>;
  const good = diff > 0 !== !!worse;
  const size = `${Math.abs(diff)}${unit}`;
  return (
    // 색으로만 알리지 않게 화면 낭독기에는 좋고 나쁨을 말로 읽어 준다.
    <em
      className={good ? "g-good" : "g-bad"}
      role="img"
      aria-label={`전날보다 ${size} ${diff > 0 ? "늘어" : "줄어"} ${good ? "좋아졌어요" : "나빠졌어요"}`}
    >
      {diff > 0 ? "↑" : "↓"} {size}
      {/* 색을 구분하기 어려워도 좋고 나쁨을 알 수 있게 말로도 쓴다. */}
      <small>{good ? "좋아졌어요" : "나빠졌어요"}</small>
    </em>
  );
}

// 분석을 처음 열 때 채팅으로 하는 보고
export function briefing(stage: Stage, r?: Report) {
  if (stage === "closed" || !r)
    return "지금은 공개하지 않은 사이트예요. 공개하면 몇 명이 왔고 어디까지 봤는지 알려드릴게요.";
  if (stage === "off")
    return "지금은 방문 기록을 모으고 있지 않아요. 켜면 지금부터 온 방문자를 알려드릴게요.";
  if (stage === "waiting")
    return "지금 방문 기록을 모으고 있어요. 첫 방문자가 오면 이 화면에 보여드릴게요.";
  const [today, prev] = lastTwo(r),
    { month, date } = dayOf(r.asOf),
    { cta, reach } = reactionOf(r).today,
    stop = stopOf(reach);
  if (r.synthetic === false && r.baseRelease && !r.journey && today > 0)
    return `오늘 방문 기록에 동의한 분은 ${num(today)}명이에요. 지금 공개된 화면에는 아직 오늘의 방문 기록이 없어 클릭률을 계산할 수 없어요.`;
  if (r.journey?.move && canAdvise(r))
    return "오늘 기록된 방문 " + r.journey.visits + "회 중 절반 이상에서 이 버튼이 화면에 보이지 않았어요. 버튼 위치를 바꾼 시안을 비교해 보세요.";
  const seen = [
    r.synthetic !== false && stop && `${stop.name}까지 보고 ${stop.count}명이 멈췄어요.`,
    cta && `버튼은 ${cta.clicked}명이 눌렀어요.`,
  ];
  return (
    stage === "first"
      ? [
          `첫 방문자가 왔어요. 오늘 ${today}명이 왔어요.`,
          ...seen,
          "내일부터는 전날과 비교해 드릴게요.",
        ]
      : [
          `반갑습니다. ${month}월 ${date}일 방문자는 ${today}명이에요. ${change(today, prev)}.`,
          ...seen,
          canAdvise(r) && "개선 시안도 보시겠어요?",
        ]
  )
    .filter(Boolean)
    .join(" ");
}

// 꺾은선의 높이(px). 위 여백은 오늘 말풍선 자리다.
const PLOT = 200,
  ROOM = 56;

// 눈금 위 끝: 가장 큰 값보다 크거나 같은 보기 좋은 수(가운데 눈금도 정수).
function ceiling(top: number) {
  const half = Math.max(top, 1) / 2;
  const mag = 10 ** Math.floor(Math.log10(half));
  const step = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 7.5, 8, 10]
    .map((k) => k * mag)
    .find((v) => v >= half && Number.isInteger(v));
  return (step ?? Math.ceil(half)) * 2;
}

// 점들을 부드럽게 잇는 선(Catmull-Rom을 베지어로 바꾼 것). 선이 그래프 위아래로 넘치지 않게 막는다.
type Point = readonly [x: number, y: number];
function curve(points: Point[]) {
  const inside = (y: number) => Math.min(PLOT, Math.max(ROOM, y));
  return points
    .map((to, i) => {
      if (!i) return `M${to}`;
      const from = points[i - 1],
        before = points[i - 2] ?? from,
        after = points[i + 1] ?? to;
      const a = [
        from[0] + (to[0] - before[0]) / 6,
        inside(from[1] + (to[1] - before[1]) / 6),
      ];
      const b = [
        to[0] - (after[0] - from[0]) / 6,
        inside(to[1] - (after[1] - from[1]) / 6),
      ];
      return `C${a} ${b} ${to}`;
    })
    .join(" ");
}

// 최근 7일 방문자. 날짜 흐름은 꺾은선으로 그리고(아래 구간 막대와 구분),
// 오늘 점에만 말풍선으로 방문자 수와 전날과의 차이를 단다.
function Visits({ report, stage }: { report: Report; stage: Stage }) {
  const days = report.dailyVisitors;
  const max = ceiling(Math.max(...days)),
    ticks = [max, max / 2, 0];
  const y = (count: number) => ROOM + (PLOT - ROOM) * (1 - count / max);
  const x = (i: number) => (100 * (i + 0.5)) / days.length;
  // 아직 기록이 없는 날은 점을 찍지 않는다.
  const known = (count: number) => stage === "ready" || count > 0;
  const points = days.flatMap((count, i): Point[] =>
    known(count) ? [[x(i), y(count)]] : [],
  );
  const line = points.length > 1 && curve(points);
  return (
    <div className="g-line">
      <svg
        viewBox={`0 0 100 ${PLOT}`}
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        <defs>
          <linearGradient id="g-line-area" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="var(--g-link)" stopOpacity="0.18" />
            <stop offset="1" stopColor="var(--g-link)" stopOpacity="0" />
          </linearGradient>
        </defs>
        {ticks.map((n) => (
          <line
            key={n}
            x1="0"
            x2="100"
            y1={y(n)}
            y2={y(n)}
            vectorEffect="non-scaling-stroke"
          />
        ))}
        {line && (
          <>
            <path
              d={`${line} L${points.at(-1)![0]},${PLOT} L${points[0][0]},${PLOT} Z`}
              fill="url(#g-line-area)"
            />
            <path
              className="g-line-path"
              d={line}
              vectorEffect="non-scaling-stroke"
            />
          </>
        )}
      </svg>
      <div className="g-line-ticks" aria-hidden="true">
        {ticks.map((n) => (
          <span key={n} style={{ top: y(n) }}>
            {tick(n)}
          </span>
        ))}
      </div>
      <ol className="g-line-days" aria-label="최근 7일 방문자">
        {days.map((count, i) => {
          const { month, date } = dayOf(report.asOf, days.length - 1 - i);
          const diff = i ? count - days[i - 1] : 0;
          const now = i === days.length - 1;
          const label = `${month}.${date}`;
          if (!known(count))
            return (
              <li key={i}>
                <span>{label}</span>
              </li>
            );
          return (
            <li
              key={i}
              className={now ? "on" : undefined}
              tabIndex={0}
              aria-label={`${month}월 ${date}일 ${num(count)}명`}
              style={{ "--y": `${y(count)}px` } as CSSProperties}
            >
              <i aria-hidden="true" />
              {now ? (
                <em>
                  {num(count)}명
                  {diff !== 0 && stage === "ready" && (
                    <b className={diff < 0 ? "g-down" : undefined}>
                      {diff > 0 ? "+" : "−"}
                      {num(Math.abs(diff))}명
                    </b>
                  )}
                </em>
              ) : (
                <small>
                  <strong>{num(count)}명</strong>
                  {!i
                    ? `${month}월 ${date}일`
                    : diff
                      ? `전날보다 ${num(Math.abs(diff))}명 ${diff > 0 ? "늘었어요" : "줄었어요"}`
                      : "전날과 같아요"}
                </small>
              )}
              <span>{label}</span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

// 첫 방문자가 오기 전에는 그릴 선이 없어 눈금 없이 날짜만 보여준다.
function Dates({ report }: { report: Report }) {
  return (
    <ol className="g-dates" aria-label="최근 7일">
      {report.dailyVisitors.map((_, i, days) => {
        const { month, date } = dayOf(report.asOf, days.length - 1 - i);
        return (
          <li key={i}>
            {month}.{date}
          </li>
        );
      })}
    </ol>
  );
}

// 수집 중에는 0명 카드로 무엇을 보여줄지 미리 알린다.
function Waiting({ labels, list }: { labels: string[]; list: string }) {
  if (!labels.length) return null;
  return (
    <ul className="g-facts" aria-label={list}>
      {labels.map((label) => (
        <li key={label} className="none">
          <div>
            <span>{label}</span>
            <small>모으고 있어요</small>
          </div>
          <b>0명</b>
        </li>
      ))}
    </ul>
  );
}

// 질문 하나를 제목으로 둔 장. 결론 문장은 장 제목이 아니라 카드 안에서 말한다.
function Chapter({
  title,
  right,
  children,
}: {
  title: string;
  right?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="g-chapter">
      <header>
        <h2>{title}</h2>
        {right}
      </header>
      {children}
    </section>
  );
}

type Period = 0 | 1 | 7 | 30;

// 오늘, 어제, 최근 7일, 최근 30일 중 고르기. 기간 상세는 실제 수집 보고에서만 연다.
function Pick({
  asOf,
  period,
  canYesterday,
  canRange,
  onPick,
}: {
  asOf: string;
  period: Period;
  canYesterday: boolean;
  canRange: boolean;
  onPick: (next: Period) => void;
}) {
  return (
    <div className="g-pick" role="group" aria-label="구간 및 버튼 분석 날짜">
      {(
        [
          ["오늘", 0],
          ["어제", 1],
        ] as const
      ).map(([label, ago]) => {
        const { month, date } = dayOf(asOf, ago);
        const off = ago > 0 && !canYesterday;
        return (
          <button
            key={label}
            type="button"
            aria-pressed={period === ago}
            disabled={off}
            title={off ? "전날 기록이 없어요" : `${month}월 ${date}일`}
            onClick={() => onPick(ago)}
          >
            {label}
          </button>
        );
      })}
      {(
        [
          ["최근 7일", 7],
          ["최근 30일", 30],
        ] as const
      ).map(([label, days]) => (
        <button
          key={label}
          type="button"
          aria-pressed={period === days}
          disabled={!canRange}
          title={
            canRange
              ? `최근 ${days}일 날짜별 방문자 합계`
              : "기간별 상세 집계 준비 중"
          }
          onClick={() => onPick(days)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

// 시간대별 방문자 막대 (한국 시간 0~23시). 시간이 기록된 날짜별 방문자의 합이다.
function HourlyCard({
  days,
  total,
  hourlyTotal,
  hourly,
}: {
  days: 7 | 30;
  total: number;
  hourlyTotal: number;
  hourly: HourStat[];
}) {
  const max = Math.max(...hourly.map((h) => h.visitors), 0);
  const peak = max > 0 ? hourly.find((h) => h.visitors === max) : undefined;
  const omitted = Math.max(0, total - hourlyTotal);
  const hourText = (h: number) =>
    h === 0 ? "오전 12시" : h < 12 ? `오전 ${h}시` : h === 12 ? "오후 12시" : `오후 ${h - 12}시`;
  return (
    <section className="g-stat g-detail-card">
      <h2>
        {!peak
          ? `최근 ${days}일 시간대별 기록이 아직 없어요`
          : hourlyTotal < ENOUGH
            ? `최근 ${days}일 시간대별 기록을 모으고 있어요`
            : `최근 ${days}일에는 ${hourText(peak.hour)}에 가장 많이 왔어요`}
      </h2>
      <p className="g-detail-meta">
        한국 시간(KST) 기준 · 시간이 기록된 날짜별 방문자 {num(hourlyTotal)}명 기준이에요.
        {omitted > 0 && <> 시간 정보가 없는 이전 기록 {num(omitted)}명은 제외됐어요.</>}
        {hourlyTotal > 0 && hourlyTotal < ENOUGH && (
          <> 시간이 기록된 방문자가 적어 경향을 단정하기 어려워요.</>
        )}
      </p>
      {max > 0 && (
        <ol className="g-hours" aria-label={`최근 ${days}일 시간대별 방문자`}>
          {hourly.map(({ hour, visitors }) => (
            <li
              key={hour}
              className={visitors === max ? "on" : undefined}
              aria-label={`${hour}시 ${num(visitors)}명`}
              title={`${hour}시 · ${num(visitors)}명`}
            >
              <i style={{ height: `${Math.max(visitors ? 8 : 2, (100 * visitors) / max)}%` }} />
              {hour % 4 === 0 && <span>{hour}시</span>}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

// 버튼별 클릭 상세. 분모(seen)가 0이면 0% 대신 계산할 수 없다고 표시한다.
function ButtonsCard({
  days,
  buttons,
}: {
  days: 7 | 30;
  buttons: ButtonStat[];
}) {
  if (!buttons.length) return null;
  return (
    <section className="g-stat g-detail-card">
      <h2>버튼별 클릭</h2>
      <p className="g-detail-meta">
        최근 {days}일 현재 공개본 기준 · 날짜별 본 사람과 누른 사람의 합이에요.
      </p>
      <ul className="g-detail-list" aria-label="버튼별 클릭">
        {buttons.map((b) => {
          const rate = b.seen > 0 ? `${Math.round((b.clicked / b.seen) * 100)}%` : "계산할 수 없어요";
          return (
            <li key={b.blockId}>
              <div>
                <strong>{b.name}</strong>
                <small>
                  본 {num(b.seen)}명 중 {num(b.clicked)}명 클릭
                </small>
              </div>
              <b>{rate}</b>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

// 공개 버전별 반응 비교. 분모(visitors)가 0이면 계산할 수 없다고 표시한다.
function ReleasesCard({
  days,
  releases,
}: {
  days: 7 | 30;
  releases: ReleaseStat[];
}) {
  if (!releases.length) return null;
  return (
    <section className="g-stat g-detail-card">
      <h2>공개 버전별 반응</h2>
      <p className="g-detail-meta">
        최근 {days}일 동안 공개된 버전별 방문자와 버튼 클릭 수(날짜별 합계)예요.
      </p>
      <ul className="g-detail-list" aria-label="공개 버전별 반응">
        {releases.map((rel) => {
          const rate =
            rel.visitors > 0
              ? `${Math.round((rel.clicked / rel.visitors) * 100)}%`
              : "계산할 수 없어요";
          const span =
            rel.firstDay && rel.lastDay
              ? rel.firstDay === rel.lastDay
                ? rel.firstDay
                : `${rel.firstDay} ~ ${rel.lastDay}`
              : "기록 없음";
          return (
            <li key={rel.releaseId}>
              <div>
                <strong>
                  {rel.releaseId}
                  {rel.current && <span className="g-badge-cur">현재 공개본</span>}
                </strong>
                <small>
                  {span} · 방문자 {num(rel.visitors)}명 중 {num(rel.clicked)}명 클릭
                </small>
              </div>
              <b>{rate}</b>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function DetailNotice({
  days,
  error,
  onRetry,
}: {
  days: 7 | 30;
  error?: string;
  onRetry?: () => void;
}) {
  return (
    <section className="g-stat g-detail-card" role="status">
      <h2>
        {error ?? `최근 ${days}일 상세 기록을 불러오는 중이에요…`}
      </h2>
      {error && onRetry && (
        <button className="g-detail-retry" type="button" onClick={onRetry}>
          다시 시도
        </button>
      )}
    </section>
  );
}

// 방문자를 세는 법. 기준일 바로 옆의 정보 아이콘에 마우스를 올리거나 눌러서 본다.
function HowCounted() {
  const id = useId();
  return (
    <button
      className="g-tip"
      type="button"
      aria-label="세는 법"
      aria-describedby={id}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M3 12a9 9 0 1 0 18 0a9 9 0 0 0 -18 0" />
        <path d="M12 9h.01" />
        <path d="M11 12h1v4h1" />
      </svg>
      <span role="tooltip" id={id}>
        한 사람이 여러 번 와도 하루에 한 명으로 세요.
      </span>
    </button>
  );
}

// 어제를 골랐는데 그날 기록이 없을 때. 장 제목만 남지 않게 안내한다.
function NoRecord() {
  return (
    <section className="g-stat">
      <h2>이날은 모은 기록이 없어요</h2>
      <p>‘오늘’을 누르면 오늘 기록을 볼 수 있어요.</p>
    </section>
  );
}

// 큰 숫자 옆에 전날과의 차이, 이름 옆에 전날 숫자를 회색 뱃지로 둔다.
function Numbers({ facts }: { facts: Fact[] }) {
  if (!facts.length) return null;
  return (
    <ul className="g-nums" aria-label="전날과 비교">
      {facts.map(({ label, value, before, worse }) => (
        <li key={label}>
          <span>
            {label}
            <small>전날 {before}명</small>
          </span>
          <b>
            {value}명
            <Delta diff={value - before} unit="명" worse={worse} />
          </b>
        </li>
      ))}
    </ul>
  );
}

// 막대가 가장 길 때의 높이(px)
const PART = 170;

// 페이지 구간을 세로 막대로 보여준다. 가장 많이 줄어든 구간만 라임이고,
// 그 위에 다음 구간과의 차이를 빨간 말풍선으로 단다.
function Parts({
  reach,
  facts,
  days,
}: {
  reach: Reach;
  facts: Fact[];
  days?: 7 | 30;
}) {
  const stop = stopOf(reach),
    top = Math.max(...reach.map((p) => p.seen), 1);
  const when = days ? `최근 ${days}일에는` : "이날은";
  return (
    <section className="g-stat g-funnel" aria-live="polite">
      {stop ? (
        <>
          <h2>{stop.name} 다음에 가장 많이 줄었어요</h2>
          <p>
            {objectOf(stop.name)} 본 사람은 <b>{reach[stop.at].seen}명</b>, 다음
            구간을 본 사람은 <b>{reach[stop.at + 1].seen}명</b>으로{" "}
            <span className="g-gap">{stop.count}명 차이</span>가 나요.
          </p>
        </>
      ) : (
        <h2>
          {reach.some((p) => p.seen)
            ? `${when} 줄어든 구간이 없어요`
            : `${when} 이 페이지를 본 기록이 없어요`}
        </h2>
      )}
      <ol className="g-cols g-cols--parts" aria-label="구간별로 본 사람">
        {reach.map((part, i) => (
          <li key={i} className={i === stop?.at ? "on" : undefined}>
            {i === stop?.at && <em>다음 −{stop.count}명</em>}
            <b>{part.seen}명</b>
            <i style={{ height: (PART * part.seen) / top }} />
            <span>{part.name}</span>
          </li>
        ))}
      </ol>
      <Numbers facts={facts} />
    </section>
  );
}

// 버튼을 본 사람 중 누른 비율 하나를 고리로 보여준다. 조각은 누름과 안 누름 두 개뿐이다.
function Press({
  cta,
  before,
  days,
}: {
  cta: NonNullable<Reaction["cta"]>;
  before?: Reaction["cta"];
  days?: 7 | 30;
}) {
  const exact = rateOf(cta),
    was = rateOf(before);
  if (exact === undefined)
    return (
      <section className="g-stat">
        <h2>{days ? `최근 ${days}일에는` : "이날은"} 버튼을 본 사람이 없었어요</h2>
      </section>
    );
  const rate = Math.round(exact),
    part = exact / 100,
    // 라임 구간 가운데에 비율 알약을 단다. 고리 두께의 가운데가 지름의 40% 자리다.
    turn = Math.PI * part;
  return (
    <section className="g-stat g-press">
      <div>
        <h2>
          버튼을 본 {cta.seen}명 중 {cta.clicked}명이 눌렀어요
        </h2>
        <p className="g-press-rate" aria-label={`버튼을 누른 비율 ${rate}%`}>
          <b>{rate}%</b>
          {/* 늘었는지 줄었는지가 바로 보이게 전날 숫자 대신 차이만 둔다. */}
          {was !== undefined && (
            // 반올림한 두 비율을 빼면 실제 차이와 달라진다.
            <Delta diff={Math.round(exact - was)} unit="%" />
          )}
        </p>
        <ul className="g-press-legend">
          <li className="on">버튼을 누른 사람 {cta.clicked}명</li>
          <li>보고 누르지 않은 사람 {cta.seen - cta.clicked}명</li>
        </ul>
      </div>
      <div
        className="g-ring"
        role="img"
        aria-label={`버튼을 본 ${cta.seen}명 중 ${cta.clicked}명이 눌렀어요`}
        style={{ "--p": `${(100 * part).toFixed(1)}%` } as CSSProperties}
      >
        <span>
          <small>버튼을 본 사람</small>
          <b>{cta.seen}명</b>
        </span>
        {cta.clicked > 0 && (
          <em
            style={{
              left: `${50 + 40 * Math.sin(turn)}%`,
              top: `${50 - 40 * Math.cos(turn)}%`,
            }}
          >
            {rate}%
          </em>
        )}
      </div>
    </section>
  );
}

// 상자마다 하나씩 두는 주요 버튼
function MainButton({
  onClick,
  disabled,
  children,
}: {
  onClick: () => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      className="g-btn g-btn--primary g-btn--lg"
      type="button"
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

// 공개하기 전에는 볼 기록이 없다. onPublish가 없으면 지금은 공개할 수 없는 것이다.
export function NotOpen({ onPublish }: { onPublish?: () => void }) {
  return (
    <div className="g-empty">
      <div>
        <h2>공개하면 방문자를 볼 수 있어요</h2>
        <p>몇 명이 왔고, 어디까지 보고 눌렀는지 알려드려요.</p>
        {onPublish && (
          <MainButton onClick={onPublish}>사이트 공개하기</MainButton>
        )}
      </div>
    </div>
  );
}

// 공개했지만 창업자가 방문 기록을 꺼 두었다.
export function NotCollecting({ onStart }: { onStart: () => void }) {
  return (
    <div className="g-empty">
      <div>
        <h2>방문 기록을 모으고 있지 않아요</h2>
        <p>
          켜면 지금부터 온 방문자를 보여드려요.
          <br />
          켜기 전에 온 방문자는 알 수 없어요.
        </p>
        <MainButton onClick={onStart}>방문 기록 모으기</MainButton>
      </div>
    </div>
  );
}

// 첫 방문자를 기다리는 동안 사이트 주소를 알리게 돕는다.
function Share({ url }: { url?: string }) {
  const [state, set] = useState<"" | "copied" | "failed">("");
  return (
    <>
      <div>
        <h2>먼저 사이트를 알려보세요</h2>
        <p role="status">
          {state === "failed"
            ? "복사하지 못했어요. 위의 ‘사이트 보기’를 눌러 열린 주소를 복사해 주세요."
            : state
              ? "링크를 복사했어요. 원하는 곳에 붙여 넣어 보내세요."
              : "링크를 보내면 방문 기록이 쌓이기 시작해요."}
        </p>
      </div>
      {url && (
        <MainButton
          onClick={() =>
            // 안전하지 않은 주소에서는 clipboard가 없어서 바로 오류가 난다.
            Promise.resolve()
              .then(() => navigator.clipboard.writeText(url))
              .then(
                () => set("copied"),
                () => set("failed"),
              )
          }
        >
          링크 복사
        </MainButton>
      )}
    </>
  );
}

// 개선 제안 상자. 구간 결론 바로 아래에 두어 문제 다음에 할 일이 이어지게 한다.
// 수집 중에는 링크 복사를 담아 제목 바로 아래에 둔다.
function Advice({
  report,
  stage,
  url,
  proposing,
  aiPending,
  onProposal,
}: {
  report: Report;
  stage: Stage;
  url?: string;
  proposing: boolean;
  aiPending?: boolean;
  onProposal: () => void;
}) {
  return (
    <section className="g-stat g-advice">
      <Star />
      {stage === "waiting" ? (
        <Share url={url} />
      ) : !canAdvise(report) ? (
        <div>
          <h2>개선 제안은 조금 더 모인 뒤에 보여드릴게요</h2>
          <p>지금은 방문자가 적어 무엇을 고칠지 판단하기 어려워요.</p>
        </div>
      ) : (
        <>
          <div>
            {/* 시안은 열 때 만들어지므로 무엇을 바꾸는지 미리 말하지 않는다. */}
            <h2>개선 시안을 확인해 보세요</h2>
            <p>
              지금 화면과 번갈아 보면서 비교할 수 있어요.
              <br />
              효과는 적용한 뒤에 확인할 수 있어요.
            </p>
          </div>
          <MainButton disabled={proposing || aiPending} onClick={onProposal}>
            {aiPending ? "AI 작업 완료 후 시안 보기" : proposing ? "시안을 만드는 중…" : "개선 시안 보기"}
          </MainButton>
        </>
      )}
    </section>
  );
}

// 몇 명이 왔나요, 어디까지 봤나요, 버튼은 몇 명이 눌렀나요 세 장으로 읽는 분석 화면
export function Analysis({
  site,
  report,
  url,
  proposing,
  aiPending,
  onProposal,
  onDetail,
  onStop,
}: {
  report: Report;
  // 공개한 사이트 주소
  url?: string;
  // 개선 시안을 불러오는 중. 처음에는 AI가 만드느라 몇 초 걸린다.
  proposing: boolean;
  aiPending?: boolean;
  onProposal: () => void;
  // 최근 7일·30일 상세 집계를 불러오는 함수. 실제 수집 보고에서만 넘긴다.
  onDetail?: (days: 7 | 30) => Promise<ReportDetail>;
  // 공개한 사이트에서만 넘긴다.
  onStop?: () => void;
  site?:string;
}) {
  const [today, prev] = lastTwo(report);
  const { year, month, date } = dayOf(report.asOf);
  const stage = stageOf(report),
    reaction = reactionOf(report),
    { cta, reach } = reaction.today,
    name = siteNameOf(report);
  const canRange = !!onDetail && report.synthetic === false;
  // 고른 기간. 어제를 고른 뒤 전날 반응이 없는 보고로 바뀌면 오늘로 돌아간다.
  const [picked, setPicked] = useState<Period>(0);
  const pickedRef = useRef<Period>(0);
  pickedRef.current = picked;
  const [details, setDetails] = useState<Partial<Record<7 | 30, ReportDetail>>>(
    {},
  );
  const [detailError, setDetailError] = useState<string>();
  const reqId = useRef(0);
  const onDetailRef = useRef(onDetail);
  onDetailRef.current = onDetail;
  const prevReportKey = useRef(`${report.reportId}:${report.asOf}`);

  function loadRange(days: 7 | 30) {
    const fetchDetail = onDetailRef.current;
    if (!fetchDetail) return;
    const id = ++reqId.current;
    setDetailError(undefined);
    fetchDetail(days)
      .then((res) => {
        if (reqId.current !== id) return;
        setDetails((prevMap) => ({ ...prevMap, [days]: res }));
      })
      .catch((e) => {
        if (reqId.current !== id) return;
        const code = statusOf(e);
        setDetailError(
          code
            ? `최근 ${days}일 상세 기록을 불러오지 못했어요.`
            : "서버와 연결되지 않아 상세 기록을 확인하지 못했어요.",
        );
      });
  }

  // 새 report 객체를 받을 때마다 상세 캐시를 비우고, 같은 날 새로고침이면 선택된 기간을 다시 조회한다.
  useEffect(() => {
    const key = `${report.reportId}:${report.asOf}`;
    const changedTarget = prevReportKey.current !== key;
    prevReportKey.current = key;
    reqId.current += 1;
    setDetails({});
    setDetailError(undefined);
    const current = pickedRef.current;
    if (changedTarget || !canRange) {
      if (current === 7 || current === 30) setPicked(0);
      return;
    }
    if (current === 7 || current === 30) {
      loadRange(current);
    }
  }, [report, canRange]);

  const period: Period =
    picked === 1 && !reaction.before
      ? 0
      : (picked === 7 || picked === 30) && !canRange
        ? 0
        : picked;
  const rangeDays = period === 7 || period === 30 ? period : undefined;
  const detail = rangeDays ? details[rangeDays] : undefined;

  function handlePick(next: Period) {
    setPicked(next);
    setDetailError(undefined);
    if ((next === 7 || next === 30) && !details[next]) {
      loadRange(next);
    }
  }

  const day = period === 1 ? 1 : 0;
  const now = rangeDays
    ? detail
      ? { reach: detail.reach, cta: detail.cta }
      : {}
    : day
      ? reaction.before!
      : reaction.today;
  // 전날과 비교하는 것은 오늘을 볼 때만이다.
  const liveReport = report.synthetic === false && !!report.baseRelease;
  const was =
    !rangeDays && !day && stage === "ready" ? reaction.before : undefined;
  const waiting = stage === "waiting",
    // 줄어든 구간이 있는 날이 하루도 없으면(짧은 페이지, 방문자 0명) 구간을 보여주지 않는다.
    seenChapter =
      waiting ||
      !!(
        stopOf(reach) ||
        stopOf(reaction.before?.reach) ||
        (rangeDays && detail?.reach && detail.reach.length > 1)
      ),
    buttonChapter = !!cta || !!(rangeDays && (detail?.cta || detail?.buttons.length));
  const pick =
    ((!waiting && (seenChapter || buttonChapter)) || canRange) && (
      <Pick
        asOf={report.asOf}
        period={period}
        canYesterday={!!reaction.before}
        canRange={canRange}
        onPick={handlePick}
      />
    );
  const advice = (waiting || report.synthetic !== false) && (
    <Advice
      report={report}
      stage={stage}
      url={url}
      proposing={proposing}
      aiPending={aiPending}
      onProposal={onProposal}
    />
  );
  return (
    <div className="g-data">
      <h1>
        {waiting
          ? "방문 기록을 모으고 있어요"
          : liveReport
            ? `오늘 방문 기록에 동의한 분은 ${num(today)}명이에요`
          : cta
            ? `오늘 ${num(today)}명이 왔고, ${num(cta.clicked)}명이 버튼을 눌렀어요`
            : stopOf(reach)
              ? `오늘 ${num(today)}명이 왔고, ${num(reach!.at(-1)!.seen)}명이 끝까지 봤어요`
              : `오늘 ${num(today)}명이 왔어요`}
        {stage !== "ready" && <span className="g-state">수집 중</span>}
      </h1>
      <p className="g-data-from">
        {name}
        <time dateTime={report.asOf}>
          {year}년 {month}월 {date}일 기준
        </time>
        {!waiting && <HowCounted />}
      </p>
      {report.journey?.summary && (
        <section className="g-brief">
          <h2>{report.journey.summary.mode === "basic" ? "오늘의 세 줄 요약" :
            report.journey.summary.mode === "sample" ? "오늘의 요약 · 모든 수치는 시연용 예시" : "오늘의 AI 요약"}</h2>
          {report.journey.summary.lines.map((line,i) => <p key={i}>{line.replace("추천 대상 버튼", () => {
            const target = report.journey?.steps.find(s => s.id === report.journey?.move);
            return target ? "‘" + target.name + "’ 버튼" : "버튼";
          })}</p>)}
        </section>
      )}
      {waiting && advice}
      <Chapter title={liveReport ? "최근 7일 동안 몇 명이 왔나요?" : "몇 명이 왔나요?"}
        right={!seenChapter && !buttonChapter ? pick : undefined}
      >
        <section className="g-stat g-visits">
          <h2>
            {waiting
              ? "아직 방문자가 없어요"
              : !prev
                ? `오늘 방문자는 ${num(today)}명이에요`
                : compared(today, prev)}
          </h2>
          <p>
            {waiting
              ? "첫 방문자가 오면 여기에 보여드려요."
              : !prev
                ? "전날 방문자가 없어 비교할 수 없어요."
                : "최근 7일 동안 하루에 몇 명이 방문했는지 보여드려요."}
          </p>
          {liveReport && !waiting && (
            <p className="g-count-note">방문 기록에 동의한 분만 집계해요. 이전 화면과 현재 화면을 모두 포함해요. 같은 브라우저로 하루에 여러 번 와도 한 명으로 세요.</p>
          )}
          {waiting ? (
            <Dates report={report} />
          ) : (
            <Visits report={report} stage={stage} />
          )}
        </section>
        {rangeDays &&
          (detail ? (
            <HourlyCard
              days={rangeDays}
              total={detail.totalVisitorDays}
              hourlyTotal={detail.hourlyVisitorDays}
              hourly={detail.hourly}
            />
          ) : (
            <DetailNotice
              days={rangeDays}
              error={detailError}
              onRetry={() => loadRange(rangeDays)}
            />
          ))}
        {!seenChapter && !buttonChapter && advice}
      </Chapter>
      {site && report.synthetic === false && report.baseRelease && (
        <JourneyPanel key={report.baseRelease + report.asOf} site={site}
          base={report.baseRelease} eligible={canAdvise(report)} today={report.journey} proposing={proposing || !!aiPending}
          onProposal={onProposal} />
      )}
      {seenChapter && (
        <Chapter title="어디까지 봤나요?" right={pick}>
          {waiting && !rangeDays ? (
            <Waiting
              labels={["끝까지 본 사람", "구간 감소 인원"]}
              list="페이지 반응"
            />
          ) : rangeDays && !detail ? (
            <DetailNotice
              days={rangeDays}
              error={detailError}
              onRetry={() => loadRange(rangeDays)}
            />
          ) : day && !(now.reach && now.reach.length > 1) ? (
            <NoRecord />
          ) : (
            now.reach &&
            now.reach.length > 1 && (
              <Parts
                reach={now.reach}
                // 숫자 줄은 전날과 비교할 수 있을 때만 둔다.
                facts={factsOf(now.reach, was?.reach)}
                days={rangeDays}
              />
            )
          )}
          {!waiting && advice}
        </Chapter>
      )}
      {buttonChapter && (
        <Chapter title="버튼은 몇 명이 눌렀나요?" right={!seenChapter && pick}>
          {waiting && !rangeDays ? (
            <Waiting labels={["버튼을 누른 사람"]} list="버튼 반응" />
          ) : rangeDays && !detail ? (
            <DetailNotice
              days={rangeDays}
              error={detailError}
              onRetry={() => loadRange(rangeDays)}
            />
          ) : day && !now.cta ? (
            <NoRecord />
          ) : (
            now.cta && <Press cta={now.cta} before={was?.cta} days={rangeDays} />
          )}
          {rangeDays && detail && (
            <ButtonsCard days={rangeDays} buttons={detail.buttons} />
          )}
          {!seenChapter && advice}
        </Chapter>
      )}
      {rangeDays && detail && (
        <ReleasesCard days={rangeDays} releases={detail.releases} />
      )}
      {site && <CreditPanel site={site} compact />}
      {/* 모은 기록이 없는 수집 중에는 그만 모으기를 권하지 않는다. */}
      {onStop && !waiting && (
        <button className="g-data-stop" type="button" onClick={onStop}>
          방문 기록 그만 모으기
        </button>
      )}
    </div>
  );
}
