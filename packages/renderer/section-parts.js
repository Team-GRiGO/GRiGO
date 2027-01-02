// 섹션 안에서 따로 고르고 뺄 수 있는 부분에 이름을 붙이고, 뺀 부분을 화면에서 없앤다.
// 이름은 저장된다. 글과 사진은 값이 있는 자리("cards.0.title"), 카드 한 장은 "cards.0"이고,
// 값이 없는 꾸밈은 클래스와 그 카드 안의 순서("cards.0@site-icon.0")다.
import lengths from "./lengths.js";

export const plain = (text) => text.replace(/\s+/g, "");
const MEDIA = "img, svg, video";
// 누르면 화면이 바뀌는 단추를 빼면 섹션이 움직이지 않는다. 탭은 그 탭의 카드와 함께만 뺀다.
const CONTROL = "button, [role=tab], [role=tablist]";

// 뺀 카드를 그리기 전에 목록에서 덜어 번호와 배치가 남은 개수에 맞게 한다. 원래 몇 번째였는지는 places에 남긴다.
const places = new WeakMap();
export function trim(node, hidden, path = []) {
  if (!node || typeof node !== "object") return node;
  if (!Array.isArray(node))
    return Object.fromEntries(
      Object.entries(node).map(([k, v]) => [k, trim(v, hidden, [...path, k])]),
    );
  const all = node.map((_, i) => i);
  const left = all.filter((i) => !hidden.has([...path, i].join(".")));
  // 빈 목록은 그리지 못하는 섹션이 있다. 모두 뺐으면 그린 뒤에 없앤다.
  const keep = left.length ? left : all;
  const out = keep.map((i) => trim(node[i], hidden, [...path, i]));
  places.set(out, keep);
  return out;
}

function values(node, path = []) {
  if (typeof node === "string") return [{ path, text: node }];
  if (!node || typeof node !== "object") return [];
  const at = places.get(node);
  return Object.entries(node).flatMap(([key, value], i) =>
    values(value, [...path, Array.isArray(node) ? (at?.[i] ?? i) : key]),
  );
}

// 같은 것을 감싸기만 한 상자까지 넓힌다. 원 안의 글을 고르면 원도 함께 고른다.
function box(e, root) {
  const count = (x) => x.querySelectorAll(`${MEDIA}, ${CONTROL}`).length + x.matches(MEDIA);
  for (let p = e.parentElement; p && p !== root; p = p.parentElement) {
    if (plain(p.textContent) !== plain(e.textContent) || count(p) !== count(e)) break;
    if (p.matches("[data-block]")) break;
    e = p;
  }
  return e;
}

const direct = (e) => [...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data).join("");
const nameOf = (e) => (e.getAttribute("class") ?? "").split(/\s+/)[0] || e.tagName.toLowerCase();
// 같은 값이 여러 칸에 있을 때 덜 쓴 칸, 그다음 바로 앞에서 찾은 칸과 가까운 것부터 짝짓는다.
// 흐르는 띠처럼 같은 카드를 두 번 그리면 두 번째도 같은 칸이 된다.
function matcher() {
  const used = new Map();
  let last = [];
  const near = (path) => path.findIndex((k, i) => String(k) !== String(last[i]));
  return (list) => {
    const best = [...list].sort(
      (a, b) => (used.get(a) ?? 0) - (used.get(b) ?? 0) || near(b.path) - near(a.path),
    )[0];
    used.set(best, (used.get(best) ?? 0) + 1);
    last = best.path;
    return best;
  };
}

// 섹션 하나의 부분에 data-part를, 고칠 수 있는 글에 data-word를 붙인다. 이름마다 요소 목록을 돌려준다.
// shapes는 카드를 덜기 전에 본 카드의 모양이다. 카드가 하나만 남아도 같은 상자를 카드로 알아본다.
export function tag(roots, type, props, shapes = new Map()) {
  const rootOf = (e) => e.closest("[data-block]");
  const own = roots.flatMap((root) =>
    [...root.querySelectorAll("*")].filter((e) => rootOf(e) === root && !e.parentElement.closest("svg")),
  );
  const inside = new Set(own);
  const parts = new Map();
  const add = (key, e) => {
    if (e.dataset.part || e.closest(CONTROL)) return;
    parts.set(key, [...(parts.get(key) ?? []), e]);
    e.dataset.part = key;
  };
  const all = values(props);
  const limits = lengths[type] ?? {};
  const texts = all
    .map((w) => ({ ...w, max: limits[w.path.filter((k) => typeof k === "string").join(".")] }))
    .filter((w) => w.max);
  const pick = matcher();
  const loose = [];
  for (const ink of own.filter((e) => direct(e).trim())) {
    let found;
    for (let e = ink; inside.has(e) && !found; e = e.parentElement) {
      if (e.dataset.word) found = { e };
      const list = texts.filter((w) => plain(w.text) === plain(e.textContent));
      if (!found && list.length) found = { e, word: pick(list) };
    }
    if (found?.word) {
      found.e.dataset.word = JSON.stringify(found.word.path);
      found.e.dataset.max = found.word.max;
    } else if (!found) loose.push(ink);
  }
  // 강조한 글이나 숫자가 섞인 제목은 통째로 고른다.
  for (const e of [...loose]) {
    const list = texts.filter((w) => plain(w.text) === plain(direct(e)));
    if (!list.length || !e.children.length) continue;
    add(pick(list).path.join("."), e);
    loose.splice(loose.indexOf(e), 1);
  }
  const photo = matcher();
  const photos = all.filter((v) => v.text.startsWith("asset_"));
  for (const e of own.filter((x) => x.matches("img"))) {
    // 올린 사진은 인증이 필요해 주소 대신 data-upload만 있다.
    const file = e.dataset.upload?.slice(6) ?? (e.getAttribute("src") ?? "").split("/").pop().replace(/\.\w+$/, "");
    const list = photos.filter((v) => v.text.slice(6) === file);
    if (list.length) add(photo(list).path.join("."), box(e, rootOf(e)));
    else loose.push(e);
  }
  for (const e of own) if (e.dataset.word) add(JSON.parse(e.dataset.word).join("."), box(e, rootOf(e)));

  // 카드: 목록의 한 칸에 든 것을 모두 담고 다른 칸의 것은 담지 않는 상자
  const cards = new Set();
  for (const key of parts.keys()) for (const m of key.matchAll(/\.\d+(?=\.)/g)) cards.add(key.slice(0, m.index + m[0].length));
  for (const card of [...cards].sort((a, b) => a.length - b.length)) {
    const mine = [...parts].filter(([key]) => key.startsWith(card + "."));
    const others = [...parts].filter(([key]) => !key.startsWith(card + ".")).flatMap(([, list]) => list);
    const apart = (x) => !others.some((o) => o !== x && x.contains(o));
    for (let n = 0; n < Math.max(...mine.map(([, list]) => list.length)); n++) {
      const list = mine.map(([, x]) => x[n]).filter(Boolean);
      const root = rootOf(list[0]);
      let e = list[0];
      while (e !== root && !list.every((x) => e.contains(x))) e = e.parentElement;
      if (e === root || !apart(e)) continue;
      const controls = (x) => x.querySelectorAll(CONTROL).length;
      const seen = shapes.get(card);
      let up = e;
      // 이웃 카드와 나란한 상자까지 넓힌다. 넘김 단추가 함께 든 상자는 두고 간다.
      while (up !== root && apart(up) && controls(up) === controls(e) && (!seen || nameOf(up) !== seen)) {
        e = up;
        up = up.parentElement;
      }
      if (seen && up !== root && nameOf(up) === seen && apart(up)) e = up;
      const alone = ![...cards].some((x) => x !== card && x.replace(/\d+$/, "") === card.replace(/\d+$/, ""));
      if (alone && !seen) e = list.find((x) => x.closest("li, article, figure"))?.closest("li, article, figure") ?? box(list[0], root);
      if (!root.contains(e) || !apart(e) || !list.every((x) => e.contains(x))) continue;
      if (!seen) shapes.set(card, nameOf(e));
      if (e === root || (list.length === 1 && e === list[0])) continue;
      const old = e.dataset.part;
      if (old) {
        parts.set(old, parts.get(old).filter((x) => x !== e));
        if (!parts.get(old).length) parts.delete(old);
        delete e.dataset.part;
      }
      add(card, e);
    }
  }

  // 나머지 꾸밈: 화면이 만든 숫자, 아이콘, 그림
  const isCard = (e) => /(^|\.)\d+$/.test(e.dataset.part ?? "") && cards.has(e.dataset.part);
  const cardOf = (e) => {
    let card = e.parentElement;
    while (inside.has(card) && !isCard(card)) card = card.parentElement;
    return inside.has(card) ? card : null;
  };
  for (const raw of [...loose, ...own.filter((e) => e.matches("svg"))]) {
    const e = box(raw, rootOf(raw));
    if (e.dataset.part || e.closest("[data-word]") || e.querySelector("[data-part]")) continue;
    const at = cardOf(e);
    const like = own.filter((x) => nameOf(x) === nameOf(e) && cardOf(x) === at);
    add(`${at ? at.dataset.part : ""}@${nameOf(e)}.${like.indexOf(e)}`, e);
  }
  return parts;
}

// 글 뒤에 깔린 사진은 없애면 글이 안 보인다. 글자색에 맞춰 바탕색을 대신 깐다.
function backdrop(e, root) {
  const img = e.matches("img") ? e : e.querySelector("img");
  if (!img || e.textContent.trim()) return;
  const r = img.getBoundingClientRect();
  const over = [...root.querySelectorAll("[data-word]")].find((t) => {
    const q = t.getBoundingClientRect();
    const [x, y] = [q.left + q.width / 2, q.top + q.height / 2];
    return !e.contains(t) && q.width && x > r.left && x < r.right && y > r.top && y < r.bottom;
  });
  if (!over) return;
  const [red, green, blue] = getComputedStyle(over).color.match(/[\d.]+/g).map(Number);
  const fill = document.createElement("span");
  fill.className = img.className;
  fill.setAttribute("aria-hidden", "true");
  fill.style.cssText = `display:block;opacity:1;filter:none;background:var(--site-color-${red + green + blue > 380 ? "band" : "surface"})`;
  img.replaceWith(fill);
  return true;
}

// 넘기는 섹션은 카드가 하나도 없으면 단추까지 함께 없앤다. 남기면 눌러도 움직일 것이 없다.
const WIDGET = "[data-carousel], [data-focus], [data-slides], [data-story], [data-tabs], .site-dropdown";

// 섹션에 보이는 것이 없는지. 첫 화면 안에 그린 상단바는 다른 섹션이라 세지 않는다.
function bare(root) {
  const copy = root.cloneNode(true);
  copy.querySelectorAll("[data-block]").forEach((e) => e.remove());
  return !copy.textContent.trim() && !copy.querySelector(MEDIA);
}

// 판이 없어진 탭은 누르면 오류가 나므로 함께 없앤다. 열려 있던 탭이면 남은 첫 탭을 연다.
function untab(widget, drop) {
  const panel = (tab) => widget.querySelector("#" + CSS.escape(tab.getAttribute("aria-controls")));
  const tabs = [...widget.querySelectorAll("[role=tab][aria-controls]")];
  const left = tabs.filter(panel);
  for (const tab of tabs) if (!left.includes(tab)) drop(tab);
  if (!left.length || left.some((tab) => tab.getAttribute("aria-selected") === "true")) return;
  left[0].setAttribute("aria-selected", "true");
  left[0].tabIndex = 0;
  panel(left[0]).hidden = false;
}

// 뺀 부분을 없앤다. 그래서 비게 된 상자도 함께 없애 빈자리를 남기지 않는다.
export function hide(parts, hidden, whole) {
  const drop = (e) => {
    const root = e.closest("[data-block]");
    let up = e === root ? null : e.parentElement; // 섹션 전체가 넘김 틀이면 섹션 밖은 건드리지 않는다
    e.remove();
    while (up && up !== root && !up.textContent.trim() && !up.querySelector(`${MEDIA}, ${CONTROL}`)) {
      const next = up.parentElement;
      up.remove();
      up = next;
    }
    if (whole && !root.querySelector("[data-block]") && bare(root)) root.remove();
  };
  // 카드를 모두 빼면 덜지 않고 그리므로(trim) 카드 상자를 찾지 못한 글도 함께 없앤다.
  const list = hidden.flatMap((key) =>
    [...parts].flatMap(([name, found]) =>
      name === key || name.startsWith(key + ".") || name.startsWith(key + "@") ? found : [],
    ),
  );
  const page = list[0]?.getRootNode(); // empties는 화면에 없는 복사본에서 뺀다
  for (const e of list) {
    if (e.getRootNode() !== page) continue;
    const widget = e.closest(WIDGET);
    if (backdrop(e, e.closest("[data-block]"))) delete e.dataset.part;
    else drop(e);
    if (widget?.getRootNode() !== page) continue;
    if (!widget.querySelector("[data-part]")) drop(widget);
    else if (widget.matches("[data-tabs]")) untab(widget, drop);
  }
}

// 이것들을 빼면 섹션에 아무것도 남지 않는지. 실제로 뺄 때와 같은 코드로 복사본에서 빼 본다.
export function empties(roots, keys) {
  const page = document.createDocumentFragment();
  page.append(...roots.map((root) => root.cloneNode(true)));
  const parts = new Map();
  for (const e of page.querySelectorAll("[data-part]")) {
    if (e.closest("[data-block]").parentNode !== page) continue;
    parts.set(e.dataset.part, [...(parts.get(e.dataset.part) ?? []), e]);
  }
  hide(parts, keys);
  return [...page.children].every(bare);
}

// 뺀 글이 화면낭독기용 이름이나 지도 주소에 남지 않게 한다.
export function hush(roots, props, hidden) {
  const off = (path) => path.some((_, i) => hidden.includes(path.slice(0, i + 1).join(".")));
  const words = values(props).filter((v) => off(v.path) && v.text.trim()).map((v) => v.text.trim());
  for (const root of roots)
    for (const e of [root, ...root.querySelectorAll("[aria-label], [data-place]")])
      for (const name of ["aria-label", "data-place"]) {
        const now = e.getAttribute(name)?.trim();
        if (!now) continue;
        const left = words.includes(now) ? "" : now.split(", ").filter((x) => !words.includes(x)).join(", ");
        if (!left) e.removeAttribute(name);
        else if (left !== now) e.setAttribute(name, left);
      }
}
