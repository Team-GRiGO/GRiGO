import { textOf, type Block, type Spec } from "@grigo/renderer";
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

// 사이트 이름을 바꾼 페이지. 푸터의 "© 이전 이름"도 함께 바꾼다. 이름이 짧아도 다른 낱말은 건드리지 않는다.
export function renameSite(spec: Spec, siteName: string): Spec {
  const old = spec.siteName;
  return {
    ...spec,
    siteName,
    blocks: spec.blocks.map((b) => {
      const line = b.props?.copyright;
      if (!old || typeof line !== "string") return b;
      const copyright = line.replace("© " + old, () => "© " + siteName);
      // 서버는 400자를 넘는 문구를 거절한다.
      return copyright.length > 400 ? b : { ...b, props: { ...b.props, copyright } };
    }),
  };
}

// 시안의 공개 번호. 기준 번호가 v1, v2 모양일 때만 안다.
export const versionsOf = (p: Proposal) => {
  const at = /^v(\d+)$/.exec(p.baseRelease ?? "")?.[1];
  return at ? ["V" + at, "V" + (Number(at) + 1)] : undefined;
};

export type Change = { name: string; from: string; to: string };

// v2 섹션의 제목은 props.title 또는 props.heading.title에 들어 있다.
const label = (block: Block) => block.props ? "섹션 제목" : KIND[block.type] ?? "내용";
const wording = (block: Block) => textOf(block) || "제목 없음";

// 두 화면에서 달라진 점. 블록은 id로 짝을 맞춘다.
export function changesOf(current: Spec, candidate: Spec): Change[] {
  const before = new Map(current.blocks.map((b) => [b.id, b]));
  const after = new Map(candidate.blocks.map((b) => [b.id, b]));
  // 더하거나 뺀 블록 때문에 밀린 것은 옮긴 것으로 보지 않게 둘 다 있는 블록끼리 순서를 센다.
  const was = current.blocks.filter((b) => after.has(b.id)),
    now = candidate.blocks.filter((b) => before.has(b.id));
  const at = (list: Block[], id: string) => list.findIndex((b) => b.id === id);
  // 하나를 멀리 옮기면 그 사이의 블록도 모두 자리가 밀린다. 순서가 그대로인 가장 긴 묶음을 두고
  // 나머지만 옮긴 것으로 말한다. 길이가 같으면 버튼이 있는 묶음을 고른다.
  const button = was.find((b) => b.type === "button");
  const size = (list: Block[]) =>
    list.length + (button && list.some((b) => b.id === button.id) ? 0.5 : 0);
  const longest = (runs: Block[][]) =>
    runs.reduce((a, b) => (size(b) > size(a) ? b : a), []);
  const runs: Block[][] = [];
  for (const b of now)
    runs.push([
      ...longest(
        runs.filter((run) => at(was, run.at(-1)!.id) < at(was, b.id)),
      ),
      b,
    ]);
  const kept = new Set(longest(runs).map((b) => b.id));
  const moved = now.filter((b) => !kept.has(b.id));
  // 버튼을 넘어간 것 하나면 버튼의 위아래로, 아니면 바로 위에 있는 글로 말한다.
  const side = (list: Block[], id: string) =>
    at(list, id) < at(list, button!.id) ? "위" : "아래";
  const crossed =
    moved.length === 1 &&
    button &&
    kept.has(button.id) &&
    side(was, moved[0].id) !== side(now, moved[0].id);
  const place = (list: Block[], id: string) => {
    if (crossed) return `‘${wording(button)}’ 버튼 ${side(list, id)}`;
    const above = list
      .slice(0, at(list, id))
      .filter((b) => kept.has(b.id))
      .at(-1);
    if (!above) return "맨 위";
    const text = wording(above);
    return `‘${text.length > 20 ? text.slice(0, 20) + "…" : text}’ 아래`;
  };
  const list: Change[] = [];
  for (const b of candidate.blocks) {
    const old = before.get(b.id),
      name = label(b);
    if (!old) list.push({ name, from: "없음", to: wording(b) });
    else if (textOf(old) !== textOf(b))
      list.push({ name, from: wording(old), to: wording(b) });
    if (moved.includes(b))
      list.push({
        name: name + " 위치",
        from: place(was, b.id),
        to: place(now, b.id),
      });
  }
  for (const b of current.blocks)
    if (!after.has(b.id))
      list.push({ name: label(b), from: wording(b), to: "없음" });
  return list;
}

// about은 화면의 설명, said는 채팅에서 하는 말
export type Pitch = {
  title: string;
  reason: string;
  about: string;
  said: string;
};

// 제안의 제목과 근거. AI가 만든 시안은 응답 값을 쓰고, 미리 준비한 시안의 말만 여기에 둔다.
// 근거를 모르는 시안에는 숫자를 지어내지 않는다.
const PREPARED: Record<string, Omit<Pitch, "reason">> = {
  "legacy-b-01": {
    title: "신청 코드 예시를 버튼 위에 보여 주세요",
    about: "신청하기 전에 코드 예시와 하이픈 위치를 볼 수 있도록 안내를 옮긴 시안이에요.",
    said: "신청 버튼 위로 코드 안내를 옮기고 예시를 넣었어요.",
  },
  "hint-b-01": {
    title: "휴대폰에서 보이는 제목을 바꿔보세요",
    about: "무엇을 하는 수업인지 제목에서 바로 알려주는 시안이에요.",
    said: "휴대폰에서 보이는 제목을 바꾼 시안이에요.",
  },
};
export function pitchOf(p: Proposal, r: Report): Pitch {
  if (p.title && p.reason && p.about)
    return { title: p.title, reason: p.reason, about: p.about, said: p.about };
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
