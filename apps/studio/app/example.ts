import demo from "../../../fixtures/demo.json";
import type { Reaction, Report } from "./api";

// 시연용 보고에만 쓰는 예시 값. 보고 API가 cta, reach, before, siteName을 주면 응답 값을 쓰고 이 파일을 지운다.
// 다른 사이트의 보고에 예시 숫자가 섞이지 않게 시연용 보고인지 먼저 확인한다.
export const isExample = (r: Report) => r.reportId === demo.b.reportId;

// 누른 사람이 본 사람보다 많으면 잘못 모인 기록이라 모르는 것으로 본다.
const sound = (cta: Reaction["cta"]) =>
  cta && cta.clicked <= cta.seen ? cta : undefined;

// 신청 버튼을 본 사람과 그중 누른 사람. 모르면 undefined
export const ctaOf = (r: Report) =>
  sound(r.cta ?? (isExample(r) ? demo.b.cta : undefined));

// 오늘과 전날의 페이지 반응. 서버가 하나라도 주면 예시를 섞지 않는다.
export const reactionOf = (
  r: Report,
): { today: Reaction; before?: Reaction } => {
  const from = !r.cta && !r.reach && isExample(r) ? demo.b : r;
  const { before } = from;
  return {
    today: { ...from, cta: sound(from.cta) },
    before: before && { ...before, cta: sound(before.cta) },
  };
};

export const siteNameOf = (r: Report) =>
  r.siteName ?? (isExample(r) ? demo.b.current.blocks[0].text : undefined);
