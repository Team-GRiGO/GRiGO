import type { CSSProperties } from "react";
import type { Block, Spec } from "./index";

export const isHex = (value: unknown): value is `#${string}` =>
  typeof value === "string" && /^#[0-9a-f]{6}$/i.test(value);

const channels = (hex: string) =>
  [1, 3, 5].map((start) => parseInt(hex.slice(start, start + 2), 16));
function shade(hex: string, ratio: number, base: number) {
  return "#" + channels(hex).map((value) =>
    Math.round(value * ratio + base * (1 - ratio)).toString(16).padStart(2, "0"),
  ).join("");
}

// 상대 휘도에서 검정과 흰색의 대비가 같아지는 지점을 기준으로 더 잘 보이는 색을 쓴다.
export function inkFor(hex: string) {
  const [r, g, b] = channels(hex).map((n) => {
    const c = n / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b >= Math.sqrt(0.0525) - 0.05
    ? "#000" : "#fff";
}
export function actionColors(value: string) {
  const color = isHex(value) ? value : "#17181c";
  return { "--apply": color, "--apply-ink": inkFor(color) } as CSSProperties;
}
export function backgroundOf(value?: Block["background"], brand?: string) {
  if (value === "white") return "#ffffff";
  if (value === "gray") return "#f5f5f5";
  if (value === "tint") return shade(isHex(brand) ? brand : "#1a1a1a", 0.12, 255);
  return isHex(value) ? value : undefined;
}

// 스튜디오·시안·공개 화면에서 같은 컴포넌트의 색 변수만 바꾼다.
export function paintSections(doc: Document, spec: Spec) {
  const brand = spec.brandColor;
  const page = doc.querySelector<HTMLElement>(".site-page");
  if (!page) return;
  // 안내형의 대표 색과 섹션 배경은 section-page.js가 안내형 규칙대로 넣는다.
  if (spec.set === "guide") return;
  // 템플릿의 색은 section-page.js가 시안대로 넣는다.
  if (isHex(brand) && !spec.set) {
    page.style.setProperty("--site-color-on-action", inkFor(brand));
    page.style.setProperty("--site-color-on-band", inkFor(shade(brand, 0.82, 0)));
    page.style.setProperty("--site-color-hero-action", brand);
    page.style.setProperty("--site-color-on-hero-action", inkFor(brand));
    page.dataset.brand = "true";
  }
  const byId = new Map(spec.blocks.map((block) => [block.id, block]));
  for (const section of page.querySelectorAll<HTMLElement>("[data-block]")) {
    const bg = backgroundOf(byId.get(section.dataset.block!)?.background, brand);
    if (!bg) continue;
    const ink = inkFor(bg);
    section.style.background = bg;
    section.style.color = ink;
    section.style.setProperty("--site-color-band", bg);
    section.style.setProperty("--site-color-on-band", ink);
    section.style.setProperty("--site-color-muted", ink);
    section.style.setProperty("--site-color-text", ink);
    section.style.setProperty("--site-color-card", ink === "#fff" ? "#141414" : "#fff");
    section.style.setProperty("--site-color-surface", shade(bg, 0.96, ink === "#fff" ? 255 : 0));
    section.dataset.painted = "true";
  }
}
