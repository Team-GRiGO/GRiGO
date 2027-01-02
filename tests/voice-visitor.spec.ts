import { expect, test, type Page, type Route } from "@playwright/test";

const origin = "http://127.0.0.1:3001";
const home = origin + "/?site=founder-a";
const headers = { "access-control-allow-origin": origin, "access-control-allow-credentials": "true" };
const pottery = {
  name: "흙손공방",
  color: "#8a4b2f",
  config: {
    review: { enabled: true, prompt: "수업은 어떠셨나요?", tags: ["설명이 쉬워요", "또 오고 싶어요"], requireComment: false },
    survey: {
      enabled: true,
      title: "수업 설문",
      questions: [
        { id: "ease", type: "rating", label: "설명은 이해하기 쉬웠나요?", required: true },
        { id: "how", type: "choice", label: "어떻게 알고 오셨나요?", required: true, options: ["지인 소개", "검색"] },
        { id: "next", type: "text", label: "다음에 만들고 싶은 것", required: false },
        { id: "more", type: "long", label: "더 나아졌으면 하는 점", required: false },
      ],
    },
    consentPurpose: "수업과 안내를 개선하는 데 사용",
  },
};
// 설문만 받고 대표 색이 아주 밝은 다른 업종
const bike = {
  name: "바퀴상점",
  color: "#fff3b0",
  config: {
    review: { enabled: false, prompt: "", tags: [], requireComment: false },
    survey: {
      enabled: true,
      title: "이용 설문",
      questions: [{ id: "why", type: "choice", label: "어떤 일로 오셨나요?", required: true, options: ["점검", "펑크"] }],
    },
    consentPurpose: "수리와 안내를 개선하는 데 사용",
  },
};
type Shop = { name: string; color: string; config: object };
type Reply = { status: number; json?: object } | "lost";
const sections = (html: string) => ({
  schemaVersion: 2,
  theme: "clean-blue",
  blocks: [{ id: "hero", type: "Hero", props: { title: "소개", html } }],
});
const CHANGED = { status: 409, json: { detail: "VOICE_CHANGED" } };

// 의견 API만 흉내 낸다. offer를 바꾸면 다음 조회부터 새 설정이 오고, replies를 다 쓰면 201로 답한다.
async function setup(page: Page, shop: Shop = pottery, { login = false, collect = false, spec = {} as object } = {}) {
  const site = {
    siteId: "founder-a",
    releaseId: "v1",
    login,
    collect,
    spec: {
      schemaVersion: 1,
      siteName: shop.name,
      brandColor: shop.color,
      blocks: [{ id: "h", type: "heading", text: "어서 오세요" }],
      ...spec,
    },
  };
  await page.route("**/sites/founder-a", (route) => route.fulfill({ headers, json: site }));
  await page.route("**/auth/me?*", (route) => route.fulfill({ headers, json: {} }));
  await page.route("**/sites/founder-a/booking", (route) =>
    route.fulfill({ headers, json: { open: false, sessions: [] } }));
  const server = {
    offer: { status: 200, json: { open: true, voiceVersion: "v1", config: shop.config } as object },
    replies: [] as Reply[],
    asked: 0,
    sent: [] as { key: string; body: any }[],
    hold: undefined as Promise<void> | undefined,
  };
  await page.route("**/sites/founder-a/voice", (route) => {
    server.asked++;
    return route.fulfill({ headers, ...server.offer });
  });
  await page.route("**/sites/founder-a/voice/entries", async (route: Route) => {
    const request = route.request();
    if (request.method() === "OPTIONS") return route.fallback();
    server.sent.push({ key: request.headers()["idempotency-key"], body: request.postDataJSON() });
    await server.hold;
    const reply = server.replies.shift() ?? { status: 201, json: { entryId: "e" } };
    return reply === "lost" ? route.abort() : route.fulfill({ headers, ...reply });
  });
  return server;
}
const review = (page: Page) => page.getByRole("dialog", { name: "리뷰 쓰기" });
async function write(page: Page, text = "그릇 두 개를 완성했어요.") {
  await page.getByRole("button", { name: "리뷰 쓰기" }).click();
  const box = review(page);
  await box.locator(".voice-stars label").nth(3).click();
  await box.getByText("설명이 쉬워요").click();
  await box.getByLabel("후기").fill(text);
  await box.getByRole("checkbox", { name: /동의해요/ }).check();
  return box;
}
const submit = (page: Page) => page.locator("dialog[open] .apply-send");

test("의견 · 리뷰를 보내고 다시 열면 비어 있으며 쓴 글을 어디에도 남기지 않는다", async ({ page }) => {
  const server = await setup(page, pottery, { collect: true });
  await page.route("**/sites/founder-a/events", (route) => route.fulfill({ headers, status: 204 }));
  const logs: string[] = [];
  const urls: string[] = [];
  page.on("console", (m) => logs.push(m.text()));
  page.on("request", (r) => urls.push(r.url() + (r.url().includes("/voice/") ? "" : (r.postData() ?? ""))));
  await page.goto(home);
  const box = await write(page, "비밀스러운 후기");
  await expect(box.getByText("별점, 해당하는 점, 후기")).toBeVisible();
  await expect(box.getByText("이름 없이 흙손공방에 전달돼요.")).toBeVisible();
  await expect(box.locator(".voice-count")).toHaveText("8 / 1,000");
  let free!: () => void;
  server.hold = new Promise((done) => { free = done; });
  await submit(page).click();
  await expect(submit(page)).toHaveText("보내는 중");
  await expect(box.getByLabel("후기")).toBeDisabled();
  free();
  await expect(box.getByRole("status")).toContainText("리뷰를 보냈어요");
  await expect(submit(page)).toBeFocused();
  expect(server.sent).toHaveLength(1);
  expect(server.sent[0].body).toEqual({
    kind: "review", voiceVersion: "v1", rating: 4, tags: ["설명이 쉬워요"], comment: "비밀스러운 후기", consent: true,
  });
  await submit(page).click();
  const open = page.getByRole("button", { name: "리뷰 쓰기" });
  await expect(open).toBeFocused();
  await open.click();
  await expect(box.getByLabel("후기")).toHaveValue("");
  await expect(box.getByRole("checkbox", { name: /동의해요/ })).not.toBeChecked();
  expect(urls.join()).toContain("/events");
  const kept = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }) + location.href);
  expect(kept + logs.join() + decodeURIComponent(urls.join())).not.toContain("비밀스러운");
});

test("의견 · 다른 업종은 켠 설문만 보이고 없는 답은 보내지 않는다", async ({ page }) => {
  const server = await setup(page, bike, { login: true });
  await page.goto(home);
  const open = page.getByRole("button", { name: "설문 참여하기" });
  await expect(open).toHaveCSS("background-color", "rgb(255, 243, 176)");
  await expect(page.getByRole("button", { name: "리뷰 쓰기" })).toHaveCount(0);
  await open.click();
  const box = page.getByRole("dialog", { name: "이용 설문" });
  // 로그인한 방문자의 회원 번호는 함께 저장되므로 이름 없이 전달된다고 하지 않는다.
  await expect(box.getByText("바퀴상점에 전달돼요.")).toBeVisible();
  await expect(box.getByText("이름 없이")).toHaveCount(0);
  await expect(box.getByText("설문에 답한 내용, 로그인한 경우 회원 번호")).toBeVisible();
  await box.getByText("펑크").click();
  await box.getByRole("checkbox").check();
  await submit(page).click();
  await expect(box.getByRole("status")).toContainText("설문을 보냈어요");
  expect(server.sent[0].body).toEqual({ kind: "survey", voiceVersion: "v1", answers: { why: "펑크" }, consent: true });
});

test("의견 · 빠뜨린 항목을 옆에 알리고 첫 항목으로 옮긴다", async ({ page }) => {
  const server = await setup(page);
  server.replies = [
    { status: 422, json: { detail: { fields: { consent: "동의가 필요해요.", how: "꼭 필요한 항목이에요." } } } },
    { status: 422, json: { detail: { fields: { ease: "꼭 필요한 항목이에요." } } } },
    { status: 422, json: { detail: [{ type: "missing" }] } },
  ];
  await page.goto(home);
  await page.getByRole("button", { name: "설문 참여하기" }).click();
  const box = page.getByRole("dialog", { name: "수업 설문" });
  await submit(page).click();
  await expect(box.getByRole("alert")).toHaveText("표시한 항목을 확인해 주세요.");
  const how = box.getByRole("radiogroup", { name: "어떻게 알고 오셨나요?" });
  await expect(how).toHaveAttribute("aria-invalid", "true");
  await expect(how).toHaveAccessibleDescription("꼭 필요한 항목이에요.");
  await expect(box.getByRole("radio", { name: "지인 소개" })).toBeFocused();
  await expect(box.getByRole("checkbox")).toHaveAccessibleDescription(/동의가 필요해요/);
  await submit(page).click();
  await expect(box.getByRole("radio", { name: "1점" })).toBeFocused();
  await expect(how).toHaveAttribute("aria-invalid", "false");
  await submit(page).click();
  await expect(box.getByRole("alert")).toContainText("보내지 못했어요.");
});

test("의견 · 실패하면 같은 번호로 다시 보내고 내용을 고치면 새 번호를 쓴다", async ({ page }) => {
  const server = await setup(page);
  server.replies = ["lost", { status: 500, json: {} }, { status: 429, json: {} }, { status: 409, json: { detail: "key reused" } }];
  await page.goto(home);
  const box = await write(page);
  await submit(page).click();
  await expect(box.getByRole("alert")).toContainText("다시 눌러도 한 번만 저장돼요.");
  await expect(submit(page)).toHaveText("다시 보내기");
  await expect(submit(page)).toBeFocused();
  // 닫았다 열어도 쓴 내용이 남는다.
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "리뷰 쓰기" }).click();
  await expect(box.getByLabel("후기")).toHaveValue("그릇 두 개를 완성했어요.");
  await submit(page).click();
  await expect.poll(() => server.sent.length).toBe(2);
  await box.getByLabel("후기").fill("고친 후기");
  await submit(page).click();
  await expect(box.getByRole("alert")).toContainText("지금은 의견이 많아 받을 수 없어요.");
  await submit(page).click();
  await expect(box.getByRole("alert")).toContainText("다시 보내 주세요.");
  await expect(submit(page)).toHaveText("리뷰 보내기");
  await submit(page).click();
  await expect(box.getByRole("status")).toContainText("리뷰를 보냈어요");
  const keys = server.sent.map((s) => s.key);
  expect(keys[1]).toBe(keys[0]);
  expect(keys[2]).not.toBe(keys[1]);
  expect(keys[3]).toBe(keys[2]);
  expect(keys[4]).not.toBe(keys[3]);
});

test("의견 · 질문이 바뀌면 글은 남기고 없어진 답을 뺀 뒤 동의를 다시 받는다", async ({ page }) => {
  const server = await setup(page);
  server.replies = [CHANGED];
  await page.goto(home);
  const box = await write(page);
  server.offer.json = {
    open: true,
    voiceVersion: "v2",
    config: { ...pottery.config, review: { ...pottery.config.review, tags: ["재료가 좋아요"], requireComment: true } },
  };
  await submit(page).click();
  await expect(box.getByRole("alert")).toHaveText("질문이 바뀌었어요. 쓴 내용은 남겨 뒀어요. 확인하고 다시 동의해 주세요.");
  await expect(box.getByLabel("후기", { exact: true })).toHaveValue("그릇 두 개를 완성했어요.");
  const consent = box.getByRole("checkbox", { name: /동의해요/ });
  await expect(consent).not.toBeChecked();
  await consent.check();
  await submit(page).click();
  await expect(box.getByRole("status")).toBeVisible();
  expect(server.sent[1].body).toMatchObject({ voiceVersion: "v2", tags: [], rating: 4 });
  expect(server.sent[1].key).not.toBe(server.sent[0].key);
});

test("의견 · 응답을 잃은 뒤 고쳤다가 되돌려도 처음 번호로 보낸다", async ({ page }) => {
  const server = await setup(page);
  server.replies = ["lost", { status: 422, json: { detail: { fields: { comment: "쓸 수 없는 글자가 있어요." } } } }];
  await page.goto(home);
  const box = await write(page, "처음 글");
  await submit(page).click();
  await expect(box.getByRole("alert")).toContainText("보내지 못했어요.");
  await box.getByLabel("후기").fill("고친 글");
  await submit(page).click();
  await expect(box.getByRole("alert")).toHaveText("표시한 항목을 확인해 주세요.");
  await box.getByLabel("후기").fill("처음 글");
  await submit(page).click();
  await expect(box.getByRole("status")).toContainText("리뷰를 보냈어요");
  expect(server.sent[1].key).not.toBe(server.sent[0].key);
  expect(server.sent[2]).toEqual(server.sent[0]);
});

test("의견 · 리뷰의 새 질문을 받는 사이에 설문이 꺼져도 쓰던 설문은 남는다", async ({ page }) => {
  const server = await setup(page);
  server.replies = [CHANGED];
  let free!: () => void;
  server.hold = new Promise((done) => { free = done; });
  await page.goto(home);
  await write(page);
  await submit(page).click();
  await expect.poll(() => server.sent.length).toBe(1);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "설문 참여하기" }).click();
  const box = page.getByRole("dialog", { name: "수업 설문" });
  await box.getByLabel("다음에 만들고 싶은 것").fill("머그컵");
  server.offer.json = {
    open: true, voiceVersion: "v2", config: { ...pottery.config, survey: { enabled: false, title: "", questions: [] } },
  };
  free();
  await expect.poll(() => server.asked).toBe(2);
  await expect(page.locator(".voice-go button")).toHaveCount(1);
  await expect(box.getByLabel("다음에 만들고 싶은 것")).toHaveValue("머그컵");
});

test("의견 · 고른 답을 취소하고 긴 글이 짧은 글로 바뀌면 줄바꿈을 뺀다", async ({ page }) => {
  const ask = (type: string) => ({
    ...bike.config,
    survey: { enabled: true, title: "이용 설문", questions: [
      { id: "star", type: "rating", label: "편했나요?", required: false },
      { id: "why", type: type, label: "바라는 점", required: false },
    ] },
  });
  const server = await setup(page, { ...bike, config: ask("long") });
  server.replies = [CHANGED];
  await page.goto(home);
  await page.getByRole("button", { name: "설문 참여하기" }).click();
  const box = page.getByRole("dialog", { name: "이용 설문" });
  await box.locator(".voice-stars label").nth(2).click();
  await expect(box.getByRole("radio", { name: "3점" })).toBeChecked();
  await box.locator(".voice-stars label").nth(2).click();
  await expect(box.getByRole("radio", { checked: true })).toHaveCount(0);
  await box.getByLabel("바라는 점").fill("첫 줄\n둘째 줄");
  // 질문 번호가 why여도 동의 안내와 섞이지 않는다.
  await expect(box.getByRole("checkbox")).toHaveAccessibleDescription(/수리와 안내를 개선하는 데 사용/);
  server.offer.json = { open: true, voiceVersion: "v2", config: ask("text") };
  await submit(page).click();
  await expect(box.getByRole("alert")).toContainText("질문이 바뀌었어요.");
  await submit(page).click();
  await expect(box.getByRole("status")).toBeVisible();
  expect(server.sent[1].body.answers).toEqual({ why: "첫 줄 둘째 줄" });
});

test("의견 · 띄어쓰기 없는 긴 제목과 목적도 폭 375 창 안에 들어온다", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 720 });
  const long = "가".repeat(40) + "a".repeat(40);
  await setup(page, { ...bike, config: {
    ...bike.config, survey: { ...bike.config.survey, title: long }, consentPurpose: "b".repeat(200),
  } });
  await page.goto(home);
  await page.getByRole("button", { name: "설문 참여하기" }).click();
  const box = page.getByRole("dialog");
  await expect(box.getByRole("button", { name: "닫기" })).toBeInViewport({ ratio: 1 });
  expect(await box.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
});

for (const [name, reply, offer] of [
  ["접수를 끄면", { status: 403, json: { detail: "voice is closed" } }, undefined],
  ["이 종류만 끄면", CHANGED, { open: true, voiceVersion: "v2", config: bike.config }],
] as [string, Reply, object | undefined][])
  test(`의견 · 쓰는 동안 ${name} 마감을 알리고 글은 남긴다`, async ({ page }) => {
    const server = await setup(page);
    server.replies = [reply];
    await page.goto(home);
    const box = await write(page);
    if (offer) server.offer.json = offer;
    await submit(page).click();
    await expect(box.getByRole("status")).toContainText("지금은 의견을 받지 않아요.");
    await submit(page).click();
    await page.getByRole("button", { name: "리뷰 쓰기" }).click();
    await expect(box.getByLabel("후기")).toHaveValue("그릇 두 개를 완성했어요.");
  });

for (const [name, offer] of [
  ["닫힌 접수", { status: 200, json: { open: false, voiceVersion: null, config: null } }],
  ["없는 공개본", { status: 404, json: { detail: "no public page" } }],
  ["지원하지 않는 서버", { status: 501, json: {} }],
  ["서버 오류", { status: 503, json: {} }],
] as const)
  test(`의견 · ${name}에서는 아무것도 보이지 않는다`, async ({ page }) => {
    const server = await setup(page);
    server.offer = offer;
    await page.goto(home);
    await expect(page.getByRole("heading", { name: "어서 오세요" })).toBeVisible();
    await expect.poll(() => server.asked).toBe(1);
    await expect(page.getByText("이용해 보셨나요?")).toHaveCount(0);
    await expect(page.getByRole("alert").filter({ hasText: /./ })).toHaveCount(0);
  });

test("의견 · 키보드만으로 폭 375에서 리뷰를 보낸다", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 667 });
  const server = await setup(page);
  await page.goto(home);
  const open = page.getByRole("button", { name: "리뷰 쓰기" });
  await open.focus();
  await page.keyboard.press("Enter");
  const box = review(page);
  await expect(box.getByRole("button", { name: "닫기" })).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Space");
  for (let i = 0; i < 4; i++) await page.keyboard.press("ArrowRight");
  await expect(box.getByRole("radio", { name: "5점" })).toBeChecked();
  const star = box.locator(".voice-stars label").last();
  await expect(star).toHaveCSS("outline-style", "solid");
  const size = (await star.boundingBox())!;
  expect(Math.min(size.width, size.height)).toBeGreaterThanOrEqual(44);
  await page.keyboard.press("Tab");
  await page.keyboard.press("Space");
  await expect(box.getByRole("checkbox", { name: "설명이 쉬워요" })).toBeChecked();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await page.keyboard.type("좋았어요");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Space");
  for (const node of [page.locator("html"), box])
    expect(await node.evaluate((e) => e.scrollWidth - e.clientWidth)).toBe(0);
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(box.getByRole("status")).toBeVisible();
  expect(server.sent[0].body).toMatchObject({ rating: 5, tags: ["설명이 쉬워요"], comment: "좋았어요", consent: true });
  await page.keyboard.press("Enter");
  await expect(open).toBeFocused();
});

// CI에는 받은 화면 코드가 없다. 그리는 일은 저장소의 section-page.js가 하고 나머지는 가짜로 답한다.
async function fakeSections(page: Page) {
  const files: Record<string, string> = {
    "review/render.js": 'export const render = ({ sections }) => sections.map((s) => s.props.html).join("");',
    "start.js": "export const start = []; export const fonts = [];",
    "lengths.js": "export default {};",
    "site.css": "",
  };
  await page.route("**/sections/**", (route) => {
    const name = new URL(route.request().url()).pathname.split("/sections/")[1];
    if (name === "page.js") return route.fulfill({ path: "packages/renderer/section-page.js" });
    return route.fulfill({
      body: files[name] ?? "",
      contentType: name.endsWith(".css") ? "text/css" : "text/javascript",
    });
  });
}
for (const width of [1280, 375])
  test(`의견 · 섹션 페이지는 폭 ${width}에서 iframe 안의 맨 끝에 놓는다`, async ({ page }) => {
    await page.setViewportSize({ width, height: 720 });
    await fakeSections(page);
    await setup(page, pottery, { spec: sections('<section style="height:1500px"><h1>흙손공방</h1></section>') });
    await page.goto(home);
    const frame = page.frameLocator("iframe.section-page");
    const open = frame.getByRole("button", { name: "설문 참여하기" });
    await expect(open).toHaveCount(1);
    await expect(open).not.toBeInViewport();
    await page.mouse.move(100, 300);
    await page.mouse.wheel(0, 5000);
    await expect(open).toBeInViewport({ ratio: 1 });
    const first = frame.getByRole("button", { name: "리뷰 쓰기" });
    await expect(first).toHaveCSS("background-color", "rgb(138, 75, 47)");
    expect(await frame.locator("html").evaluate((e) => e.scrollWidth - e.clientWidth)).toBe(0);
    expect(await frame.locator(".voice").evaluate((e) =>
      !!(document.querySelector(".site-page")!.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING))).toBe(true);
    await first.click();
    const box = review(page);
    await expect(box).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(box).toBeHidden();
    await expect(first).toBeFocused();
  });

test("의견 · 새 공개본으로 iframe 안을 다시 그려도 버튼이 하나 남는다", async ({ page }) => {
  await fakeSections(page);
  await setup(page);
  let version = 1;
  await page.route("**/sites/founder-a", (route) => route.fulfill({ headers, json: {
    siteId: "founder-a", releaseId: "v" + version, formVersion: String(version),
    spec: {
      ...sections(`<section><h1>공개본 ${version}</h1><a href="#" data-action="open-apply">문의하기</a></section>`),
      siteName: pottery.name, brandColor: pottery.color,
      form: { title: "문의", purpose: "답변", submitLabel: "보내기", doneMessage: "고마워요.", fields: [] },
    },
  } }));
  await page.route("**/sites/founder-a/submissions", (route) =>
    route.request().method() === "OPTIONS" ? route.fallback() : route.fulfill({ headers, status: 409, json: {} }));
  await page.goto(home);
  const frame = page.frameLocator("iframe.section-page");
  await expect(frame.getByRole("button", { name: "리뷰 쓰기" })).toHaveCount(1);
  await frame.getByRole("link", { name: "문의하기" }).click();
  await page.getByRole("dialog", { name: "문의" }).getByRole("checkbox").check();
  version = 2;
  await submit(page).click();
  await expect(frame.getByRole("heading", { name: "공개본 2" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(frame.getByRole("button", { name: "리뷰 쓰기" })).toHaveCount(1);
  await frame.getByRole("button", { name: "리뷰 쓰기" }).click();
  await expect(review(page)).toBeVisible();
});

test("의견 · 섹션 파일을 받지 못하면 버튼을 보여주지 않는다", async ({ page }) => {
  await page.route("**/sections/**", (route) => route.fulfill({ status: 404 }));
  const server = await setup(page, pottery, { spec: sections("<section></section>") });
  await page.goto(home);
  await expect(page.getByText("화면을 그리는 파일을 받지 못했어요.")).toBeVisible();
  await expect.poll(() => server.asked).toBe(1);
  await expect(page.getByText("이용해 보셨나요?")).toHaveCount(0);
});

test("의견 · 창업자가 켠 접수에 실제 서버로 리뷰를 보낸다", async ({ page }) => {
  const control = "http://127.0.0.1:8000/v1/sites/founder-b/voice";
  // 관리 API 호출도 브라우저에서 보낸다. 모의 개발 토큰이라 실제 계정과 무관하다.
  const call = (url: string, body?: object) =>
    page.evaluate(async ([url, body]) => {
      const res = await fetch(url as string, {
        method: body ? "POST" : "GET",
        headers: { Authorization: "Bearer dev-b", "Content-Type": "application/json" },
        body: body ? JSON.stringify(body) : undefined,
      });
      return { status: res.status, json: await res.json() };
    }, [url, body] as const);
  await page.goto(origin + "/?site=founder-b");
  expect((await call(control, pottery.config)).status).toBe(200);
  expect((await call(control + "/open", { open: true })).status).toBe(200);
  try {
    await page.reload();
    await page.getByRole("button", { name: "리뷰 쓰기" }).click();
    const box = review(page);
    await submit(page).click();
    await expect(box.getByText("별점을 선택해 주세요.")).toBeVisible();
    await expect(box.getByText("동의가 필요해요.")).toBeVisible();
    await box.locator(".voice-stars label").nth(4).click();
    await box.getByLabel("후기").fill("실제 서버로 보낸 후기");
    await box.getByRole("checkbox", { name: /동의해요/ }).check();
    // 쓰는 동안 창업자가 질문을 바꾼다.
    await call(control, { ...pottery.config, consentPurpose: "새 수업을 준비하는 데 사용" });
    await submit(page).click();
    await expect(box.getByRole("alert")).toContainText("질문이 바뀌었어요.");
    await expect(box.getByText("새 수업을 준비하는 데 사용")).toBeVisible();
    await box.getByRole("checkbox", { name: /동의해요/ }).check();
    await submit(page).click();
    await expect(box.getByRole("status")).toContainText("리뷰를 보냈어요");
    const { json } = await call(control + "/entries");
    expect(json.items[0]).toMatchObject({ kind: "review", memberId: null, payload: { rating: 5, comment: "실제 서버로 보낸 후기" } });
  } finally {
    await call(control + "/open", { open: false });
  }
});
