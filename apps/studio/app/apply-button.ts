import type { Block } from "@grigo/renderer";

// 신청 창을 여는 버튼이 가리키는 곳. packages/sitespec의 APPLY와 같다.
export const APPLY = "open-apply";
// 사람이 읽는 칸. packages/sitespec의 PHOTO_WORDS와 같다.
export const WORDS = new Set(`
  accent alt amount answer body business copyright description eyebrow field hours items
  kicker label line line1 line2 meta monthly monthlyLabel name note notice original period
  phone question quote role round source tab tag text title until value who
`.trim().split(/\s+/));
const PLAIN = new Set(["action", "icon", "kind", "label", "target"]);

type Path = string[];
const isObject = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === "object" && !Array.isArray(value);

function texts(value: unknown, path: Path): { path: Path; text: string }[] {
  if (typeof value === "string") return value.trim() ? [{ path, text: value }] : [];
  if (!value || typeof value !== "object") return [];
  return Object.entries(value).flatMap(([key, item]) => texts(item, [...path, key]));
}

// 섹션에 누를 수 있는 신청 버튼이 남아 있는지. 뺀 버튼은 세지 않는다.
// packages/visits.py의 has_button과 같은 규칙이고 fixtures/apply-buttons.json으로 둘을 함께 시험한다.
export function hasApply({ props, hidden: names = [] }: Block) {
  const hidden = new Set(names);
  const gone = (path: Path) => path.some((_, i) => hidden.has(path.slice(0, i + 1).join(".")));
  // 카드가 링크를 잃었는지. 페이지가 그린 버튼을 뺐거나 카드에 보이는 것을 모두 뺀 경우다.
  function unlinked(value: unknown, path: Path) {
    const at = path.join(".") + "@";
    if (names.some((name) => name.startsWith(at + "site-button."))) return true;
    const shown = texts(value, path)
      .map((t) => ({ path: t.path, key: t.path.at(-1)!, photo: t.text.startsWith("asset_") }))
      .filter((t) => t.key !== "tab" && (t.photo || WORDS.has(t.key)));
    // 사진이 없는 카드에는 화살표처럼 페이지가 그린 것이 있어, 그것까지 빼야 링크가 사라진다.
    const pictured = shown.some((t) => t.photo) || names.some((name) => name.startsWith(at));
    return pictured && shown.length > 0 && shown.every((t) => gone(t.path));
  }
  function applies(value: unknown, path: Path): boolean {
    if (gone(path)) return false;
    if (Array.isArray(value)) return value.some((item, i) => applies(item, [...path, String(i)]));
    if (!isObject(value)) return false;
    const keys = Object.keys(value);
    // 단순한 버튼은 글을 빼면 함께 사라진다.
    if (keys.every((key) => PLAIN.has(key)) && gone([...path, "label"])) return false;
    if (("action" in value || "target" in value) && unlinked(value, path)) return false;
    return keys.some((key) =>
      key === "action" || key === "target" ? value[key] === APPLY : applies(value[key], [...path, key]),
    );
  }
  return applies(props, []);
}
