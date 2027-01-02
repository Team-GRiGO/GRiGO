// 섹션 페이지를 그리는 iframe 안에서 돈다. scripts/sync-components.mjs가 받은 화면 코드 옆(/sections/page.js)에 둔다.
// sections.tsx가 show()를 부르고, 누르거나 고친 일은 on의 함수로 알려준다.
import lengths from "./lengths.js";
import { render } from "./review/render.js";
import { fonts, start } from "./start.js";

// 안내형만 쓰는 파일이다. 없거나 못 불러와도 다른 페이지는 그린다.
const { guideBlock, guidePoint } = await import("./review/parts.js").catch(() => ({}));

const FIXED = /^(SiteHeader|SiteFooter|Hero|SlideHero)/; // 자리를 바꾸지 않는 섹션
// 대표 색 하나에서 나머지 색을 만든다.
const COLORS = {
  action: "var(--brand)",
  star: "var(--brand)",
  "head-1": "var(--brand)",
  "head-2": "color-mix(in srgb, var(--brand) 82%, #000)",
  "head-3": "color-mix(in srgb, var(--brand) 64%, #000)",
  band: "color-mix(in srgb, var(--brand) 82%, #000)",
  surface: "color-mix(in srgb, var(--brand) 5%, #fff)",
  line: "color-mix(in srgb, var(--brand) 18%, #fff)",
  banner: "color-mix(in srgb, var(--brand) 14%, #fff)",
  placeholder: "color-mix(in srgb, var(--brand) 26%, #fff)",
};
// 사진형 템플릿의 시안 색. brandColor가 이 셋 중 하나면 시안 그대로, 다른 색이면 버튼 같은 포인트만 바꾼다.
const PHOTO = {
  "on-band": "#FFFFFF", "on-action": "#FFFFFF", bg: "#FFFFFF", text: "#0E1116", muted: "#4C535D",
  line: "#E3E6EA", surface: "#F4F6F8", card: "#FFFFFF", placeholder: "#D5D9DF",
  band: "#0E1116", action: "#0E1116", "head-1": "#0E1116", "head-2": "#D42906", "head-3": "#4C535D",
  star: "#F04A00", banner: "#F4F6F8",
};
const PHOTO_LOOKS = {
  "#0E1116": {},
  "#1A3DFF": { band: "#1A3DFF", action: "#1A3DFF", "head-1": "#1A3DFF", "head-3": "#0E1116", banner: "#EEF1FF", "hero-action": "#1A3DFF", "on-hero-action": "#FFFFFF" },
  "#F04A00": { action: "#F04A00", "head-3": "#F04A00", banner: "#FFE1D6", "hero-action": "#F04A00", "on-hero-action": "#FFFFFF" },
};
// 쨍한 색과 짙은 색 위에는 흰 글자, 흰 글자가 안 보이는 밝은 색 위에는 검은 글자를 쓴다.
function inkOn(hex) {
  const [r, g, b] = [1, 3, 5]
    .map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 1.05 / (0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05) >= 3 ? "#FFFFFF" : PHOTO.text;
}
function colorsOf(spec) {
  const own = /^#[a-f0-9]{6}$/i.test(spec.brandColor) && spec.brandColor.toUpperCase();
  if (spec.set === "guide") return false;
  if (spec.set === "photo")
    return {
      ...PHOTO,
      ...(PHOTO_LOOKS[own || "#0E1116"] ?? {
        action: own, "head-1": own, "head-3": own, "hero-action": own, "on-action": inkOn(own), "on-hero-action": inkOn(own),
      }),
    };
  return own && COLORS;
}
// ---------------------------------------------------------------- 안내형
const GUIDE_COLOR = "#3182F6"; // 확정한 화면의 색. 이 색이면 대표 색을 따로 입히지 않는다
const GUIDE_AT = { GuideRow: "row-1", GuideCompare: "compare", GuideReviews: "reviews", GuideBand: "band" };
const APPLY = { page: "apply" };
// 카드가 가리키는 설명 줄. 지운 줄이면 없는 자리(row-0)가 되어 build()가 링크를 뺀다.
const rowOf = (card) => ({
  hash: `row-${spec.blocks.filter((b) => b.type === "GuideRow").findIndex((b) => b.id === card.row) + 1}`,
});
// 주소는 build()가 바꾼다. 여기서 요소를 만들면 바꾸기 전 주소로 사진을 부른다.
const guidePhoto = (id) => `<img src="assets/${id.replace(/^asset_|[^\w-]/g, "")}.svg" alt="">`;
const guideDraw = {
  SiteHeader: (p) => {
    const hero = spec.blocks.find((b) => b.type === "HeroPicks");
    return guideBlock.header(
      {
        menu: p.menu.map((m) => ({ label: m.label, to: { hash: GUIDE_AT[m.target] } })),
        button: { label: hero?.props.notice.label ?? "신청하기", to: APPLY },
      },
      { siteName: spec.siteName },
    );
  },
  HeroPicks: (p, background) =>
    guideBlock.notice({ ...p.notice, to: APPLY }) +
    guideBlock.hero({ ...p, background, cards: p.cards.map((c) => ({ ...c, to: rowOf(c) })) }),
  GuideRow: (p, background, at) =>
    guideBlock.row({ ...p, background, link: { ...p.link, to: APPLY } }, { at, photo: guidePhoto }),
  GuideCompare: (p, background) =>
    guideBlock.compare({ ...p, background, cards: p.cards.map((c) => ({ y: 50, ...c, to: APPLY })) }, { photo: guidePhoto }),
  GuideReviews: (p, background) => guideBlock.reviews({ ...p, background }, { photo: guidePhoto }),
  GuideBand: (p, background) => guideBlock.band({ ...p, background, to: APPLY }),
  SiteFooter: (p, background) => {
    const hero = spec.blocks.find((b) => b.type === "HeroPicks");
    const names = { terms: "이용약관", privacy: "개인정보처리방침", refund: "환불 규정" };
    return guideBlock.footer({
      background,
      name: spec.siteName,
      columns: [
        { title: "서비스", links: (hero?.props.cards ?? []).map((c) => ({ label: c.title.replace(/\n/g, " "), to: rowOf(c) })) },
        { title: "문의", links: [{ label: hero?.props.notice.label ?? "신청하기", to: APPLY }] },
      ],
      company: p.copyright ?? spec.siteName,
      info: [p.notice, p.business].filter(Boolean).map((text) => ({ text })),
      terms: p.links.map((x) => names[x]).filter(Boolean),
    });
  },
};
function guideSections(blocks) {
  return blocks
    .map((b) => {
      const at = spec.blocks.filter((x) => x.type === "GuideRow").indexOf(b);
      return guideDraw[b.type](b.props, b.background, Math.max(at, 0));
    })
    .join("")
    .replaceAll("../assets/graphic-set/images/", "/sections/graphics/")
    .replaceAll('href="#" data-action="open-home"', 'href="#top"');
}
const css = document.createElement("style");
css.textContent = `
body { margin: 0; }
.site-page { --site-font: "Pretendard Variable", Pretendard, "Apple SD Gothic Neo", "Malgun Gothic", sans-serif; }
/* 실제 사진을 넣은 첫 화면은 글이 읽히게 어둡게 하거나 옅게 한다. */
.site-hero-full__bg img:is([src*="/photos/"],[data-upload]) { filter: brightness(0.55); }
.site-hero-screen:not(.site-hero-screen--photo) .site-hero-screen__bg:has(img:is([src*="/photos/"],[data-upload])) { opacity: 0.18; }
[data-painted] :is(.site-hero-screen__bg,.site-hero-full__bg) { opacity: 0.18; }
[data-painted] :is(.site-hero-screen__bg,.site-hero-full__bg)::after { background: none; }
[data-brand] :is(.site-hero-full,.site-band--brand-photo,.site-band--cover):not([data-painted]) { --site-color-on-band: #fff; }
[data-painted]:is(.site-band--brand-photo,.site-band--cover,.site-contact-band--photo)::after {
  background: color-mix(in srgb, var(--site-color-band) 75%, transparent);
}
[data-painted].site-band--brand-photo .site-brand-hero__panel { background: var(--site-color-band); }
[data-brand] .site-button--hero { box-shadow: 0 0 0 1px currentColor; }
/* 어두운 띠 위의 버튼. 고정한 컴포넌트 버전에는 없는 규칙이라 최신 photo-set.css와 같게 둔다. */
[data-site-set="photo"] .site-ps-end:not(.site-ps-end--plain) .site-ps-button {
  background: var(--site-color-hero-action, var(--site-color-on-band));
  color: var(--site-color-on-hero-action, var(--site-color-band));
}
/* 회색 구역이 이어지면 둘째를 흰색으로 나눈다. */
:where(.site-section--surface) + .site-section--surface { background: var(--site-color-bg); }
.site-logo { text-decoration: none; }
/* 방문자 로그인은 아직 없다. */
.site-login { display: none; }
.edit [data-block] { cursor: pointer; }
.edit[data-tool="text"] [data-block] { cursor: text; }
.edit [data-block]:hover { outline: 1px solid rgba(17, 18, 22, 0.2); outline-offset: -1px; }
.edit [data-block].picked, .edit [data-block]:focus-visible { outline: 3px solid #caf301; outline-offset: -3px; box-shadow: inset 0 0 0 4px rgba(17, 18, 22, 0.35); }
.edit [data-block] [data-block] { outline: none; box-shadow: none; }
.edit [data-block].over { outline: 3px dashed #1fa8f5; outline-offset: -3px; }
.fixing { outline: 3px solid #1fa8f5; outline-offset: -3px; }
[contenteditable] { outline: 2px solid #caf301; outline-offset: 3px; cursor: text; }
.move { position: absolute; right: 12px; z-index: 50; padding: 6px 12px; border: 0; border-radius: 8px; background: #111216; color: #fff; font: 600 13px/1.4 sans-serif; cursor: grab; }
@media (prefers-reduced-motion: reduce) { .site-page * { scroll-behavior: auto !important; animation: none !important; transition: none !important; } }`;
const brand = document.createElement("style");
document.head.append(brand, css);

// 섹션 위아래 간격. normal은 컴포넌트의 기본값을 그대로 쓴다.
const SPACE = {
  narrow: "clamp(32px, 4.5vw, 56px)",
  wide: "clamp(48px, 8vw, 96px)",
};
let spec, // 지금 그린 페이지
  on = {},
  view = {},
  from, // 옮기는 중인 섹션
  writing; // 고치는 중인 글
const blocks = (id) =>
  [...document.querySelectorAll("[data-block]")].filter(
    (e) => e.dataset.block === id,
  );
const blockOf = (e) => e.closest?.("[data-block]");
const typeOf = (id) => spec.blocks.find((b) => b.id === id)?.type ?? "";
const motion = () =>
  matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";

function build() {
  const colors = colorsOf(spec);
  brand.textContent = colors
    ? `:root{--brand:${spec.brandColor ?? PHOTO.action};${Object.entries(colors)
        .map(([name, value]) => `--site-color-${name}:${value}`)
        .join(";")}}`
    : "";
  const page = document.createElement("main");
  page.className = "site-page";
  if (spec.set) page.dataset.siteSet = spec.set;
  if (spec.set === "guide" && spec.brandColor && spec.brandColor.toUpperCase() !== GUIDE_COLOR) {
    const paint = document.createElement("template");
    paint.innerHTML = `<i${guidePoint(spec.brandColor)}></i>`;
    for (const { name, value } of paint.content.firstChild.attributes) page.setAttribute(name, value);
  }
  if (spec.font) page.dataset.siteFont = spec.font;
  if (spec.fill === "solid") page.style.setProperty("--site-fill-depth", 0);
  if (SPACE[spec.space])
    page.style.setProperty("--site-section-pad", SPACE[spec.space]);
  let top = []; // 상단바는 바로 아래 첫 화면 안에 들어간다.
  for (const block of spec.blocks) {
    top.push(block);
    if (block.type.startsWith("SiteHeader")) continue;
    const part = document.createElement("template");
    part.innerHTML =
      spec.set === "guide" ? guideSections(top) : render({ sections: top, set: spec.set }, spec.siteName);
    for (const e of part.content.children) e.dataset.block = block.id;
    const header = part.content.querySelector("header");
    if (header && top.length > 1) header.dataset.block = top[0].id;
    // 맨 위와 맨 아래의 신청 버튼은 첫 화면의 버튼 글을 쓴다. 클릭도 첫 화면의 것으로 센다.
    const hero = spec.set === "guide" && spec.blocks.find((b) => b.type === "HeroPicks");
    if (hero)
      for (const a of part.content.querySelectorAll(':is(header, footer) a[data-action="open-apply"]'))
        a.dataset.block = hero.id;
    page.append(part.content);
    top = [];
  }
  for (const img of page.querySelectorAll('img[src^="assets/"]')) {
    const name = img.getAttribute("src").slice(7, -4);
    if (/^upload_[a-f0-9]{32}$/.test(name)) {
      // 소유자 인증이 필요한 원본 주소는 iframe에 넘기지 않는다.
      img.removeAttribute("src");
      img.dataset.upload = "asset_" + name;
    } else {
      img.src = name.startsWith("stock_")
        ? `/sections/photos/${name}.webp`
        : `/sections/assets/${name}.svg`;
    }
    img.draggable = false;
  }
  // 가리키던 섹션을 지웠으면 메뉴와 버튼은 빼고, 카드는 링크만 뺀다.
  for (const a of page.querySelectorAll('a[href^="#"]')) {
    const id = a.getAttribute("href").slice(1);
    if (!id || id === "top" || page.querySelector("#" + CSS.escape(id))) continue;
    if (a.closest("nav, .guide-foot") || a.matches(".site-button, .site-more-link, .site-round-link"))
      (a.closest("li") ?? a).remove();
    else a.removeAttribute("href");
  }
  // 바깥 링크는 새 탭에서 열어 이 페이지를 남긴다.
  for (const a of page.querySelectorAll('a[href^="http:"], a[href^="https:"]')) {
    a.target = "_blank";
    a.rel = "noopener";
  }
  document.documentElement.lang = "ko";
  document.body.dataset.siteTheme = spec.theme;
  document.body.replaceChildren(page);
  for (const init of start) init();
}

// 편집 상태만 다시 입힌다. 글을 고치는 중에 화면을 새로 그리지 않는다.
function dress() {
  document.body.classList.toggle("edit", !!view.edit);
  document.body.dataset.tool = view.tool ?? "";
  document.body.classList.toggle("fixing", view.fixing === "");
  document.querySelector(".move")?.remove();
  for (const e of document.querySelectorAll("[data-block]")) {
    const id = e.dataset.block;
    e.classList.toggle("picked", !!view.edit && view.selected === id);
    e.classList.toggle("fixing", !!view.fixing && view.fixing === id);
    e.draggable = !!view.edit && !FIXED.test(typeOf(id));
    if (view.edit) e.tabIndex = 0;
    else e.removeAttribute("tabindex");
  }
  const picked = view.edit && view.selected && !FIXED.test(typeOf(view.selected));
  const at = picked && blocks(view.selected)[0];
  if (!at) return;
  const next = spec.blocks[spec.blocks.findIndex((b) => b.id === view.selected) + 1];
  if (!next || FIXED.test(next.type)) return;
  const button = document.createElement("button");
  button.className = "move";
  button.type = "button";
  button.textContent = "↓ 아래로 이동";
  button.style.top = at.getBoundingClientRect().top + scrollY + 12 + "px";
  button.onclick = () => on.move(view.selected, next.id);
  document.body.append(button);
}

// ---------------------------------------------------------------- 글 고치기
const plain = (text) => text.replace(/\s+/g, "");
function words(props, path = []) {
  return Object.entries(props).flatMap(([key, value]) =>
    value && typeof value === "object"
      ? words(value, [...path, key])
      : typeof value === "string"
        ? [{ path: [...path, key], text: value }]
        : [],
  );
}
// 누른 곳에서 바깥으로 나가며 섹션의 글 한 칸과 내용이 같은 요소를 찾는다.
function wordAt(target) {
  const root = blockOf(target);
  if (!root) return;
  const block = spec.blocks.find((b) => b.id === root.dataset.block);
  const limits = lengths[block.type] ?? {};
  const list = words(block.props)
    .map((w) => ({ ...w, max: limits[w.path.filter((k) => !/^\d+$/.test(k)).join(".")] }))
    .filter((w) => w.max);
  for (let e = target; e && e !== root; e = e.parentElement) {
    const same = list.filter((w) => plain(w.text) === plain(e.textContent));
    if (!same.length) continue;
    // 같은 글이 여러 칸에 있으면 화면에 나온 순서로 짝짓는다.
    const twins = [...root.querySelectorAll(e.tagName)].filter(
      (x) => plain(x.textContent) === plain(e.textContent) && x.className === e.className,
    );
    return { e, block, ...same[Math.min(twins.indexOf(e), same.length - 1)] };
  }
}
function write(target) {
  const word = wordAt(target);
  if (!word) return false;
  const { e, block, path, text, max } = word;
  const before = e.innerHTML;
  const outer = blockOf(e);
  outer.draggable = false;
  writing = e;
  const space = e.style.whiteSpace;
  const broken = text.includes("\n"); // 두 줄로 쓴 글은 고쳐도 줄바꿈을 남긴다
  if (broken) e.style.whiteSpace = "pre-line";
  e.textContent = text;
  e.contentEditable = "plaintext-only";
  e.focus();
  getSelection().selectAllChildren(e);
  const clean = () => e.textContent.replace(/[<>]/g, "").replace(broken ? /[^\S\n]+/g : /\s+/g, " ");
  e.oninput = () => {
    if (clean().trim().length <= max) return;
    e.textContent = clean().trim().slice(0, max);
    getSelection().selectAllChildren(e);
    getSelection().collapseToEnd();
  };
  const done = (save) => {
    if (writing !== e) return;
    writing = undefined;
    const now = clean().trim();
    e.oninput = e.onblur = e.onkeydown = null;
    e.removeAttribute("contenteditable");
    e.innerHTML = before;
    e.style.whiteSpace = space;
    outer.draggable = !FIXED.test(block.type);
    on.text(block.id, save && now !== text ? now : "", path);
  };
  e.onblur = () => done(true);
  e.onkeydown = (event) => {
    event.stopPropagation();
    if (event.isComposing) return;
    if (event.key === "Escape") done(false);
    if (event.key === "Enter") {
      event.preventDefault();
      done(true);
    }
  };
  return true;
}

// ---------------------------------------------------------------- 누르기와 옮기기
document.addEventListener("click", (e) => {
  const link = e.target.closest("a");
  // iframe이 다른 주소로 바뀌지 않게 한다. 전화와 바깥 링크만 공개 화면에서 기본 동작에 맡긴다.
  if (link && (view.edit || view.still || !/^(tel|https?):/.test(link.getAttribute("href") ?? ""))) e.preventDefault();
  if (view.edit) {
    if (writing?.contains(e.target)) return;
    const block = blockOf(e.target);
    if (!block) return;
    if (view.tool === "text" && write(e.target)) return;
    return on.pick(block.dataset.block);
  }
  if (!link || view.still) return;
  if (link.dataset.action) return on.apply?.();
  const id = link.getAttribute("href")?.slice(1);
  if (id) (id === "top" ? document.body : document.getElementById(id))?.scrollIntoView({ behavior: motion() });
});
// 가운데 버튼은 click이 아니라 auxclick으로 온다.
document.addEventListener("auxclick", (e) => {
  if ((view.edit || view.still) && e.target.closest("a")) e.preventDefault();
});
document.addEventListener("dblclick", (e) => {
  if (view.edit && !writing) write(e.target);
});
document.addEventListener("dragstart", (e) => {
  from = view.edit ? blockOf(e.target)?.dataset.block : undefined;
  if (from) e.dataTransfer.effectAllowed = "move";
});
const over = (e) => {
  const to = from && blockOf(e.target);
  return to && to.dataset.block !== from && !FIXED.test(typeOf(to.dataset.block)) ? to : undefined;
};
const unmark = () => document.querySelectorAll(".over").forEach((x) => x.classList.remove("over"));
document.addEventListener("dragover", (e) => {
  const to = over(e);
  unmark();
  if (!to) return;
  e.preventDefault();
  to.classList.add("over");
});
document.addEventListener("drop", (e) => {
  const to = over(e);
  if (!to) return;
  e.preventDefault();
  on.move(from, to.dataset.block);
});
document.addEventListener("dragend", () => {
  from = undefined;
  unmark();
});
document.addEventListener("keydown", (e) => {
  if (!view.edit) return;
  if (e.key === "Enter" && e.target.matches?.("[data-block]")) {
    e.preventDefault();
    return on.pick(e.target.dataset.block);
  }
  on.key(e); // 되돌리기, 지우기는 바깥 화면이 처리한다
});

for (const href of fonts)
  document.head.append(
    Object.assign(document.createElement("link"), { rel: "stylesheet", href }),
  );
window.show = (next, how, handlers) => {
  const again = next !== spec;
  spec = next;
  view = how;
  on = handlers;
  if (again) build();
  if (!writing) dress();
};
frameElement.dispatchEvent(new Event("ready"));
