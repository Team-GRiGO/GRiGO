// 섹션 페이지를 그리는 iframe 안에서 돈다. scripts/sync-components.mjs가 받은 화면 코드 옆(/sections/page.js)에 둔다.
// sections.tsx가 show()를 부르고, 누르거나 고친 일은 on의 함수로 알려준다.
import { empties, hide, hush, tag, trim } from "./page-parts.js";
import { render } from "./review/render.js";
import { fonts, start } from "./start.js";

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
/* 회색 구역이 이어지면 둘째를 흰색으로 나눈다. */
:where(.site-section--surface) + .site-section--surface { background: var(--site-color-bg); }
.site-logo { text-decoration: none; }
/* 방문자 로그인은 아직 없다. */
.site-login { display: none; }
.edit [data-block] { cursor: pointer; }
.edit[data-tool="text"] [data-block] { cursor: text; }
.edit [data-block]:hover { outline: 1px solid rgba(17, 18, 22, 0.2); outline-offset: -1px; }
.edit [data-block].picked, .edit [data-block]:focus-visible { outline: 1.5px solid #caf301; outline-offset: -1.5px; }
.edit [data-block].over { outline: 3px dashed #1fa8f5; outline-offset: -3px; }
.edit[data-tool="select"] { -webkit-user-select: none; user-select: none; }
.edit[data-tool="select"] [data-part] { cursor: pointer; }
.edit[data-tool="select"] [data-part]:hover:not([data-on], :has([data-part]:hover)) { outline: 1px solid #caf301; outline-offset: -1px; }
.edit[data-tool="select"] [data-block]:has([data-part]:hover) { outline: 0; }
.marks i, .lasso { position: absolute; z-index: 60; box-sizing: border-box; pointer-events: none; }
.marks i { border: 1.5px solid #caf301; border-radius: 6px; }
.lasso { border: 1px solid #fff; background: rgba(202, 243, 1, 0.12); }
.fixing { outline: 3px solid #1fa8f5; outline-offset: -3px; }
[contenteditable] { outline: 2px solid #caf301; outline-offset: 3px; cursor: text; }
.tools { position: absolute; right: 12px; z-index: 50; display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 6px; }
.tools button { padding: 6px 12px; border: 0; border-radius: 8px; background: #111216; color: #fff; font: 600 13px/1.4 sans-serif; cursor: pointer; }
.tools .grip { cursor: grab; }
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
  brand.textContent = /^#[a-f0-9]{6}$/i.test(spec.brandColor)
    ? `:root{--brand:${spec.brandColor};${Object.entries(COLORS)
        .map(([name, value]) => `--site-color-${name}:${value}`)
        .join(";")}}`
    : "";
  const page = document.createElement("main");
  page.className = "site-page";
  if (spec.font) page.dataset.siteFont = spec.font;
  if (spec.fill === "solid") page.style.setProperty("--site-fill-depth", 0);
  if (SPACE[spec.space])
    page.style.setProperty("--site-section-pad", SPACE[spec.space]);
  const drawn = new Map(); // 뺀 카드를 덜고 그린 값
  const left = (b) => {
    const props = b.hidden ? trim(b.props, new Set(b.hidden)) : b.props;
    drawn.set(b.id, props);
    return { ...b, props };
  };
  let top = []; // 상단바는 바로 아래 첫 화면 안에 들어간다.
  for (const block of spec.blocks) {
    top.push(block);
    if (block.type.startsWith("SiteHeader")) continue;
    const part = document.createElement("template");
    try {
      part.innerHTML = render({ sections: top.map(left) }, spec.siteName);
    } catch {
      // 카드가 모자라면 그리지 못하는 섹션은 모두 그린 뒤에 뺀다.
      part.innerHTML = render({ sections: top }, spec.siteName);
      for (const b of top) drawn.set(b.id, b.props);
    }
    for (const e of part.content.children) e.dataset.block = block.id;
    const header = part.content.querySelector("header");
    if (header && top.length > 1) header.dataset.block = top[0].id;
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
    if (a.closest("nav") || a.matches(".site-button, .site-more-link, .site-round-link"))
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
  for (const b of spec.blocks) {
    const props = drawn.get(b.id);
    const shapes = new Map();
    if (props !== b.props) {
      // 모두 그렸을 때의 카드 모양을 먼저 본다.
      const full = document.createElement("div");
      const head = b.type.startsWith("SiteHeader"); // 상단바는 다음 섹션 안에 그려진다
      const next = spec.blocks[spec.blocks.indexOf(b) + 1];
      full.innerHTML = render({ sections: head && next ? [b, next] : [b] }, spec.siteName);
      const roots = head ? [...full.querySelectorAll("header")].slice(0, 1) : [...full.children];
      for (const e of roots) e.dataset.block = b.id;
      tag(roots, b.type, b.props, shapes);
    }
    const parts = tag(blocks(b.id), b.type, props, shapes);
    if (!b.hidden) continue;
    hide(parts, b.hidden, !view.edit);
    hush(blocks(b.id), b.props, b.hidden);
  }
  for (const init of start)
    try {
      init();
    } catch (error) {
      // 뺀 부분을 찾던 섹션 하나가 멈춰도 나머지 페이지는 움직이게 한다.
      console.error(error);
    }
}

// 편집 상태만 다시 입힌다. 글을 고치는 중에 화면을 새로 그리지 않는다.
function dress() {
  document.body.classList.toggle("edit", !!view.edit);
  document.body.dataset.tool = view.tool ?? "";
  document.body.classList.toggle("fixing", view.fixing === "");
  document.querySelector(".tools")?.remove();
  const chosen = view.edit ? (view.parts ?? []) : [];
  mark(chosen);
  for (const e of document.querySelectorAll("[data-block]")) {
    const id = e.dataset.block;
    e.classList.toggle("picked", !!view.edit && !chosen.length && view.selected === id);
    e.classList.toggle("fixing", !!view.fixing && view.fixing === id);
    if (view.edit) e.tabIndex = 0;
    else e.removeAttribute("tabindex");
  }
  const block = view.edit && !chosen.length && spec.blocks.find((b) => b.id === view.selected);
  const at = block && blocks(block.id)[0];
  if (!at) return;
  const tools = document.createElement("div");
  tools.className = "tools";
  const add = (text, run) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = text;
    if (run) button.onclick = run;
    tools.append(button);
    return button;
  };
  if (block.hidden) add(`뺀 것 ${block.hidden.length}개 다시 넣기`, () => on.restore(block.id));
  if (!FIXED.test(block.type)) {
    const near = spec.blocks.filter((b) => b.id !== block.id && !FIXED.test(b.type));
    if (near.length) {
      const grip = add("⠿ 끌어서 옮기기");
      grip.className = "grip";
      grip.draggable = true;
    }
    const next = spec.blocks[spec.blocks.indexOf(block) + 1];
    if (next && !FIXED.test(next.type)) add("↓ 아래로 이동", () => on.move(block.id, next.id));
  }
  if (!tools.children.length) return;
  tools.style.top = at.getBoundingClientRect().top + scrollY + 12 + "px";
  document.body.append(tools);
}

// ---------------------------------------------------------------- 부분 고르기
const nameOf = (e) => `${blockOf(e).dataset.block}/${e.dataset.part ?? ""}`;
const partOf = (name) => {
  const at = name.indexOf("/");
  const roots = blocks(name.slice(0, at));
  const key = name.slice(at + 1);
  if (!key) return roots[0];
  return roots.flatMap((x) => [...x.querySelectorAll("[data-part]")]).find((e) => e.dataset.part === key && nameOf(e) === name);
};
// 채팅 입력창에 보여 줄 종류와 글
function about(name) {
  const e = partOf(name);
  const has = (q) => e?.matches(q) || e?.querySelector(q);
  const kind = !e ? "꾸밈"
    : !e.dataset.part || name.endsWith("/") ? "섹션"
    : e.querySelector("[data-part]") ? "카드"
    : e.closest("a[class*=button], a[class*=btn]") || has("a[class*=button], a[class*=btn]") ? "버튼"
    : has("img, video") ? "사진"
    : e.textContent.trim() ? "텍스트"
    : has("svg") ? "아이콘" : "꾸밈";
  // 아이콘(svg)에는 innerText가 없다.
  return { name, kind, text: (e?.innerText ?? "").replace(/\s+/g, " ").trim().slice(0, 60) };
}
// 이것들을 빼면 비는 섹션들
function emptied(names) {
  const ids = [...new Set(names.map((n) => n.slice(0, n.indexOf("/"))))];
  return ids.filter((id) => {
    const keys = names.filter((n) => n.startsWith(id + "/")).map((n) => n.slice(id.length + 1));
    return !keys.includes("") && empties(blocks(id), keys);
  });
}
function choose(names) {
  const all = emptied(names);
  on.parts(names.map((n) => ({ ...about(n), last: all.includes(n.slice(0, n.indexOf("/"))) })));
}
function mark(names) {
  let layer = document.querySelector(".marks");
  // 고른 것에는 마우스를 올렸을 때의 선을 겹쳐 그리지 않는다.
  document.querySelectorAll("[data-on]").forEach((e) => delete e.dataset.on);
  names.forEach((name) => partOf(name)?.setAttribute("data-on", ""));
  if (!names.length) return layer?.remove();
  if (!layer) {
    layer = document.createElement("div");
    layer.className = "marks";
    document.body.append(layer);
  }
  layer.replaceChildren(
    ...names.map(partOf).filter(Boolean).map((e) => {
      const r = e.getBoundingClientRect();
      const box = document.createElement("i");
      // 화면 끝에 붙은 부분도 테두리가 보이고 가로로 넘치지 않게 안쪽에 그린다.
      const x = Math.max(r.left - 3, 0);
      box.style.cssText = `left:${x}px;top:${Math.max(r.top + scrollY - 3, 0)}px;width:${Math.min(r.right + 3, innerWidth) - x}px;height:${r.height + 6}px`;
      return box;
    }),
  );
}
addEventListener("resize", () => view.edit && mark(view.parts ?? []));

// 네모에 반 넘게 들어온 부분을 고른다. 카드나 섹션이 거의 다 들어오면 안의 것 대신 통째로 고른다.
function within(area) {
  const share = (e) => {
    const r = e.getBoundingClientRect();
    const w = Math.min(r.right, area.right) - Math.max(r.left, area.left);
    const h = Math.min(r.bottom, area.bottom) - Math.max(r.top, area.top);
    return w > 0 && h > 0 && r.width && r.height ? (w * h) / (r.width * r.height) : 0;
  };
  const out = [];
  for (const root of document.querySelectorAll("[data-block]")) {
    if (!FIXED.test(typeOf(root.dataset.block)) && share(root) > 0.97) {
      out.push(nameOf(root));
      continue;
    }
    const taken = [];
    for (const e of root.querySelectorAll("[data-part]")) {
      if (blockOf(e) !== root || taken.some((x) => x.contains(e))) continue;
      // 안에 다른 부분이 있는 것은 거의 다 감싸야 통째로 고른다.
      if (share(e) < (e.querySelector("[data-part]") ? 0.95 : 0.5)) continue;
      taken.push(e);
      out.push(nameOf(e));
    }
  }
  return [...new Set(out)];
}
let pull; // 끌어서 고르는 중
let dragged = false; // 끌기를 끝낸 뒤의 click은 누른 것이 아니다
function draw() {
  const area = {
    left: Math.min(pull.x, pull.nowX),
    right: Math.max(pull.x, pull.nowX),
    top: Math.min(pull.y, pull.nowY),
    bottom: Math.max(pull.y, pull.nowY),
  };
  pull.box.style.cssText = `left:${area.left}px;top:${area.top}px;width:${area.right - area.left}px;height:${area.bottom - area.top}px`;
  pull.names = [...new Set([...pull.base, ...within(area)])];
  mark(pull.names);
}
// iframe은 내용 높이만큼 길고 스크롤은 바깥에서 한다. 끝까지 끌면 바깥을 따라 움직인다.
function follow() {
  if (!pull?.box) return;
  const frame = frameElement.getBoundingClientRect();
  const y = frame.top + pull.nowY;
  let view = frameElement.parentElement;
  while (view.parentElement && !(view.scrollHeight > view.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(view).overflowY))) view = view.parentElement;
  const r = view.parentElement ? view.getBoundingClientRect() : { top: 0, bottom: parent.innerHeight };
  const step = y < Math.max(r.top, 0) + 48 ? -12 : y > Math.min(r.bottom, parent.innerHeight) - 48 ? 12 : 0;
  if (step) {
    const before = view.scrollTop;
    view.scrollTop += step;
    pull.nowY = Math.max(0, Math.min(pull.nowY + view.scrollTop - before, document.body.scrollHeight));
    draw();
  }
  requestAnimationFrame(follow);
}
let touched = false; // 손가락으로 눌렀는지. Safari의 click에는 pointerType이 없어 여기서 적어 둔다.
document.addEventListener("pointerdown", (e) => {
  dragged = false;
  touched = e.pointerType === "touch";
  // 손가락으로 끄는 것은 화면을 내리는 것이라, 마우스로만 끌어서 고른다.
  if (!view.edit || view.tool !== "select" || writing || e.button || e.pointerType !== "mouse" || e.target.closest(".tools")) return;
  pull = { x: e.clientX, y: e.clientY, base: e.shiftKey ? (view.parts ?? []) : [], id: e.pointerId };
});
document.addEventListener("pointermove", (e) => {
  if (!pull) return;
  if (!pull.box && Math.hypot(e.clientX - pull.x, e.clientY - pull.y) < 5) return;
  pull.nowX = Math.max(0, Math.min(e.clientX, innerWidth));
  pull.nowY = Math.max(0, Math.min(e.clientY, document.body.scrollHeight));
  if (!pull.box) {
    document.documentElement.setPointerCapture(pull.id);
    pull.box = document.createElement("div");
    pull.box.className = "lasso";
    document.body.append(pull.box);
    requestAnimationFrame(follow);
  }
  draw();
});
function drop(save) {
  const { box, names } = pull ?? {};
  pull = undefined;
  if (!box) return;
  box.remove();
  dragged = true;
  if (save) choose(names);
  else mark(view.parts ?? []);
}
document.addEventListener("pointerup", () => drop(true));
document.addEventListener("pointercancel", () => drop(false));

// ---------------------------------------------------------------- 글 고치기
// 글마다 저장된 자리는 그릴 때 page-parts.js가 적어 둔다.
function wordAt(target) {
  const e = target.closest?.("[data-word]");
  const block = e && spec.blocks.find((b) => b.id === blockOf(e)?.dataset.block);
  if (!block) return;
  const path = JSON.parse(e.dataset.word);
  const text = path.reduce((o, k) => o[k], block.props);
  return { e, block, path, text, max: Number(e.dataset.max) };
}
function write(target) {
  const word = wordAt(target);
  if (!word) return false;
  const { e, block, path, text, max } = word;
  const before = e.innerHTML;
  writing = e;
  e.textContent = text;
  e.contentEditable = "plaintext-only";
  e.focus();
  getSelection().selectAllChildren(e);
  const clean = () => e.textContent.replace(/[<>]/g, "").replace(/\s+/g, " ");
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
    on.text(block.id, save ? now : "", path);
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
    if (dragged) return;
    if (view.tool === "text" && write(e.target)) return;
    // 배경 사진은 글 상자에 덮여 있어 누른 자리 아래까지 찾는다.
    const under = () => document.elementsFromPoint(e.clientX, e.clientY).find((x) => x.matches("img") && block.contains(x));
    const part = view.tool === "select" && (e.target.closest("[data-part]") ?? under()?.closest("[data-part]"));
    if (!part || !block.contains(part)) return on.pick(block.dataset.block);
    const name = nameOf(part);
    const now = view.parts ?? [];
    // Shift를 누르거나 손가락으로 누르면 하나씩 더 고르고 뺀다.
    if (!e.shiftKey && !touched) return choose([name]);
    return choose(now.includes(name) ? now.filter((x) => x !== name) : [...now, name]);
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
  // 섹션은 손잡이로만 옮긴다. 다른 곳을 끌면 부분을 고른다.
  from = view.edit && e.target.closest?.(".grip") ? view.selected : undefined;
  if (!from) return view.edit && e.preventDefault();
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", "");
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
  // 바깥에서 고른 것을 줄이거나 되돌려도 그 섹션이 비는지 다시 센다.
  if (view.edit && view.parts?.length) on.last(emptied(view.parts));
};
frameElement.dispatchEvent(new Event("ready"));
