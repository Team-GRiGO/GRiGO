import { useState, useEffect } from "react";
import { offline } from "@grigo/renderer";
import {
  credits,
  saveChoice,
  type Choice,
  type Credits,
  type Action,
} from "./api";

const labels = { generate: "생성", edit: "AI 수정", recommend: "AI 추천" };
export function CreditPanel({
  site,
  compact = false,
}: {
  site: string;
  compact?: boolean;
}) {
  const [data, set] = useState<Credits>();
  const [status, note] = useState("");
  const [busy, wait] = useState(false);
  useEffect(() => {
    if (offline || !site) return;
    let live = true;
    credits(site).then(
      (value) => {
        if (live) set(value);
      },
      () => {
        if (live) note("사용 내역을 불러오지 못했어요.");
      },
    );
    return () => {
      live = false;
    };
  }, [site]);
  if (offline || !site) return null;
  if (!data) return <p role="status">{status || "사용 내역 확인 중…"}</p>;
  return (
    <details className="g-credits" open={!compact}>
      <summary>AI 사용량과 체험 잔액</summary>
      <p>직접 편집 · 조회 · 기존 시안 승인 무료</p>
      {(Object.keys(labels) as Action[]).map((action) => (
        <div key={action}>
          <strong>
            {labels[action]} {data.usage[action]}회
          </strong>{" "}
          ·{" "}
          {data.remaining[action] === null
            ? "차감 없음"
            : "계정 체험 잔여 " + data.remaining[action] + "회"}
        </div>
      ))}
      {!compact && (
        <>
          <p>월 사이트 유지비와 기능별 요금은 산정 전이에요.</p>
          <details>
            <summary>최근 작업 내역</summary>
            {!data.history.length && <p>아직 작업 내역이 없어요.</p>}
            {data.history.map((h, i) => (
              <p key={i}>
                {new Date(h.at * 1000).toLocaleString("ko-KR")} ·{" "}
                {labels[h.action]} ·{" "}
                {h.saved
                  ? h.trial
                    ? "저장 완료 · 1회 차감"
                    : h.price ? `저장 완료 · ${h.price}크레딧 차감` : "저장 완료 · 무료"
                  : h.trial
                    ? "변경 없음·실패·취소 · 1회 복구"
                    : h.price ? `미저장 · ${h.price}크레딧 복구` : "미저장 · 무료"}
                {h.calls?.map((call, j) => (
                  <small style={{ display: "block" }} key={j}>
                    {call.model} · {call.attempt}차 · 입력{" "}
                    {call.input ?? "미확인"} / 출력 {call.output ?? "미확인"}{" "}
                    토큰 · 이미지 {call.images}개
                  </small>
                ))}
              </p>
            ))}
          </details>
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              const form = new FormData(e.currentTarget);
              wait(true);
              try {
                await saveChoice(site, {
                  unit: form.get("unit") as Choice["unit"],
                  reason: String(form.get("reason")).trim(),
                });
                note("의견을 저장했어요.");
              } catch {
                note(
                  "저장하지 못했어요. 입력 내용을 확인하고 다시 시도해 주세요.",
                );
              } finally {
                wait(false);
              }
            }}
          >
            <label>
              선호하는 과금 방식{" "}
              <select
                name="unit"
                defaultValue={data.preference?.unit ?? ""}
                required
              >
                <option disabled value="">
                  선택
                </option>
                <option value="task">작업 건별</option>
                <option value="month">월 단위</option>
              </select>
            </label>
            <input
              aria-label="선택 이유"
              required
              maxLength={200}
              name="reason"
              placeholder="선택 이유"
              defaultValue={data.preference?.reason}
            />
            <button className="g-btn" disabled={busy}>
              의견 저장
            </button>
            <span role="status">{status}</span>
          </form>
        </>
      )}
    </details>
  );
}
