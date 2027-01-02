// 받은 컴포넌트에서 화면과 AI가 쓰는 파일만 뽑는다. scripts/components.py가 부른다. 만든 파일은 직접 고치지 않는다.
import {
  copyFileSync,
  existsSync,
  linkSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { constants } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
if (!process.argv[2]) throw new Error("받은 컴포넌트 폴더를 적어 주세요.");
const repo = resolve(process.argv[2]);
const read = (path) =>
  readFileSync(join(repo, path), "utf8").replace(/\r\n/g, "\n");
const json = (value) => JSON.stringify(value, null, 2) + "\n";

// 화면: 컴포넌트 저장소의 화면 코드를 그대로 쓴다. packages/renderer/sections.tsx의 iframe이 /sections에서 불러온다.
const site = read("review/site.html");
const sheets = [...site.matchAll(/<link rel="stylesheet" href="([^"]+)"/g)].map(
  (m) => m[1],
);
// 안내형 템플릿. 이 버전의 site.html은 안내형을 부르지 않아 여기서 더한다. 모두 data-site-set="guide"에만 걸린다.
const GUIDE = ["guide-set.css", "guide-home.css"].map((name) => "components/" + name);
const COINS = ["glass-coin-silver", "glass-coin-stack-silver", "glass-coin-drop-silver"];
const local = [
  ...new Set([...sheets.filter((x) => x.startsWith("../")).map((x) => x.slice(3)), ...GUIDE]),
];
if (local.some((path) => !path.endsWith(".css") || /[\\:]|(^|\/)\.\.?(\/|$)|^\//.test(path)))
  throw new Error("Unexpected public stylesheet");
// 외부 글꼴이 늦어도 화면이 먼저 나오게 CSS에서 떼어 page.js가 나중에 불러온다.
const IMPORT = /^@import url\('([^']+)'\);\n/gm;
const fonts = [
  ...sheets.filter((x) => x.startsWith("https:")),
  ...local.flatMap((x) => [...read(x).matchAll(IMPORT)].map((m) => m[1])),
];
const scripts = [
  ...site.matchAll(/^ *import \{ (init\w+) \} from '\.\.\/(components\/[\w-]+\.js)';/gm),
];
if (!scripts.some(([, name]) => name === "initGuideSets"))
  scripts.push(["", "initGuideSets", "components/guide-set.js"]);

// 사람이 직접 고칠 수 있는 글과 그 길이: {섹션: {"cards.title": 20}}
const catalog = JSON.parse(read("dist/catalog.json"));
const lengths = {};
function measure(node, path, into) {
  if (node.$ref) measure(catalog.$defs[node.$ref.split("/").pop()], path, into);
  for (const x of [...(node.anyOf ?? []), ...(node.oneOf ?? [])])
    measure(x, path, into);
  for (const [key, x] of Object.entries(node.properties ?? {}))
    measure(x, [...path, key], into);
  if (node.items) measure(node.items, path, into);
  if (node.type === "string" && node.maxLength && !node.pattern && !node.enum) {
    const key = path.join(".");
    into[key] = Math.max(into[key] ?? 0, node.maxLength);
  }
}
for (const { $ref } of catalog.$defs.Section.anyOf) {
  const name = $ref.split("/").pop();
  measure(catalog.$defs[name].properties.props, [], (lengths[name] = {}));
}

const guide = JSON.parse(readFileSync(join(root, "workers/ai/sections/guide.json"), "utf8"));
for (const [name, { props }] of Object.entries(guide.sections))
  measure({ properties: props }, [], (lengths[name] = {}));

// build.py의 예시 검사(main)만 쓰는 파일이라 가져오지 않는다. 남겨 두면 서버가 build.py를 불러올 때 멈춘다.
const TOOLS = "import ai_examples\nimport ai_text\n\n";
const build = read("tools/build.py");
if (!build.includes(TOOLS))
  throw new Error(
    "build.py가 불러오는 파일이 바뀌었습니다. TOOLS를 확인하세요.",
  );

// 문서의 색 팔레트 표: | 단계 | 헥스 | 흰 글자 대비 | 검정 글자 대비 | --site-색-단계 |
const palette = {};
for (const [, step, hex, white, hue] of read(
  "docs/src/content/docs/colors.mdx",
).matchAll(
  /^\| (\d{3}) \| `(#[0-9A-F]{6})` \| ([\d.]+) \| [\d.]+ \| `--site-([a-z]+)-\1` \|$/gm,
))
  (palette[hue] ??= []).push({ step, hex, white: Number(white) });
if (
  Object.keys(palette).length < 8 ||
  Object.values(palette).some((x) => x.length !== 13)
)
  throw new Error("색 팔레트 표를 읽지 못했습니다: colors.mdx");

const ai = "workers/ai/sections/components/";
const files = {
  [ai + "catalog.json"]: read("dist/catalog.json"),
  [ai + "photos.json"]: read("assets/image-set/assets.json"),
  [ai + "instructions.md"]: read("catalog/instructions.md"),
  [ai + "palette.json"]: json(palette),
  [ai + "build.py"]: build.replace(TOOLS, ""),
};
for (const name of readdirSync(join(repo, "examples")).filter((x) =>
  x.endsWith(".json"),
))
  files[`${ai}examples/${name}`] = read(`examples/${name}`);

const outs = process.argv.slice(3).map((app) => `apps/${app}/public/sections/`);
const view = {
  // 불러오는 순서가 곧 우선순위라 site.html의 순서를 지킨다.
  "site.css":
    local.map((x) => `/* ${x} */\n${read(x).replace(IMPORT, "")}`).join("\n"),
  "page.js": readFileSync(join(root, "packages/renderer/section-page.js"), "utf8"),
  "start.js":
    scripts.map(([, name, path]) => `import { ${name} } from "./${path}";\n`).join("") +
    `export const start = [${scripts.map((m) => m[1]).join(", ")}];\n` +
    `export const fonts = ${JSON.stringify(fonts)};\n`,
  "lengths.js": `export default ${JSON.stringify(lengths)};\n`,
  "review/render.js": read("review/render.js"),
  "review/parts.js": read("review/parts.js"),
};
for (const [, , path] of scripts) view[path] = read(path);
for (const name of readdirSync(join(repo, "review/assets"))) {
  if (!name.endsWith(".svg")) throw new Error("Unexpected public component asset");
  view[`assets/${name}`] = read(`review/assets/${name}`);
}
for (const out of outs)
  for (const [path, text] of Object.entries(view)) files[out + path] = text;
// The downloader checks approval before fetching. Keep the AI inventory and
// every topic in sync with exactly the photos exposed by the renderer.
const inventory = JSON.parse(files[ai + "photos.json"]);
const photos = inventory.assets.filter((x) =>
  x.source === "pixabay" && existsSync(join(repo, "assets/image-set/images", x.file)),
);
const photoIds = new Set(photos.map((x) => x.id));
for (const topic of Object.values(inventory.topics ?? {}))
  topic.assets = topic.assets.filter((id) => photoIds.has(id));
files[ai + "photos.json"] = json({ ...inventory, assets: photos, count: photos.length });

const images = {};
// 여기까지 모두 읽은 뒤에 바꾼다. 새 버전에서 사라진 예시가 남지 않게 폴더를 비운다.
for (const out of outs)
  for (const name of COINS)
    images[`${out}graphics/${name}.png`] = readFileSync(join(repo, `assets/graphic-set/images/${name}.png`));
for (const path of [ai, ...outs])
  rmSync(join(root, path), { recursive: true, force: true });
for (const [path, text] of Object.entries({ ...files, ...images })) {
  mkdirSync(dirname(join(root, path)), { recursive: true });
  writeFileSync(join(root, path), text);
}
for (const out of outs)
  for (const { id, file } of photos) {
    // 내용이 같은 사진을 두 번 저장하지 않게 링크로 둔다.
    const to = join(root, out, "photos", id.replace(/^asset_/, "") + ".webp");
    mkdirSync(dirname(to), { recursive: true });
    const source = join(repo, "assets/image-set/images", file);
    try {
      linkSync(source, to);
    } catch (error) {
      if (!["EPERM", "EXDEV", "ENOTSUP"].includes(error.code)) throw error;
      copyFileSync(source, to, constants.COPYFILE_EXCL);
    }
  }
console.log(`만든 파일: ${Object.keys(files).length}개`);
