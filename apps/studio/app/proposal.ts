import type { Block, Spec } from "@grigo/renderer";
import type { Proposal, Report } from "./api";
import { ctaOf, isExample } from "./example";

// 개선 시안 화면에 쓰는 말. 어느 사이트의 시안이 와도 응답 값에서 만든다.
const KIND: Record<string, string> = {
  heading: "제목",
  text: "안내 문구",
  button: "버튼",
  card: "카드",
};

// 페이지의 첫 제목을 사이트 이름으로 쓴다.
export const nameOfSite = (spec: Spec) =>
  spec.siteName ??
  spec.blocks.find((b) => b.type === "heading")?.text ??
  "내 사이트";

// 시안의 공개 번호. 기준 번호가 v1, v2 모양일 때만 안다.
export const versionsOf = (p: Proposal) => {
  const at = /^v(\d+)$/.exec(p.baseRelease ?? "")?.[1];
  return at ? ["V" + at, "V" + (Number(at) + 1)] : undefined;
};

export type Change = { name: string; from: string; to: string };

// 두 화면에서 달라진 점. 블록은 id로 짝을 맞춘다.
export function changesOf(current: Spec, candidate: Spec): Change[] {
  const before = new Map(current.blocks.map((b) => [b.id, b]));
  const after = new Map(candidate.blocks.map((b) => [b.id, b]));
  // 더하거나 뺀 블록 때문에 밀린 것은 옮긴 것으로 보지 않게 둘 다 있는 블록끼리 순서를 센다.
  const was = current.blocks.filter((b) => after.has(b.id)),
    now = candidate.blocks.filter((b) => before.has(b.id));
  const at = (list: Block[], id: string) => list.findIndex((b) => b.id === id);
  // 버튼이 있으면 버튼의 위아래로, 없으면 몇 번째인지로 말한다.
  const button = was.find((b) => b.type === "button");
  const side = (list: Block[], id: string) =>
    at(list, id) < at(list, button!.id) ? "위" : "아래";
  const crossed = button
    ? now.filter(
        (b) => b.id !== button.id && side(was, b.id) !== side(now, b.id),
      )
    : [];
  const list: Change[] = [];
  for (const b of candidate.blocks) {
    const old = before.get(b.id),
      name = KIND[b.type] ?? "내용";
    if (!old) list.push({ name, from: "없음", to: b.text });
    else if (old.text !== b.text)
      list.push({ name, from: old.text, to: b.text });
    if (!old) continue;
    if (crossed.includes(b))
      list.push({
        name: name + " 위치",
        from: `‘${button!.text}’ 버튼 ${side(was, b.id)}`,
        to: `‘${button!.text}’ 버튼 ${side(now, b.id)}`,
      });
    else if (!crossed.length && at(was, b.id) !== at(now, b.id))
      list.push({
        name: name + " 순서",
        from: at(was, b.id) + 1 + "번째",
        to: at(now, b.id) + 1 + "번째",
      });
  }
  for (const b of current.blocks)
    if (!after.has(b.id))
      list.push({ name: KIND[b.type] ?? "내용", from: b.text, to: "없음" });
  return list;
}

// about은 화면의 설명, said는 채팅에서 하는 말
export type Pitch = {
  title: string;
  reason: string;
  about: string;
  said: string;
};

// 제안의 제목과 근거. 제안 API가 아직 주지 않아 미리 준비한 시안의 말만 여기에 둔다.
// API에 생기면 PREPARED를 지우고 응답 값을 쓴다. 근거를 모르는 시안에는 숫자를 지어내지 않는다.
const PREPARED: Record<string, Omit<Pitch, "reason">> = {
  "hint-b-01": {
    title: "휴대폰에서 보이는 제목을 바꿔보세요",
    about: "무엇을 하는 수업인지 제목에서 바로 알려주는 시안이에요.",
    said: "휴대폰에서 보이는 제목을 바꾼 시안이에요.",
  },
};
export function pitchOf(p: Proposal, r: Report): Pitch {
  const count = changesOf(p.current, p.candidate).length,
    about = `지금 화면에서 ${count}곳을 바꾼 시안이에요.`;
  const ready = isExample(r) ? PREPARED[p.proposalId] : undefined,
    cta = ctaOf(r),
    today = r.dailyVisitors.at(-1) ?? 0;
  const missed = cta ? today - cta.seen : 0;
  return {
    title: "이렇게 바꿔 보세요",
    about,
    said: about,
    ...ready,
    reason:
      ready && missed > 0
        ? `방문자 ${today}명 중 ${missed}명은 신청 버튼을 보지 못했어요`
        : `지금 화면에서 ${count}곳이 바뀌어요`,
  };
}
