import { useState } from "react";
import { periodJourney, type Journey } from "./api";

const ranges = [
  [1, "오늘"],
  [0, "어제"],
  [7, "최근 7일"],
  [30, "최근 30일"],
] as const;
const names: Record<string, string> = {
  mobile: "모바일",
  desktop: "데스크톱",
  direct: "직접 방문 또는 출처 미확인",
  external: "다른 사이트의 링크",
  internal: "같은 웹 주소에서 이동",
  google: "구글", naver: "네이버", kakao: "카카오·다음",
  instagram: "인스타그램", youtube: "유튜브", facebook: "페이스북",
  new: "최근 30일 내 첫 방문", returning: "다시 연 방문",
  unknown: "미확인",
};
function rate(value: number, total: number) {
  return total
    ? ((100 * value) / total).toLocaleString("ko-KR", {
        maximumFractionDigits: 1,
      }) + "%"
    : "—";
}

function Distribution({
  title,
  counts,
  total,
}: {
  title: string;
  counts: Record<string, number>;
  total: number;
}) {
  return (
    <section>
      <h3>{title}</h3>
      {Object.entries(counts)
        .sort((a, b) => b[1] - a[1])
        .map(([key, n]) => (
          <div key={key} className="g-channel">
            <span>{names[key]}</span>
            <b>
              {n}회 · {rate(n, total)}
            </b>
            <div>
              <i style={{ width: rate(n, total) }} />
            </div>
          </div>
        ))}
    </section>
  );
}

export function JourneyPanel({
  site,
  base,
  today,
  onProposal,
  proposing,
}: {
  site: string;
  base: string;
  today?: Journey;
  onProposal: () => void;
  proposing: boolean;
}) {
  const [range, select] = useState(1);
  const [past, set] = useState<Journey | null>(null);
  const [state, status] = useState<"ready" | "loading" | "failed">("ready");
  const data = range === 1 ? today : past;
  const target = data?.steps.find(
    (step) => step.id === data.move && step.action === "click",
  );
  const bySection = data?.sectionBased;
  const buttons = data?.steps.some((step) => step.action === "click");
  const links = data?.steps.some((step) => step.action === "outbound");
  const action =
    buttons && links ? "버튼이나 외부 링크" : links ? "외부 링크" : "버튼";
  async function choose(days: number) {
    select(days);
    if (days === 1) {
      status("ready");
      return;
    }
    status("loading");
    try {
      set(await periodJourney(site, base, days));
      status("ready");
    } catch {
      status("failed");
    }
  }
  return (
    <section className="g-chapter g-journey">
      <header>
        <h2>방문한 뒤 무엇을 했나요?</h2>
        <div className="g-pick" role="group" aria-label="방문 행동 기간">
          {ranges.map(([days, label]) => (
            <button
              type="button"
              key={days}
              disabled={state === "loading"}
              aria-pressed={days === range}
              onClick={() => choose(days)}
            >
              {label}
            </button>
          ))}
        </div>
      </header>
      {state === "ready" && data?.receivedCount != null && (
        <section className="g-path-step">
          <strong>신청이 {data.receivedCount.toLocaleString("ko-KR")}건 접수됐어요.</strong>
          <p>{data.start}{data.start !== data.end && " – " + data.end} · 한국 시간</p>
          <p>현재 공개된 화면에서 접수가 완료된 건수예요. 방문 기록 수집에 동의하지 않은 신청도 포함해요.</p>
        </section>
      )}
      {state === "loading" ? (
        <p role="status">선택한 기간의 기록을 불러오고 있어요.</p>
      ) : state === "failed" ? (
        <p role="alert">
          기록을 불러오지 못했어요. 대시보드를 다시 열어 주세요.
        </p>
      ) : !data?.visits ? (
        <div className="g-path-step">
          <strong>
            지금 공개된 화면에 {range === 1 ? "오늘" : "이 기간의"} 방문 기록이
            아직 없어요.
          </strong>
          <p>
            위 그래프에는 이전 화면을 본 사람도 포함돼요. 새 화면에서 방문 기록
            수집에 동의한 분이 페이지를 열면 여기에서 반응을 볼 수 있어요.
          </p>
        </div>
      ) : (
        <>
          <p className="g-range">
            {data.start} {data.start !== data.end && "– " + data.end} · 한국
            시간 · 지금 공개된 화면만 표시
          </p>
          <p>
            여기서는 페이지를 열 때마다 방문 1회로 세요. 한 사람이 세 번 열면
            방문은 3회예요.
          </p>
          {data.limited && <p role="status">이 기간에 하루 수집 한도를 채운 날이 있어요. 이후 기록이 빠질 수 있어 수치는 참고용으로만 봐 주세요.</p>}
          <div className="g-kpis">
            {[
              ["페이지를 연 횟수", data.visits],
              ["한 구간이 5초 이상 화면에 뜬 방문", data.engaged],
              ...(buttons || links ? [["클릭한 방문", data.clicked]] : []),
            ].map(([label, n]) => (
              <div key={label}>
                <span>{label}</span>
                <strong>{n.toLocaleString()}회</strong>
              </div>
            ))}
          </div>
          {target && (
            <div className="g-path-step">
              <strong>‘{target.name}’ 버튼을 조금 더 위에 놓아 볼까요?</strong>
              <p>
                {target.seen > 0 && <>버튼이 보인 {target.seen}회 중 {target.clicked}회 눌렀어요. <b>클릭률 {rate(target.clicked,target.seen)}</b>예요. </>}
                방문 {data.visits}회 중 {data.visits - target.seen}회는 이
                버튼이 화면에 보이지 않았어요. 위치를 바꾸면 더 많은 사람이 볼
                수 있어요.
              </p>
              <button
                className="g-btn g-btn--primary g-btn--lg"
                disabled={proposing}
                onClick={onProposal}
              >
                개선 시안 보기
              </button>
            </div>
          )}
          <div className="g-sources">
            <Distribution
              title="어디에서 들어왔나요?"
              counts={data.sources}
              total={data.visits}
            />
            <Distribution
              title="어떤 기기로 봤나요?"
              counts={data.devices}
              total={data.visits}
            />
          </div>
          <p>브라우저가 알려 준 직전 사이트를 기준으로 해요. 앱이나 링크에서 출처를 보내지 않으면 직접 방문과 구분할 수 없어요.</p>
          {data.audience && (
            <>
              <Distribution title="다시 찾아온 방문은 얼마나 되나요?" counts={data.audience} total={data.visits} />
              <p>같은 브라우저에서 최근 30일 안에 다시 열면 재방문으로 세요. 새로고침도 포함돼요. 이전 기록을 지우면 첫 방문으로 표시될 수 있어요.</p>
            </>
          )}
          {!!data.routes?.length && (
            <section>
              <h3>어떤 순서로 둘러봤나요?</h3>
              <p>한 페이지에서 구간이 처음 보이거나 버튼·링크를 처음 누른 순서예요. 자주 나온 흐름을 최대 5개까지 보여 드려요.</p>
              {data.routes.map(({count, events},i) => (
                <div className="g-route" key={i}>
                  <span>{events.map(({type,id}) => {
                    const step = data.steps.find(step => step.id === id);
                    const name = step?.name ?? "구간";
                    const label = name.length > 14 ? name.slice(0,14) + "…" : name;
                    if (type === "click") return "‘" + label + "’ 클릭";
                    if (type === "outbound") return "‘" + label + "’ 외부 링크 클릭";
                    return "‘" + label + "’ 화면에 표시";
                  }).join(" → ")}</span>
                  <b>{count}회</b>
                </div>
              ))}
            </section>
          )}
          {data.exposed > 0 && (
            <section className="g-stat g-press">
              <div>
                <h3>
                  {bySection ? "버튼이나 링크를 얼마나 자주 눌렀나요?" : "버튼을 본 뒤 얼마나 자주 눌렀나요?"}
                </h3>
                <p className="g-press-rate">
                  <b>{rate(data.clicked, data.exposed)}</b>
                </p>
                <p>
                  {action}{links ? "가" : "이"}{bySection ? " 있는 구간이" : ""} 화면에 나타난 {data.exposed}회 중 {data.clicked}회 클릭했어요.
                  여러 번 눌러도 한 방문에서 한 번만 세요.
                  {bySection && " 같은 구간 안의 클릭은 합쳐서 세기 때문에 개별 버튼의 클릭률은 알 수 없어요."}
                </p>
              </div>
              <div
                className="g-ring"
                aria-hidden="true"
                style={
                  {
                    "--p": (100 * data.clicked) / data.exposed + "%",
                  } as React.CSSProperties
                }
              >
                <span>
                  <small>화면에 보인 방문</small>
                  <b>{data.exposed}회</b>
                </span>
              </div>
            </section>
          )}
          <h3>어디까지 봤나요?</h3>
          <p>
            각 부분이 화면에 나타난 방문의 비율이에요. 실제로 읽었는지는 알 수 없어요.
          </p>
          <details>
            <summary>어떻게 세나요?</summary>
            <p>해당 부분의 절반 이상이 나타나거나 화면 높이의 절반 이상을 채우면 한 방문당 한 번 세요.</p>
          </details>
          {data.steps.map((step) => (
            <details className="g-step" key={step.id + step.action}>
              <summary>
                <span>{step.name}</span>
                <b>{rate(step.seen, data.visits)}</b>
                <div>
                  <i style={{ width: rate(step.seen, data.visits) }} />
                </div>
                <small>
                  {step.seen === data.visits
                    ? `방문 ${data.visits}회 모두 이 부분이 화면에 나타났어요.`
                    : step.seen
                      ? `이 부분이 화면에 나타난 건 전체 ${data.visits}회 중 ${step.seen}회예요.`
                      : "이 부분이 화면에 나타난 기록이 없어요."}
                </small>
                <small>
                  5초 이상 화면에 표시된 횟수는 {step.active}회예요.
                </small>
                {step.action !== "read" && (
                  <small>
                    {step.action === "click" ? "버튼 클릭" : "외부 링크 클릭"} ·{" "}
                    {step.seen
                      ? `${step.seen}회 중 ${step.clicked}회 (${rate(step.clicked, step.seen)})`
                      : "아직 계산할 수 없어요"}
                  </small>
                )}
              </summary>
              <p>
                {step.advice}{" "}
                {step.action !== "read" &&
                  "누른 뒤 실제로 신청이나 구매를 마쳤는지는 알 수 없어요."}
              </p>
            </details>
          ))}
          {data.comparison && (
            <div className="g-path-step">
              <strong>
                버튼 위치 변경 전후 · {data.comparison.day}과 오늘
              </strong>
              {!data.comparison.groups.length && (
                <p>
                  같은 종류의 기기로 같은 경로에서 온 방문이 두 날짜에 각각 30회
                  이상 모이면 비교해요.
                </p>
              )}
              {data.comparison.groups.map((g) => (
                <p key={g.device + g.source}>
                  {names[g.device]} · {names[g.source]} · 버튼이 보인 비율{" "}
                  {rate(g.seenBefore, g.before)} → {rate(g.seenAfter, g.after)}{" "}
                  ({g.seenBefore}/{g.before} → {g.seenAfter}/{g.after})
                </p>
              ))}
            </div>
          )}
          <p className="g-range">
            가격이나 예약 조건을 바꾸려면 방문 기록과 함께 고객 문의와 리뷰도
            확인해 주세요.
          </p>
        </>
      )}
    </section>
  );
}
