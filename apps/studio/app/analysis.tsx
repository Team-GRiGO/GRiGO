import type { Report } from "./api";
import { funnel } from "./funnel";
import { Star } from "./logo";

const PROBLEMS: {
  key: keyof Report["incidents"];
  kind: string;
  text: string;
}[] = [
  {
    key: "CODE_FORMAT_INVALID",
    kind: "입력 오류",
    text: "신청 코드 형식이 맞지 않음",
  },
  { key: "PAGE_TIMEOUT", kind: "기술 장애", text: "페이지가 늦게 열림" },
  { key: "PAYMENT_FAILED", kind: "결제 실패", text: "결제가 승인되지 않음" },
];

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
// 전날과 비교한 말. before는 전날을 부르는 말이다.
const change = (today: number, prev: number, before: string) => {
  if (!prev) return "전날 방문자가 없어 비교할 수 없어요";
  const rate = Math.round(((today - prev) / prev) * 100);
  if (!rate) return before + "과 비슷해요";
  return `${before}보다 ${Math.abs(rate)}% ${rate > 0 ? "늘었어요" : "줄었어요"}`;
};

// 분석을 처음 열 때 채팅으로 하는 보고
export function briefing(r: Report) {
  const [today, prev] = lastTwo(r);
  const { month, date } = dayOf(r.asOf);
  return `반갑습니다. ${month}월 ${date}일 방문자는 ${today}명이에요. ${change(today, prev, "전날")}. 결제는 ${r.payments}건이에요. 신청 코드에서 ${r.incidents.CODE_FORMAT_INVALID}명이 막혔어요. 개선 시안도 보시겠어요?`;
}

// 현황, 문제, 해결 순서로 읽는 분석 화면
export function Analysis({
  report,
  onProposal,
}: {
  report: Report;
  onProposal: () => void;
}) {
  const [today, prev] = lastTwo(report);
  const { year, month, date } = dayOf(report.asOf);
  const days = report.dailyVisitors;
  const top = Math.max(...days, 1);
  const { steps, worst } = funnel(report);
  const problems = PROBLEMS.reduce((n, p) => n + report.incidents[p.key], 0);
  return (
    <div className="g-data">
      <h1>
        {today}명이 왔고, {report.payments}명이 결제했어요
      </h1>
      <p className="g-data-from">
        주말 코딩 클래스, {year}년 {month}월 {date}일 기준 합성 데이터
      </p>
      <section>
        <h2>사람들이 오고 있나요?</h2>
        <div className="g-visits">
          <p>
            <strong>{today}명</strong>
            {change(today, prev, `전날 ${prev}명`)}
          </p>
          <ol aria-label="최근 7일 방문자">
            {days.map((count, i) => (
              <li key={i}>
                <span>{count}</span>
                <i style={{ height: (100 * count) / top }} />
                <span>{dayOf(report.asOf, days.length - 1 - i).date}일</span>
              </li>
            ))}
          </ol>
        </div>
      </section>
      <section>
        <h2>신청까지 이어지나요?</h2>
        <p>
          방문자 {today}명 중 {steps[0].count}명이 신청을 시작했어요.
        </p>
        <div className="g-bars">
          {steps.map((s, i) => (
            <div className="g-bar" key={s.name}>
              <span>{s.name}</span>
              <i style={{ width: (100 * s.count) / steps[0].count + "%" }} />
              <b>{s.count}명</b>
              <small className={i === worst ? "worst" : undefined}>
                {s.left > 0 &&
                  `${s.left}명 나감 (${Math.round(s.rate * 100)}%)`}
              </small>
            </div>
          ))}
        </div>
      </section>
      <section>
        <h2>어디서 막히나요?</h2>
        <p>하루 동안 문제가 {problems}건 있었어요.</p>
        <ul className="g-problems">
          {PROBLEMS.map((p) => (
            <li key={p.key}>
              <span>{p.kind}</span>
              {p.text}
              <b>{report.incidents[p.key]}건</b>
            </li>
          ))}
        </ul>
      </section>
      <section className="g-advice">
        <Star />
        <div>
          <h2>신청 버튼 앞에 코드 예시를 보여주세요</h2>
          <p>
            코드 형식을 알려주는 시안이에요.
            <br />
            효과는 적용한 뒤에 확인할 수 있어요.
          </p>
        </div>
        <button
          className="g-btn g-btn--primary g-btn--lg"
          type="button"
          onClick={onProposal}
        >
          개선 시안 보기
        </button>
      </section>
    </div>
  );
}
