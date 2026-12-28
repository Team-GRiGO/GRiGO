import { useState } from "react";
import type { Spec } from "@grigo/renderer";
import type { Reaction, Report } from "./api";
import { isExample, reactionOf, siteNameOf } from "./example";
import { Star } from "./logo";
import { nameOfSite } from "./proposal";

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
const lastTwo = (r: Report) => [
  r.dailyVisitors.at(-1) ?? 0,
  r.dailyVisitors.at(-2) ?? 0,
];
// 전날과 비교한 말
const change = (today: number, prev: number) => {
  if (!prev) return "전날 방문자가 없어 비교할 수 없어요";
  const rate = Math.round(((today - prev) / prev) * 100);
  if (!rate) return "전날과 비슷해요";
  return `전날보다 ${Math.abs(rate)}% ${rate > 0 ? "늘었어요" : "줄었어요"}`;
};

// 기록이 모인 정도. closed는 공개하지 않은 것, waiting은 공개했지만 방문자가 없는 것,
// first는 오늘 처음 방문자가 와서 비교할 날이 없는 것, off는 공개했지만 기록을 꺼 둔 것이다.
export type Stage = "closed" | "off" | "waiting" | "first" | "ready";
export const stageOf = (r: Report): Stage => {
  const days = r.dailyVisitors;
  if (!days.some(Boolean)) return "waiting";
  return days.at(-1) && !days.slice(0, -1).some(Boolean) ? "first" : "ready";
};

// 서버에 아직 기록이 없는 사이트의 보고. 모두 0명이고, 버튼이 없는 페이지는 버튼을 말하지 않는다.
export const emptyReport = (spec?: Spec): Report => ({
  reportId: "",
  asOf: new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" }),
  dailyVisitors: Array(7).fill(0),
  siteName: spec && nameOfSite(spec),
  cta: spec?.blocks.some((b) => b.type === "button")
    ? { seen: 0, clicked: 0 }
    : undefined,
});

// 다음 부분으로 넘어가지 않은 사람이 가장 많은 곳
function stopOf(reach: Reaction["reach"] = []) {
  let at = -1,
    count = 0;
  reach.forEach((part, i) => {
    const left = part.seen - (reach[i + 1]?.seen ?? part.seen);
    if (left > count) [at, count] = [i, left];
  });
  return at < 0 ? undefined : { at, count, name: reach[at].name };
}
const rateOf = (cta: Reaction["cta"]) =>
  cta?.seen ? Math.round((cta.clicked / cta.seen) * 100) : undefined;

type Fact = {
  // 이름이 길면 name만 줄이고 label은 남긴다.
  name?: string;
  label: string;
  value: number;
  unit: string;
  before?: number;
};
// 숫자 카드에 넣을 것. 서버가 주지 않은 숫자는 넣지 않는다.
function factsOf(r: Report): Fact[] {
  const { today, before } = reactionOf(r),
    { cta, reach } = today,
    stop = stopOf(reach),
    facts: Fact[] = [];
  // 한 화면에 다 들어오는 짧은 페이지는 모두가 끝까지 본 것으로 나와서 버튼만 보여준다.
  if (reach?.length && stop)
    facts.push({
      label: "끝까지 본 사람",
      value: reach.at(-1)!.seen,
      unit: "명",
      before: before?.reach?.at(-1)?.seen,
    });
  if (cta)
    facts.push({
      label: "버튼을 누른 사람",
      value: cta.clicked,
      unit: "명",
      before: before?.cta?.clicked,
    });
  if (stop) {
    // 전날과는 같은 부분끼리만 비교한다.
    const was = before?.reach,
      same = was?.[stop.at]?.name === stop.name && was[stop.at + 1];
    facts.push({
      name: stop.name,
      label: "에서 멈춘 사람",
      value: stop.count,
      unit: "명",
      before: same ? was![stop.at].seen - same.seen : undefined,
    });
  } else {
    const rate = rateOf(cta);
    if (rate !== undefined)
      facts.push({
        label: "버튼을 누른 비율",
        value: rate,
        unit: "%",
        before: rateOf(before?.cta),
      });
  }
  return facts;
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
  const seen = [
    stop && `${stop.name}까지 보고 ${stop.count}명이 멈췄어요.`,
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
          "개선 시안도 보시겠어요?",
        ]
  )
    .filter(Boolean)
    .join(" ");
}

// 막대가 가장 길 때의 높이(px). 첫날은 비교할 막대가 없어 낮게 그린다.
const DAY = 152,
  FIRST = 96;

// 최근 7일 방문자. 오늘만 색을 주고 전날과의 차이를 말풍선으로 보여준다.
function Visits({ report, stage }: { report: Report; stage: Stage }) {
  const days = report.dailyVisitors;
  const top = Math.max(...days, 1);
  const tall = (count: number) =>
    ((stage === "first" ? FIRST : DAY) * count) / top;
  return (
    <ol className="g-cols g-cols--days" aria-label="최근 7일 방문자">
      {days.map((count, i) => {
        const { month, date } = dayOf(report.asOf, days.length - 1 - i);
        const diff = i ? count - days[i - 1] : 0;
        const now = i === days.length - 1;
        // 아직 기록이 없는 날은 숫자 대신 짧은 선만 보여준다.
        if (stage !== "ready" && !count)
          return (
            <li key={i} className="none">
              <i />
              <span>{date}일</span>
            </li>
          );
        return (
          <li key={i} className={now ? "on" : undefined} tabIndex={0}>
            {now && diff !== 0 && stage === "ready" && (
              <>
                <em>
                  {diff > 0 ? "+" : "−"}
                  {Math.abs(diff)}명
                </em>
                <s style={{ bottom: tall(days[i - 1]) }} aria-hidden="true" />
              </>
            )}
            <b>{count}</b>
            <i style={{ height: tall(count) }} />
            <span>{date}일</span>
            {!now && (
              <small style={{ bottom: tall(count) }}>
                <strong>{count}명</strong>
                {!i
                  ? `${month}월 ${date}일`
                  : diff
                    ? `전날보다 ${Math.abs(diff)}명 ${diff > 0 ? "늘었어요" : "줄었어요"}`
                    : "전날과 같아요"}
              </small>
            )}
          </li>
        );
      })}
    </ol>
  );
}

// 제목과 설명은 왼쪽, 숫자는 오른쪽에 크게 보여주는 카드
function Facts({ facts, stage }: { facts: Fact[]; stage: Stage }) {
  if (!facts.length) return null;
  return (
    <ul className="g-facts" aria-label="페이지 반응">
      {facts.map(({ name, label, value, unit, before }) => {
        const diff = before === undefined ? undefined : value - before;
        return (
          <li key={label} className={value ? undefined : "none"}>
            <div>
              <span title={name && name + label}>
                {name && <i>{name}</i>}
                {label}
              </span>
              {stage === "waiting" ? (
                <small>모으고 있어요</small>
              ) : stage === "first" ? (
                <small>내일부터 비교해요</small>
              ) : diff === undefined ? null : diff ? (
                <small>
                  전날보다{" "}
                  <em>
                    {diff > 0 ? "+" : "−"}
                    {Math.abs(diff)}
                    {unit === "%" ? "%p" : unit}
                  </em>
                </small>
              ) : (
                <small>전날과 같아요</small>
              )}
            </div>
            <b>
              {value}
              {unit}
            </b>
          </li>
        );
      })}
    </ul>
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
          <button
            className="g-btn g-btn--primary g-btn--lg"
            type="button"
            onClick={onPublish}
          >
            사이트 공개하기
          </button>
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
        <button
          className="g-btn g-btn--primary g-btn--lg"
          type="button"
          onClick={onStart}
        >
          방문 기록 모으기
        </button>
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
        <button
          className="g-btn g-btn--primary g-btn--lg"
          type="button"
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
        </button>
      )}
    </>
  );
}

// 방문자, 페이지 반응, 다음에 할 일 순서로 읽는 분석 화면
export function Analysis({
  report,
  url,
  onProposal,
  onStop,
}: {
  report: Report;
  // 공개한 사이트 주소
  url?: string;
  onProposal: () => void;
  // 공개한 사이트에서만 넘긴다.
  onStop?: () => void;
}) {
  const [today, prev] = lastTwo(report);
  const { year, month, date } = dayOf(report.asOf);
  const stage = stageOf(report),
    { cta, reach } = reactionOf(report).today,
    name = siteNameOf(report);
  const facts: Fact[] =
    stage === "waiting"
      ? [
          "끝까지 본 사람",
          ...(cta ? ["버튼을 누른 사람"] : []),
          "중간에 멈춘 사람",
        ].map((label) => ({ label, value: 0, unit: "명" }))
      : factsOf(report);
  return (
    <div className="g-data">
      <h1>
        {stage === "waiting"
          ? "방문 기록을 모으고 있어요"
          : cta
            ? `${today}명이 왔고, ${cta.clicked}명이 버튼을 눌렀어요`
            : stopOf(reach)
              ? `${today}명이 왔고, ${reach!.at(-1)!.seen}명이 끝까지 봤어요`
              : `${today}명이 왔어요`}
        {stage !== "ready" && <span className="g-state">수집 중</span>}
      </h1>
      <p className="g-data-from">
        {name && name + ", "}
        {year}년 {month}월 {date}일 기준
        {(report.synthetic || isExample(report)) && " 합성 데이터"}
      </p>
      <section className="g-stat">
        <h2>
          {stage === "waiting"
            ? "아직 방문자가 없어요"
            : `오늘 방문자는 ${today}명이에요`}
        </h2>
        <p>
          {stage === "waiting" ? (
            "첫 방문자가 오면 여기에 보여드려요."
          ) : !prev ? (
            "전날 방문자가 없어 비교할 수 없어요."
          ) : today === prev ? (
            "전날과 같아요."
          ) : (
            <>
              전날보다 <b>{Math.abs(today - prev)}명</b>{" "}
              {today > prev ? "더" : "덜"} 왔어요.
            </>
          )}
        </p>
        <Visits report={report} stage={stage} />
      </section>
      <Facts facts={facts} stage={stage} />
      <section className="g-stat g-advice">
        <Star />
        {stage === "waiting" ? (
          <Share url={url} />
        ) : stage === "first" ? (
          <div>
            <h2>개선 제안은 조금 더 모인 뒤에 보여드릴게요</h2>
            <p>지금은 방문자가 적어 무엇을 고칠지 판단하기 어려워요.</p>
          </div>
        ) : (
          <>
            <div>
              {isExample(report) ? (
                <>
                  <p className="g-advice-why">
                    버튼까지 보게 하려면 이렇게 해보세요
                  </p>
                  <h2>휴대폰에서 보이는 제목을 바꿔보세요</h2>
                  <p>
                    지금 제목과 새 제목을 비교하는 시안이에요.
                    <br />
                    효과는 적용한 뒤에 확인할 수 있어요.
                  </p>
                </>
              ) : (
                <>
                  <h2>개선 시안을 확인해 보세요</h2>
                  <p>
                    지금 화면과 번갈아 보면서 비교할 수 있어요.
                    <br />
                    효과는 적용한 뒤에 확인할 수 있어요.
                  </p>
                </>
              )}
            </div>
            <button
              className="g-btn g-btn--primary g-btn--lg"
              type="button"
              onClick={onProposal}
            >
              개선 시안 보기
            </button>
          </>
        )}
      </section>
      {onStop && (
        <button className="g-data-stop" type="button" onClick={onStop}>
          방문 기록 그만 모으기
        </button>
      )}
    </div>
  );
}
