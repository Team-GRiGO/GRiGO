import { isSections, type Block, type Spec } from "@grigo/renderer";
import type { ExtraPage } from "./api";

const appearance = ["siteName", "theme", "tone", "font", "brandColor", "fill", "space", "set"] as const;
export const framing = (block: Block) => /^(SiteHeader|SiteFooter)/.test(block.type);

// packages/page_links.py와 같은 순서로 공통 영역에만 새 ID를 붙인다.
// 서버가 원본과 대조하는 초안은 그대로 두고 미리보기에만 적용한다.
export function sharedFrame(home: Spec, page: ExtraPage) {
  const spec = page.spec;
  if (!page.pageId || !isSections(home) || !isSections(spec)) return spec;
  const body = spec.blocks.filter((b) => !framing(b));
  const taken = new Set(body.map((b) => b.id));
  const frame = home.blocks.filter(framing);
  const reserved = new Set([...taken, ...frame.map((b) => b.id)]);
  let number = 0;
  const assigned = frame.map((block) => {
    if (!taken.has(block.id)) return block;
    let id = "shared_" + ++number;
    while (reserved.has(id)) id = "shared_" + ++number;
    return { ...block, id };
  });
  const moves = new Map<string, string>();
  function inherit(prefix: string) {
    const next = assigned.filter((b) => b.type.startsWith(prefix));
    spec.blocks.filter((b) => b.type.startsWith(prefix)).forEach((b, i) => {
      if (next[i]) moves.set(b.id, next[i].id);
    });
    return next;
  }
  const header = inherit("SiteHeader");
  const footer = inherit("SiteFooter");
  const result: Spec = { ...spec, blocks: [...header, ...body, ...footer] };
  for (const key of appearance) {
    delete result[key];
    if (home[key] !== undefined) Object.assign(result, { [key]: home[key] });
  }
  if (spec.links) result.links = spec.links.map((link) => {
    const target = link.target;
    if (target.kind !== "section") return link;
    const sectionId = moves.get(target.sectionId);
    return sectionId ? { ...link, target: { ...target, sectionId } } : link;
  });
  return result;
}
