import type { Report } from "./api";

// 신청 단계의 합성 숫자. 보고 API에 단계별 인원이 생기면 이 파일을 지우고 응답 값을 쓴다.
// 코드 통과와 결제 완료는 보고서의 건수에서 구해 화면의 다른 숫자와 어긋나지 않게 한다.
const STARTED = 22,
  ENTERED = 16;

export const funnel = (r: Report) => {
  const steps = [
    { name: "신청 시작", count: STARTED },
    { name: "코드 입력", count: ENTERED },
    { name: "코드 통과", count: ENTERED - r.incidents.CODE_FORMAT_INVALID },
    { name: "결제 완료", count: r.payments },
  ].map((s, i, all) => {
    const left = i + 1 < all.length ? s.count - all[i + 1].count : 0;
    return { ...s, left, rate: s.count ? left / s.count : 0 };
  });
  const most = Math.max(...steps.map((s) => s.rate));
  // 가장 많이 나간 곳 하나만 강조한다.
  const worst = most > 0 ? steps.findIndex((s) => s.rate === most) : -1;
  return { steps, worst };
};
