import { test, expect, APIRequestContext, Locator, Page, Request, Route } from "@playwright/test";
import { readFileSync } from "node:fs";
const demo = JSON.parse(readFileSync("fixtures/demo.json", "utf8"));
// 관리 API의 모의 로그인으로 들어가 Studio 첫 화면에서 로그인 확인이 끝날 때까지 기다린다.
// 모의 인증은 구글이 창업자 A, 카카오가 창업자 B다.
// 한 사이트는 동시에 2건까지 만든다. 시험이 시작한 작업이 서버에서 끝난 뒤에 다음 시험으로 넘어간다.
const started: Promise<string>[] = [];
test.afterEach(async ({ request }) => {
  const headers = { Authorization: "Bearer dev-a" };
  for (const id of new Set(await Promise.all(started.splice(0))))
    await expect
      .poll(async () => {
        const url = "http://127.0.0.1:8000/v1/sites/founder-a/generations/" + id;
        return (await (await request.get(url, { headers })).json()).status;
      })
      .not.toBe("running");
});
async function signIn(page: Page, provider = "google") {
  page.on("response", (r) => {
    if (r.status() === 202 && /\/generations(\/[^/]+\/edits)?$/.test(r.url()))
      started.push(r.json().then((job) => job.jobId, () => "none"));
  });
  await page.goto(`http://127.0.0.1:8000/v1/auth/${provider}/start`);
  await expect(page).toHaveURL("http://127.0.0.1:3000/");
  await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  // 서버에 만들던 초안이 있는지 확인하기 전에는 보낼 수 없다.
  await expect(page.getByRole("button", { name: "보내기" })).toBeEnabled();
}
// 모든 시험이 서버 하나를 함께 쓴다. 앞 시험의 공개 기록이 보이지 않게 이력을 비워 두고, 이력을 보는 시험만 푼다.
const HISTORY = /\/releases$/;
// 서버의 초안도 모든 시험이 함께 쓴다. 앞 시험의 초안이 열리거나 저장이 409로 막히지 않게,
// 초안이 없는 것처럼 답하고 저장은 받은 그대로 돌려준다. 초안을 보는 시험만 푼다.
const DRAFT = /\/sites\/[^/]+\/draft$/;
const AI_REQUEST = /\/generations(?:\/[^/]+\/edits)?$/;
// Fake draft versions are unrelated to the shared backend; these fixtures use the legacy client contract.
const legacyAIBody = (route: Route) => {
  const body = route.request().postDataJSON();
  delete body.version;
  return JSON.stringify(body);
};
const legacyAIRequest = (route: Route) => {
  if (route.request().method() !== "POST") return route.fallback();
  return route.continue({ postData: legacyAIBody(route) });
};
const fakeDraft = async (page: Page) => {
  await page.route(AI_REQUEST, legacyAIRequest);
  await page.route(DRAFT, (route) => {
    if (route.request().method() === "GET") return route.fulfill(answer({ detail: "Not Found" }, 404));
    if (route.request().method() !== "POST") return route.fallback();
    const body = route.request().postDataJSON();
    return route.fulfill(answer({ ...body, version: body.version + 1, savedAt: new Date().toISOString() }));
  });
};
async function realDraft(page: Page) {
  await page.unroute(DRAFT);
  await page.unroute(AI_REQUEST, legacyAIRequest);
}
test.beforeEach(async ({ page }) => {
  await page.route(HISTORY, (route) =>
    route.request().method() === "GET" ? route.fulfill(answer([])) : route.fallback(),
  );
  await fakeDraft(page);
});
// 공개하기는 확인 화면을 열고, 거기서 한 번 더 눌러야 공개된다. 처음 공개할 때만 확인란을 체크한다.
async function publish(page: Page, again = false) {
  const name = again ? "다시 공개하기" : "공개하기";
  await page.getByRole("banner").getByRole("button", { name, exact: true }).click();
  const sheet = page.getByRole("region", { name: "미리보기" });
  if (!again) await sheet.getByLabel("내용을 모두 확인했어요").check();
  await sheet.getByRole("button", { name, exact: true }).click();
  await expect(page.getByRole("heading", { name: "사이트를 공개했어요" })).toBeVisible();
  await sheet.getByRole("button", { name: "편집 화면으로 가기" }).click();
  await expect(page.getByRole("button", { name: "공개 내리기", exact: true })).toBeVisible();
}
test("M01–06 · integrated mock", async ({ page, context, browser }) => {
  // Six flows across separate browser contexts can exceed a minute on a cold CI worker.
  // Keep the same per-action and assertion deadlines so broken interactions still fail fast.
  test.setTimeout(120_000);
  await page.goto("http://127.0.0.1:3000");
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  const avatar = page.getByAltText("내 프로필");
  await expect(prompt).toBeVisible();
  await expect(avatar).toBeHidden();
  await page.getByRole("button", { name: "로그인", exact: true }).click();
  await expect(page).toHaveURL(/#login$/);
  // 관리 API(모의 인증)를 거쳐 첫 화면으로 돌아온다.
  await page.getByRole("button", { name: "Google로 로그인" }).click();
  await expect(avatar).toBeVisible();
  // 로그아웃은 계정 메뉴 안에 있다. 서버 로그아웃이 끝나면 첫 화면(메인 홈)으로 간다.
  await page.getByRole("button", { name: /계정 메뉴$/ }).click();
  await page.getByRole("button", { name: "로그아웃" }).click();
  await expect(prompt).toBeVisible();
  await expect(avatar).toBeHidden();
  await page.getByRole("button", { name: "로그인", exact: true }).click();
  await page.getByRole("button", { name: "Google로 로그인" }).click();
  await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "보내기" })).toBeEnabled();
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  await expect(page).toHaveURL(/#make$/);
  await expect(avatar).toBeVisible();
  const me = page.getByRole("button", { name: "Demo Founder" });
  await me.click();
  await expect(me).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("heading", { name: "계정" })).toBeVisible();
  const account = page.getByRole("region", { name: "미리보기" });
  await expect(account.getByText("Demo Founder", { exact: true })).toBeVisible();
  await expect(page.getByText("구글로 로그인했어요")).toBeVisible();
  // 회원탈퇴는 확인 팝업만 열고, 관리 API에 탈퇴가 생기기 전까지 탈퇴하기를 막아 둔다.
  await page.getByRole("button", { name: "회원탈퇴" }).click();
  const leave = page.getByRole("alertdialog", { name: "정말 탈퇴할까요?" });
  await expect(leave).toBeVisible();
  await leave.getByLabel("위 내용을 모두 확인했어요").check();
  await expect(leave.getByRole("button", { name: "탈퇴하기" })).toBeDisabled();
  await leave.getByRole("button", { name: "취소" }).click();
  await expect(leave).toBeHidden();
  await page.getByRole("button", { name: "사이트", exact: true }).click();
  const chat = page.getByRole("region", { name: "채팅" });
  const ship = page.getByRole("button", { name: "공개하기", exact: true });
  await expect(chat.getByText(demo.a.prompt)).toBeVisible();
  await expect(ship).toBeDisabled();
  // 첫 화면으로 나가도 계정 메뉴의 ‘내 사이트 가기’로 돌아온다.
  // 초안이 있는데 새로 입력하면 덮어쓰기 전에 묻는다.
  await page.getByRole("link", { name: "GRIGO 첫 화면" }).click();
  await page.getByRole("button", { name: /계정 메뉴$/ }).click();
  await expect(page.getByRole("button", { name: "내 사이트 가기" })).toBeVisible();
  await page.keyboard.press("Escape");
  await prompt.fill("카페 사이트를 새로 만들어줘");
  await prompt.press("Enter");
  const renew = page.getByRole("alertdialog", { name: "새로 만들까요?" });
  await expect(renew).toBeVisible();
  await renew.getByRole("button", { name: "내 사이트 가기" }).click();
  await expect(page).toHaveURL(/#make$/);
  await expect(chat.getByText(demo.a.prompt)).toBeVisible();
  const b = await context.newPage();
  await b.goto("http://127.0.0.1:3001/?site=founder-b");
  await expect(b.getByText(demo.b.current.blocks[0].text)).toBeVisible();
  await b.getByRole("button", { name: "로그인", exact: true }).click();
  await b.getByRole("button", { name: "카카오 로그인" }).click();
  await expect(b.getByText("카카오 계정으로 로그인했어요")).toBeVisible();
  // 창업자 B는 쿠키가 따로인 브라우저(다른 프로필)에서 자기 계정으로 로그인해 대시보드를 본다.
  // A의 로그인은 그대로 남는다.
  const owner = await (await browser.newContext()).newPage();
  await signIn(owner, "kakao");
  await owner.goto("http://127.0.0.1:3000/#make");
  await owner.getByRole("button", { name: "분석", exact: true }).click();
  // 채팅으로 보고하고, 화면에는 방문자와 페이지 반응을 보여준다. 결제는 다루지 않는다.
  await expect(owner.getByLabel("채팅").getByText(/방문자는 144명/)).toBeVisible();
  const data = owner.getByLabel("미리보기", { exact: true });
  await expect(data.getByRole("heading", { level: 1 })).toHaveText("오늘 144명이 왔고, 18명이 버튼을 눌렀어요");
  // 발표일(12월 30일)에 열었을 때 제목의 ‘오늘’과 기준일이 맞는다.
  await expect(data.locator(".g-data-from")).toContainText("2026년 12월 30일 기준");
  await expect(owner.getByLabel("채팅")).toContainText("12월 30일 방문자는 144명");
  // 예시 기록이어도 합성 데이터라고 따로 적지 않는다.
  await expect(data).not.toContainText("합성 데이터");
  // 몇 명이 왔나요, 어디까지 봤나요, 버튼은 몇 명이 눌렀나요 세 장으로 나눈다.
  await expect(data.locator(".g-chapter > header h2")).toHaveText([
    "몇 명이 왔나요?",
    "어디까지 봤나요?",
    "버튼은 몇 명이 눌렀나요?",
  ]);
  // 숫자 옆에 전날과의 차이, 이름 옆에 전날 숫자. 줄어든 사람은 늘면 빨강이다.
  const numbers = data.getByRole("list", { name: "전날과 비교" }).getByRole("listitem");
  await expect(numbers).toHaveText([
    "끝까지 본 사람전날 45명52명↑ 7명좋아졌어요",
    "수업 소개 다음에 줄어든 사람전날 50명59명↑ 9명나빠졌어요",
  ]);
  await expect(numbers.first().locator("em")).toHaveClass("g-good");
  await expect(numbers.last().locator("em")).toHaveClass("g-bad");
  // 버튼은 본 사람 중 누른 비율 하나를 고리로 보여준다.
  await expect(data.getByRole("img", { name: "버튼을 본 52명 중 18명이 눌렀어요" })).toBeVisible();
  await expect(data.getByLabel("버튼을 누른 비율 35%")).toHaveText("35%↑ 1%좋아졌어요");
  // 좋고 나쁨을 색으로만 알리지 않는다.
  await expect(data.getByRole("img", { name: "전날보다 9명 늘어 나빠졌어요" })).toBeVisible();
  // 하루 한 명으로 센다는 안내는 기준 줄의 툴팁으로 둔다.
  await expect(data.getByRole("button", { name: "세는 법" })).toHaveAccessibleDescription(/하루에 한 명으로 세요/);
  await expect(data.getByText("+24명")).toBeVisible();
  // 구간과 버튼 상세. 오늘과 전날을 바꿔 볼 수 있고, 가장 많이 줄어든 구간을 표시한다.
  const pick = data.getByRole("group", { name: "구간 및 버튼 분석 날짜" });
  const rows = data.getByRole("list", { name: "구간별로 본 사람" }).getByRole("listitem");
  await expect(rows.nth(1)).toHaveText("다음 −59명120명수업 소개");
  await expect(rows.nth(1)).toHaveClass("on");
  await pick.getByRole("button", { name: "어제" }).click();
  await expect(pick.getByRole("button", { name: "어제" })).toHaveAttribute("aria-pressed", "true");
  await expect(rows.nth(1)).toHaveText("다음 −50명101명수업 소개");
  // 어제를 볼 때는 그 전날과 비교하지 않는다.
  await expect(numbers).toHaveCount(0);
  await expect(data.getByRole("img", { name: "버튼을 본 45명 중 15명이 눌렀어요" })).toBeVisible();
  await expect(data.getByLabel("버튼을 누른 비율 33%")).toHaveText("33%");
  await pick.getByRole("button", { name: "오늘" }).click();
  await expect(rows.nth(1)).toHaveText("다음 −59명120명수업 소개");
  // 카드가 본문 폭을 모두 쓴다.
  const paper = (await data.locator(".g-data").boundingBox())!.width;
  for (const card of await data.locator(".g-stat").all())
    expect((await card.boundingBox())!.width).toBe(paper);
  await expect(owner.locator("body")).not.toContainText(/결제는|결제했어요|신청 코드/);
  await data.getByRole("button", { name: "개선 시안 보기" }).click();
  await data.getByRole("button", { name: "V2 적용" }).click();
  await expect(owner.getByRole("status")).toContainText("V2를 적용했어요");
  // 새로고침해도 실제 공개 이력에서 적용한 상태를 되살린다.
  await owner.reload();
  await owner.getByRole("button", { name: "분석", exact: true }).click();
  await data.getByRole("button", { name: "개선 시안 보기" }).click();
  await expect(owner.getByRole("status")).toContainText("V2를 적용했어요");
  await expect(data.getByRole("button", { name: "V2 적용" })).toHaveCount(0);
  await expect(data.getByRole("link", { name: "공개 페이지 보기" })).toHaveAttribute(
    "href",
    "http://127.0.0.1:3001/?site=founder-b&owner=1",
  );
  await b.reload();
  await expect(b.getByText(demo.b.candidate.blocks[0].text)).toBeVisible();
  await expect(b.getByText("카카오 계정으로 로그인했어요")).toBeVisible();
  await page.getByRole("button", { name: "사이트", exact: true }).click();
  await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  // 채팅 요청으로 초안을 고친다(모의 AI는 첫 블록의 글을 요청 문장으로 바꾼다). 빈 글은 보내지 않는다.
  const ask = chat.getByLabel("바꾸고 싶은 점");
  await ask.press("Enter");
  await expect(chat.locator(".g-me")).toHaveCount(1);
  await ask.fill("배경을 바꿔줘");
  await ask.press("Enter");
  await expect(chat.locator(".g-me")).toHaveCount(2);
  await expect(ask).toHaveValue("");
  await expect(chat.getByText("페이지를 바꿨어요.")).toBeVisible();
  const title = page.locator('[data-block="title"]');
  const field = page.getByLabel("제목", { exact: true });
  const tools = page.getByRole("toolbar", { name: "편집 도구" });
  await expect(title).toContainText("배경을 바꿔줘");
  // 되돌리면 고치기 전의 작업으로 함께 돌아가 아래에서 그대로 공개된다.
  await tools.getByRole("button", { name: "되돌리기" }).click();
  await expect(title).toContainText(demo.a.spec.blocks[0].text);
  // 미리보기 위의 사이트 이름으로 페이지 목록을 열고, 메인 페이지를 골라도 수정한 내용이 남는다.
  await title.click();
  await expect(field).toBeHidden();
  await tools.getByRole("button", { name: "글 고치기" }).click();
  await field.fill("토요 클래스");
  await field.press("Enter");
  await expect(title).toContainText("토요 클래스");
  const pages = page.getByRole("navigation", { name: "페이지 이동" });
  const site = pages.locator("button[aria-expanded]");
  await site.click();
  await page.keyboard.press("Escape");
  await expect(site).toHaveAttribute("aria-expanded", "false");
  await site.click();
  // 추가한 페이지가 없으면 메인 페이지만 있다.
  await expect(pages.getByRole("listitem")).toHaveText(["메인 페이지"]);
  await pages.getByRole("button", { name: "메인 페이지" }).click();
  await expect(site).toHaveAttribute("aria-expanded", "false");
  await expect(pages.getByRole("listitem")).toHaveCount(0);
  await expect(title).toContainText("토요 클래스");
  await page.locator(".handle").first().click();
  await page.getByRole("button", { name: "사이트 이름 변경" }).click();
  const rename = page.getByRole("dialog", { name: "사이트 이름 변경" });
  const nameInput = rename.getByRole("textbox");
  await nameInput.fill("   ");
  await expect(rename.getByRole("button", { name: "저장" })).toBeDisabled();
  await nameInput.fill("주말 공방");
  await rename.getByRole("button", { name: "저장" }).click();
  await expect(site).toContainText("주말 공방");
  await publish(page);
  const a = await context.newPage();
  await a.goto("http://127.0.0.1:3001/?site=founder-a");
  await expect(a.getByText("토요 클래스")).toBeVisible();
  await expect(a).toHaveTitle("주말 공방");
  // 공개한 뒤 고치면 다시 공개할 수 있게 돌아온다.
  await title.click();
  await field.fill("일요 클래스");
  await field.press("Enter");
  await publish(page, true);
  await a.reload();
  await expect(a.getByText("일요 클래스")).toBeVisible();
  // 되돌린 내용도 새로 공개된다.
  await tools.getByRole("button", { name: "되돌리기" }).click();
  await publish(page, true);
  await a.reload();
  await expect(a.getByText("토요 클래스")).toBeVisible();
  // 새로고침해도 공개한 편집본에서 이어서 고친다.
  await page.reload();
  await expect(title).toContainText("토요 클래스");
});

test("제작 화면 · 만들고 있는 작업이 많으면 안내하고 쓴 글을 돌려놓는다", async ({ page }) => {
  await page.route("**/generations", (route) => route.fulfill(answer({ detail: "busy" }, 429)));
  await signIn(page);
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  const text = "지금 만들고 있는 작업이 많아요. 잠시 뒤 다시 보내주세요.";
  const message = page.getByText(text);
  await expect(message).toBeVisible();
  expect(await message.innerText()).toBe(text.replace(". ", ".\n"));
  await expect(page.getByText(/사이트를 만들지 못했어요/)).toBeHidden();
  const ask = page.getByLabel("바꾸고 싶은 점");
  await expect(ask).toHaveValue(demo.a.prompt);
  await page.unroute("**/generations");
  await ask.press("Enter");
  await expect(page.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
});

test("제작 화면 · 생성 실패 뒤 다시 보내기", async ({ page }) => {
  await page.route("**/generations", (route) => route.abort());
  await signIn(page);
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  const ask = page.getByLabel("바꾸고 싶은 점");
  await expect(page.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
  await expect(ask).toHaveValue(demo.a.prompt);
  await page.unroute("**/generations");
  // 분석을 보는 중에도 실패한 요청을 다시 보낼 수 있다.
  await page.getByRole("button", { name: "분석", exact: true }).click();
  await ask.press("Enter");
  await expect(page.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  // 분석에서 공개하기를 누르면 바로 공개하지 않고 공개할 화면을 먼저 보여준다.
  await page.getByRole("button", { name: "공개하기", exact: true }).click();
  await page.getByRole("button", { name: "더 고치기" }).click();
  const block = (id: string) => page.locator(`[data-block="${id}"]`);
  await expect(block("title")).toBeVisible();
  await expect(page.getByRole("status")).toBeHidden();

  // 고르고 지우고 되돌린다. 버튼이 가리키는 부분은 먼저 지울 수 없다.
  const tool = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await expect(tool("지우기")).toBeDisabled();
  await expect(tool("되돌리기")).toBeDisabled();
  await block("course").click();
  await tool("지우기").click();
  await expect(page.getByRole("status")).toContainText("버튼을 먼저");
  await expect(block("course")).toBeVisible();
  await block("details").click();
  await page.keyboard.press("Delete");
  await expect(block("details")).toBeHidden();
  await tool("되돌리기").click();
  await expect(block("details")).toBeVisible();
  await tool("다시 하기").click();
  await expect(block("details")).toBeHidden();
  await page.keyboard.press("ControlOrMeta+z");
  await expect(block("details")).toBeVisible();
  // 두 번 누르면 바로 고치고, Esc와 빈 글은 원래 글을 남긴다.
  // 고치는 동안에도 글의 크기와 자리, 글꼴이 그대로다.
  const looks = (id: string, inside: string) =>
    block(id).evaluate((el, inside) => {
      const at = el.querySelector(inside)!,
        box = at.getBoundingClientRect(),
        css = getComputedStyle(at);
      return [box.x, box.y, box.width, box.height]
        .map(Math.round)
        .concat([css.fontSize, css.fontWeight, css.color] as never[]);
    }, inside);
  for (const [id, shown] of [
    ["title", "h2"],
    ["details", ".primary"],
    ["course", "p"],
  ]) {
    await tool("선택").click();
    const still = await looks(id, shown);
    await block(id).dblclick();
    await expect(block(id).locator("textarea")).toBeFocused();
    expect(await looks(id, ".edit-text")).toEqual(still);
    await page.keyboard.press("Escape");
  }
  await tool("선택").click();
  await block("course").dblclick();
  const words = page.getByLabel("글", { exact: true });
  const before = await words.inputValue();
  await words.fill("다른 글");
  await words.press("Escape");
  await expect(block("course")).toContainText(before);
  await tool("글 고치기").click();
  await words.fill(" ");
  await words.press("Enter");
  await expect(block("course")).toContainText(before);
  // 막대 오른쪽에서 미리보기 너비를 바꾼다.
  const sheet = page.locator(".g-sheet");
  await expect(tool("PC")).toHaveAttribute("aria-pressed", "true");
  await tool("모바일").click();
  await expect(sheet).toHaveCSS("max-width", "380px");
  await tool("PC").click();
  await expect(sheet).not.toHaveCSS("max-width", "380px");
  // 요소를 누르면 채팅에 담기고, 다른 요소를 누르면 바뀐다.
  const about = page.getByRole("list", { name: "요청할 부분" });
  await tool("선택").click();
  await block("details").click();
  await expect(about).toHaveText("버튼");
  await block("course").click();
  await expect(about).toHaveText("글");
  // PC는 채팅이 옆에 있어 채팅으로 가는 버튼이 없다.
  await expect(tool("AI에게 요청")).toBeHidden();
  await about.getByRole("button").click();
  await expect(about).toBeHidden();
  await expect(page.locator(".picked")).toHaveCount(0);
  await block("title").click();
  await expect(about).toHaveText("제목");
  await ask.fill("더 짧게");
  await ask.press("Enter");
  await expect(about).toBeHidden();
  await expect(page.locator(".g-me .g-about")).toHaveText(/^제목 · /);
  await expect(page.getByText("제목을 바꿨어요.")).toBeVisible();

  // 첫 화면과 같은 입력창이다. 빈 글로는 첨부가 남고, 보내면 비운다.
  const box = page.locator(".g-side .g-prompt");
  const files = page.getByRole("list", { name: "첨부한 파일" });
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "파일 첨부" }).click();
  await (
    await chooser
  ).setFiles({
    name: "menu.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("x"),
  });
  const data = await page.evaluateHandle(() => {
    const data = new DataTransfer();
    data.items.add(new File(["브랜드 로고 설명"], "logo.txt"));
    return data;
  });
  await box.dispatchEvent("dragenter", { dataTransfer: data });
  await expect(page.getByText("파일을 여기에 올려주세요")).toBeVisible();
  await page.locator(".g-drop").dispatchEvent("drop", { dataTransfer: data });
  await expect(files.getByRole("listitem")).toHaveCount(2);
  await ask.press("Enter");
  await expect(files.getByRole("listitem")).toHaveCount(2);
  await ask.fill("로고를 넣어줘");
  await ask.press("Enter");
  await expect(page.getByText("페이지를 바꿨어요.", { exact: true })).toBeVisible();
  await expect(files).toBeHidden();
});

test("분석 · 만들기에 실패한 뒤 질문해도 새 사이트를 만들지 않는다", async ({ page }) => {
  await signIn(page);
  let sent = 0;
  await page.route("**/generations", (route) => {
    sent++;
    return route.abort();
  });
  await make(page);
  const ask = page.getByLabel("바꾸고 싶은 점");
  await expect(ask).toHaveValue(demo.a.prompt);
  expect(sent).toBe(1);
  await page.getByRole("button", { name: "분석", exact: true }).click();
  await ask.fill("방문자가 왜 줄었어?");
  await ask.press("Enter");
  await expect(page.getByText("채팅으로 요청하는 기능은 준비하고 있어요.")).toBeVisible();
  expect(sent).toBe(1);
  // 내 사이트로 돌아가 보낸 글은 그대로 새로 만드는 요청이다.
  await page.getByRole("button", { name: "사이트", exact: true }).click();
  await ask.fill("꽃집 홈페이지를 만들어줘");
  await ask.press("Enter");
  await expect.poll(() => sent).toBe(2);
});

test("제작 화면 · 다시 만들기가 실패해도 이전 초안을 공개한다", async ({
  page,
}) => {
  await signIn(page);
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  const title = page.locator('[data-block="title"]');
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  await title.dblclick();
  await page.getByLabel("제목", { exact: true }).fill("이전 초안");
  await page.keyboard.press("Enter");
  await expect(button("되돌리기")).toBeEnabled();
  await page.evaluate(() => (location.hash = ""));
  await prompt.fill("mock:fail");
  await prompt.press("Enter");
  // 초안이 있으니 덮어쓰기 전에 묻는다.
  await page
    .getByRole("alertdialog", { name: "새로 만들까요?" })
    .getByRole("button", { name: "새로 만들기" })
    .click();
  // 만드는 동안에는 이전 초안을 고치거나 공개할 수 없다.
  await expect(title).toContainText("이전 초안");
  await expect(button("되돌리기")).toBeHidden();
  await expect(button("공개하기")).toBeDisabled();
  await expect(page.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
  await publish(page);
  await page.goto("http://127.0.0.1:3001/?site=founder-a");
  await expect(page.getByText("이전 초안")).toBeVisible();
});

test("새로고침 · 공개하지 않은 직접 편집을 이어서 고친다", async ({ page }) => {
  const { title, retitle, button } = await drafted(page);
  await page.unroute(POLL);
  await retitle("직접 고친 제목");
  await expect(title).toContainText("직접 고친 제목");
  await page.reload();
  await expect(title).toContainText("직접 고친 제목");
  await expect(button("공개하기")).toBeEnabled();
  // 되살린 내용이 그대로 공개된다.
  await publish(page);
  await page.goto("http://127.0.0.1:3001/?site=founder-a");
  await expect(page.getByText("직접 고친 제목")).toBeVisible();
});

// 같은 초안을 두 창에서 열고 다른 창에서 먼저 공개한다. 탭에 남는 값은 창마다 따로라 옮겨 넣는다.
async function twoWindows(page: Page) {
  const here = await drafted(page);
  here.held.on = false;
  await here.retitle("이 창에서 고친 제목");
  const kept = await page.evaluate(() => JSON.stringify(sessionStorage));
  const other = await page.context().newPage();
  await other.route(HISTORY, (route) =>
    route.request().method() === "GET" ? route.fulfill(answer([])) : route.fallback(),
  );
  await fakeDraft(other);
  await other.addInitScript((saved) => {
    if (sessionStorage.length) return;
    for (const [key, value] of Object.entries(JSON.parse(saved)))
      sessionStorage.setItem(key, String(value));
  }, kept);
  await other.goto("http://127.0.0.1:3000/#make");
  const title = other.locator('[data-block="title"]');
  await expect(title).toContainText("이 창에서 고친 제목");
  return {
    ...here,
    other,
    async retitleOther(text: string) {
      await title.dblclick();
      await other.getByLabel("제목", { exact: true }).fill(text);
      await other.keyboard.press("Enter");
      await expect(title).toContainText(text);
    },
    pop: page.getByRole("alertdialog", { name: "다른 창에서 공개한 내용이 있어요" }),
  };
}
const live = "http://127.0.0.1:8001/sites/founder-a";

test("다른 창에서 공개한 뒤 · 새로고침하면 이 창에서 고친 내용을 골라 다시 공개한다", async ({ page }) => {
  const { chat, ask, title, button, send, other, retitleOther, pop } = await twoWindows(page);
  await retitleOther("다른 창에서 공개한 제목");
  await publish(other);
  // 채팅과 공개 모두 거절되고, 새로고침하면 고를 수 있다고 알린다.
  await send("부제를 바꿔줘");
  await expect(chat.getByText("새로고침하면 어떤 내용으로 이어서 고칠지 고를 수 있어요.")).toBeVisible();
  await expect(ask).toHaveValue("부제를 바꿔줘");
  const sheet = page.getByRole("region", { name: "미리보기" });
  await button("공개하기").click();
  await sheet.getByLabel("내용을 모두 확인했어요").check();
  await sheet.getByRole("button", { name: "공개하기", exact: true }).click();
  await expect(sheet.getByRole("status")).toHaveText(
    "다른 창에서 이미 공개했어요.\n새로고침하면 어떤 내용을 공개할지 고를 수 있어요.",
    { useInnerText: true },
  );
  // 고르기 전에는 Esc로 닫히지 않고, 다시 새로고침해도 묻는다.
  await page.reload();
  await expect(pop).toBeVisible();
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  await expect(pop).toBeVisible();
  await page.reload();
  await expect(pop).toBeVisible();
  // 좁은 화면에서는 버튼을 위아래로 쌓는다.
  await page.setViewportSize({ width: 375, height: 740 });
  const [top, bottom] = await Promise.all(
    (await pop.getByRole("button").all()).map((b) => b.boundingBox()),
  );
  expect(bottom!.y).toBeGreaterThanOrEqual(top!.y + top!.height);
  await page.setViewportSize({ width: 1280, height: 720 });
  // 첫 화면에 다녀와도 다시 묻는다.
  await page.evaluate(() => (location.hash = ""));
  await expect(pop).toBeHidden();
  await page.evaluate(() => (location.hash = "make"));
  await pop.getByRole("button", { name: "이 창에서 고친 내용 쓰기" }).click();
  await expect(pop).toBeHidden();
  await expect(title).toContainText("이 창에서 고친 제목");
  // 고르기만 해서는 공개된 사이트가 바뀌지 않는다.
  expect(await (await page.request.get(live)).text()).toContain("다른 창에서 공개한 제목");
  await publish(page);
  expect(await (await page.request.get(live)).text()).toContain("이 창에서 고친 제목");
});

for (const newer of [false, true]) {
  test("공개 충돌 선택 중 새로 만들기 · " + (newer ? "새 저장은 보호" : "보여 준 버전 사용"), async ({ page }) => {
    const { other, retitleOther, pop } = await twoWindows(page);
    await retitleOther("다른 창에서 공개한 제목");
    await publish(other);
    await page.reload();
    await expect(pop).toBeVisible();
    const id = await other.evaluate(() => sessionStorage.getItem("grigo-job"));
    expect(id).toBeTruthy();
    const shown = await (await page.request.get("http://127.0.0.1:8000/v1/sites/founder-a/generations/" + id, {
      headers: { Authorization: "Bearer dev-a" },
    })).json();
    const saved = { jobId: shown.jobId, revision: shown.revision, spec: shown.spec, version: 41 };
    if (newer) saved.version = 42;
    if (newer) saved.spec = { ...saved.spec, blocks: saved.spec.blocks.map((b: { id: string; text: string }) =>
      b.id === "title" ? { ...b, text: "보여 준 뒤 다른 창에서 저장한 제목" } : b) };
    let saves = 0;
    await page.unroute(DRAFT);
    await page.route(DRAFT, (route) => {
      if (route.request().method() === "GET") return route.fulfill(answer(saved));
      saves++;
      return route.fulfill(answer({}, 409));
    });
    await page.unroute(AI_REQUEST, legacyAIRequest);
    const versions: number[] = [];
    await page.route(AI_REQUEST, (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      versions.push(route.request().postDataJSON().version);
      return route.fulfill(answer({}, 422));
    });
    await page.evaluate(() => (location.hash = ""));
    await make(page);
    if (newer) {
      await expect(page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })).toBeVisible();
      expect(versions).toEqual([]);
    } else {
      await expect.poll(() => versions).toEqual([41]);
    }
    expect(saves).toBe(0);
    await other.close();
  });
}

for (const changed of [false, true]) {
  test("공개 충돌 후 생성 재시도 · " + (changed ? "다른 창의 새 편집은 거절" : "429와 작업 실패 뒤에도 본 버전 유지"), async ({ page }) => {
    await realDraft(page);
    const mine = { jobId: "mine", revision: 1, spec: demo.a.spec };
    const other = { jobId: "other", revision: 2, spec: { ...demo.a.spec, siteName: "다른 창" } };
    let saved = { ...other, version: 41 };
    const sent: number[] = [], saves: number[] = [];
    await page.addInitScript((first) => {
      sessionStorage.setItem("grigo-user", "owner");
      sessionStorage.setItem("grigo-job", first.jobId);
      sessionStorage.setItem("grigo-draft", JSON.stringify(first));
      sessionStorage.setItem("grigo-version", "7");
    }, mine);
    await page.route("**/v1/auth/me", (route) =>
      route.fulfill(answer({ userId: "owner", siteId: "founder-a", name: "시험", provider: "google" })));
    await page.route("**/questions", (route) => route.fulfill(answer({ questions: [] })));
    await page.route(DRAFT, (route) => {
      if (route.request().method() === "GET") return route.fulfill(answer(saved));
      saves.push(route.request().postDataJSON().version);
      return route.fulfill(answer({ detail: "invalid job or revision" }, 409));
    });
    await page.route(POLL, (route) => {
      const id = route.request().url().split("/").pop();
      if (id === "failed") return route.fulfill(answer({ jobId: id, status: "failed", revision: 1 }));
      const result = id === mine.jobId ? { ...mine, conflict: { jobId: other.jobId, releaseId: "v2" } } : saved;
      return route.fulfill(answer({ ...result, status: "succeeded" }));
    });
    await page.route(AI_REQUEST, (route) => {
      const version = route.request().postDataJSON().version;
      sent.push(version);
      if (version !== saved.version) return route.fulfill(answer({ detail: "draft changed elsewhere" }, 409));
      if (sent.length === 1) return route.fulfill(answer({}, 429));
      if (sent.length === 2) return route.fulfill(answer({ jobId: "failed", status: "running" }, 202));
      if (sent.length === 3) {
        saved = { ...saved, jobId: "next", version: 42 };
        return route.fulfill(answer({ jobId: "next", status: "running" }, 202));
      }
      return route.fulfill(answer({}, 422));
    });
    await page.goto("http://127.0.0.1:3000/#make");
    await expect(page.getByRole("alertdialog", { name: "다른 창에서 공개한 내용이 있어요" })).toBeVisible();
    await page.evaluate(() => (location.hash = ""));
    const chat = await make(page);
    const retry = async () => {
      const ask = page.getByLabel("바꾸고 싶은 점");
      await expect(ask).toHaveValue(demo.a.prompt);
      await ask.press("Enter");
      await page.getByRole("alertdialog", { name: "새로 만들까요?" }).getByText("새로 만들기").click();
    };
    await expect(chat.getByText(/지금 만들고 있는 작업이 많아요/)).toBeVisible();
    // The old draft may autosave after the rejection. It must never borrow 41.
    await expect.poll(() => saves).toEqual([7]);
    await retry();
    await expect(chat.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
    expect(await page.evaluate(() => sessionStorage.getItem("grigo-version"))).toBe("7");
    if (changed) saved = { ...saved, version: 42, spec: { ...saved.spec, siteName: "다른 창의 새 편집" } };
    await retry();
    const conflict = page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" });
    if (changed) await conflict.getByText("새로 불러오기").click();
    else await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
    await expect.poll(() => page.evaluate(() => sessionStorage.getItem("grigo-version"))).toBe("42");
    expect(sent).toEqual([41, 41, 41]);
    expect(saves).toEqual([7]);
    // A new draft or an explicit reload ends the retry. The next request uses 42.
    await page.evaluate(() => (location.hash = ""));
    await make(page);
    await expect.poll(() => sent).toEqual([41, 41, 41, 42]);
  });
}

for (const scenario of ["429", "작업 실패", "멈추기", "다른 창 저장"] as const) {
  test("같은 작업 공개 충돌 후 생성 재시도 · " + scenario, async ({ page }) => {
    await realDraft(page);
    const mine = { jobId: "same", revision: 1, spec: { ...demo.a.spec, siteName: "이 창의 제목" } };
    const published = { jobId: mine.jobId, revision: 2, spec: demo.a.spec };
    let saved = { ...published, version: 4 };
    const sent: number[] = [], saves: number[] = [];
    await page.addInitScript((first) => {
      sessionStorage.setItem("grigo-user", "owner");
      sessionStorage.setItem("grigo-job", first.jobId);
      sessionStorage.setItem("grigo-draft", JSON.stringify(first));
      sessionStorage.setItem("grigo-version", "4");
    }, mine);
    await page.route("**/v1/auth/me", (route) =>
      route.fulfill(answer({ userId: "owner", siteId: "founder-a", name: "시험", provider: "google" })));
    await page.route("**/questions", (route) => route.fulfill(answer({ questions: [] })));
    await page.route(DRAFT, (route) => {
      if (route.request().method() === "GET") return route.fulfill(answer(saved));
      const body = route.request().postDataJSON();
      saves.push(body.version);
      if (body.jobId !== published.jobId || body.revision !== published.revision || body.version !== saved.version)
        return route.fulfill(answer({ detail: "draft changed elsewhere" }, 409));
      saved = { ...body, version: saved.version + 1 };
      return route.fulfill(answer(saved));
    });
    await page.route(CANCEL, (route) => route.fulfill(answer({ errorCode: "CANCELLED" })));
    await page.route(POLL, (route) => {
      const id = route.request().url().split("/").pop();
      if (id === "first") return route.fulfill(answer({
        jobId: id, status: scenario === "멈추기" ? "running" : "failed", revision: 1,
      }));
      return route.fulfill(answer({ ...(id === "same" ? published : saved), status: "succeeded" }));
    });
    await page.route(AI_REQUEST, (route) => {
      const version = route.request().postDataJSON().version;
      sent.push(version);
      if (version !== saved.version) return route.fulfill(answer({ detail: "draft changed elsewhere" }, 409));
      if (sent.length === 1) {
        if (scenario === "429" || scenario === "다른 창 저장") return route.fulfill(answer({}, 429));
        return route.fulfill(answer({ jobId: "first", status: "running" }, 202));
      }
      saved = { ...published, jobId: "next", version: 6 };
      return route.fulfill(answer({ jobId: "next", status: "running" }, 202));
    });

    await page.goto("http://127.0.0.1:3000/#make");
    await expect(page.getByRole("alertdialog", { name: "다른 창에서 공개한 내용이 있어요" })).toBeVisible();
    await page.evaluate(() => (location.hash = ""));
    const chat = await make(page);
    if (scenario === "멈추기") {
      await expect.poll(() => sent).toEqual([4]);
      await chat.getByRole("button", { name: "만들기 멈추기" }).click();
    }
    await expect.poll(() => page.evaluate(() => sessionStorage.getItem("grigo-version"))).toBe("5");
    expect(saved.spec.siteName).toBe(mine.spec.siteName);
    if (scenario === "다른 창 저장") saved = { ...saved, version: 6, spec: { ...saved.spec, siteName: "다른 창의 제목" } };
    const ask = page.getByLabel("바꾸고 싶은 점");
    await expect(ask).toHaveValue(demo.a.prompt);
    await ask.press("Enter");
    await page.getByRole("alertdialog", { name: "새로 만들까요?" }).getByText("새로 만들기").click();
    await expect.poll(() => sent).toEqual([4, 5]);
    const conflict = page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" });
    if (scenario === "다른 창 저장") {
      await expect(conflict).toBeVisible();
      expect(saved.spec.siteName).toBe("다른 창의 제목");
    } else {
      await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
      await expect(conflict).toHaveCount(0);
    }
    expect(saves).toEqual([4]);
    expect(sent).toEqual([4, 5]);
  });
}

test("다른 창에서 공개한 뒤 · 공개된 내용을 고르거나 두 내용이 같으면 묻지 않는다", async ({ page }) => {
  const { title, other, retitleOther, pop } = await twoWindows(page);
  await publish(other);
  // 두 내용이 같으면 묻지 않는다.
  await page.reload();
  await expect(title).toContainText("이 창에서 고친 제목");
  await expect(pop).toHaveCount(0);
  await retitleOther("다른 창에서 공개한 제목");
  await publish(other, true);
  await page.reload();
  await pop.getByRole("button", { name: "공개된 내용 쓰기" }).click();
  await expect(title).toContainText("다른 창에서 공개한 제목");
  // 고른 뒤에는 새로고침해도 다시 묻지 않는다.
  await page.reload();
  await expect(title).toContainText("다른 창에서 공개한 제목");
  await expect(pop).toHaveCount(0);
});

for (const useMine of [true, false]) {
  test("다른 창에서 AI로 고쳐 공개한 뒤 · " + (useMine ? "내 초안" : "공개본"), async ({ page }) => {
    const { chat, title, send, other, pop } = await twoWindows(page);
    const ask = other.getByLabel("바꾸고 싶은 점");
    await ask.fill("다른 창의 AI 제목");
    await ask.press("Enter");
    await expect(other.locator('[data-block="title"]')).toContainText("다른 창의 AI 제목");
    await publish(other);
    await send("제목을 바꿔줘");
    await expect(chat.getByText("새로고침하면 어떤 내용으로 이어서 고칠지 고를 수 있어요.")).toBeVisible();
    await page.route(POLL, async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      if (body.status !== "succeeded") return route.fulfill({ response });
      const label = body.conflict ? "내 초안" : "공개본";
      await route.fulfill({
        response,
        json: {
          ...body,
          notes: [{ id: "note", title: label + " 확인", detail: "확인해 주세요", required: true }],
          questions: [{ id: "q", label: "수업", text: label + " 질문", type: "text" }],
        },
      });
    });
    await page.reload();
    await pop.getByRole("button", { name: useMine ? "이 창에서 고친 내용 쓰기" : "공개된 내용 쓰기" }).click();
    const expected = useMine ? "이 창에서 고친 제목" : "다른 창의 AI 제목";
    const selected = useMine ? "내 초안" : "공개본";
    const rejected = useMine ? "공개본" : "내 초안";
    for (const suffix of [" 확인", " 질문"]) {
      await expect(chat.getByText(selected + suffix, { exact: true })).toBeVisible();
      await expect(chat.getByText(rejected + suffix, { exact: true })).toHaveCount(0);
    }
    await page.unroute(POLL);
    await expect(title).toContainText(expected);
    await page.reload();
    await expect(title).toContainText(expected);
    if (!useMine) {
      await send("선택 후 다시 고친 제목");
      await expect(title).toContainText("선택 후 다시 고친 제목");
    }
    await publish(page);
    expect(await (await page.request.get(live)).text()).toContain(useMine ? expected : "선택 후 다시 고친 제목");
  });
}

test("채팅에서 주제를 바꾸면 확인 후 새 주제로 생성하고 실패하면 초안을 보존한다", async ({ page }) => {
  const { chat, held, title, ask, send } = await drafted(page);
  held.on = false;
  const original = await title.innerText();
  const pop = page.getByRole("alertdialog", { name: "새로 만들까요?" });
  const prompt = "직장인을 위한 기타 클래스 홍보 페이지로 바꿔줘";
  await send(prompt);
  await expect(pop).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(ask).toHaveValue(prompt);
  await page.route("**/generations", (route) => route.fulfill(answer({}, 422)));
  const pottery = "도예 공방 사이트로 바꿔줘. 주말 일정을 넣어줘.";
  for (const text of [
    "코딩 학원을 " + pottery,
    "코딩 학원 말고 " + pottery,
    "코딩 학원 대신 " + pottery,
    "요가 수업을 소개하는 페이지로 만들어줘",
    "수채화를 배우는 원데이 클래스 페이지로 바꿔줘",
    "초등학생을 대상으로 하는 코딩 학원 사이트로 바꿔줘",
    "웹 디자인 학원 사이트로 바꿔줘",
    "코딩 학원 홍보 페이지로 만들어줘. 할인 대신 무료 체험 페이지로 만들어줘",
    "코딩 학원 홍보 페이지로 만들어줘. 할인 말고 무료 체험 페이지로 만들어줘",
    "사진을 가르치는 학원 사이트로 바꿔줘",
  ]) {
    await send(text);
    const posted = page.waitForRequest(/\/generations$/);
    await pop.getByRole("button", { name: "새로 만들기" }).click();
    const wanted = /^코딩 학원 (?:말고|대신) /.test(text) ? pottery : text;
    expect((await posted).postDataJSON().prompt).toBe(wanted);
    // 이전 실패 안내도 화면에 남아 있다. 이번 요청이 입력창에 돌아올 때까지 기다린다.
    await expect(ask).toHaveValue(wanted);
    await expect(chat.getByText(/사이트를 만들지 못했어요/).last()).toBeVisible();
    await expect(ask).toBeEnabled();
  }
  await expect(title).toHaveText(original, { useInnerText: true });
  await page.unroute("**/generations");
  await send(prompt);
  await pop.getByRole("button", { name: "새로 만들기" }).click();
  await expect(title).toContainText(prompt);
});

test("채팅에서 제목·모양·언어·길이는 새로 만들지 않고 현재 초안을 수정한다", async ({ page }) => {
  const { held, send, title } = await drafted(page);
  held.on = false;
  for (const text of [
    "제목을 도예 공방 사이트로 바꿔줘",
    "더 고급스러운 사이트로 바꿔줘",
    "더 밝은 느낌의 페이지로 바꿔줘",
    "모바일에서 보기 좋은 페이지로 바꿔줘",
    "영어 페이지로 바꿔줘",
    "한 페이지로 만들어줘",
  ]) {
    await send(text);
    await expect(title).toContainText(text);
  }
});

test("다시 만들기에 실패한 뒤 · 고른 부분이 없으면 새로 만들기 전에 묻는다", async ({ page }) => {
  const { chat, held, ask, title, retitle, button, send } = await drafted(page);
  held.on = false;
  await retitle("이전 초안");
  await page.evaluate(() => (location.hash = ""));
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill("mock:fail");
  await prompt.press("Enter");
  await button("새로 만들기").click();
  const failed = chat.getByText(/사이트를 만들지 못했어요/);
  await expect(failed).toBeVisible();
  const posts: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && /\/(generations|edits)$/.test(r.url())) posts.push(r.url());
  });
  const pop = page.getByRole("alertdialog", { name: "새로 만들까요?" });
  const file = page.getByRole("button", { name: "메모.txt 삭제" });
  await chat.locator('input[type="file"]').setInputFiles({
    name: "메모.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("메모"),
  });
  // Esc로 닫으면 보내지 않고 쓴 글과 첨부가 남는다.
  await send("mock:fail");
  await expect(pop).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(pop).toBeHidden();
  await expect(ask).toHaveValue("mock:fail");
  await expect(file).toBeVisible();
  expect(posts).toEqual([]);
  // 새로 만들기를 골라 또 실패해도 이전 초안은 남고, 다시 보낼 수 있게 첨부도 되돌려놓는다.
  await ask.press("Enter");
  await pop.getByRole("button", { name: "새로 만들기" }).click();
  await expect(failed).toHaveCount(2);
  await expect(file).toBeVisible();
  await expect(title).toContainText("이전 초안");
  // 지금 사이트 고치기를 고르면 쓴 글로 이전 초안을 고친다.
  await send("제목을 짧게 줄여줘");
  await pop.getByRole("button", { name: "지금 사이트 고치기" }).click();
  await expect(title).toContainText("제목을 짧게 줄여줘");
  await expect(ask).toHaveValue("");
  expect(posts.map((url) => EDITS.test(url))).toEqual([false, true]);
  await page.reload();
  await expect(chat.getByText(demo.a.prompt)).toBeVisible();
  await expect(chat.getByText("mock:fail")).toHaveCount(0);
});

test("제작 화면 · 페이지 요청이 아니면 안내하고 쓴 글과 이전 초안을 남긴다", async ({ page }) => {
  const notPage =
    "저는 페이지를 만드는 일을 도와드려요. 어떤 페이지를 만들고 싶은지 알려주세요. 예: 토요일 요가 수업 소개 페이지";
  const { chat, ask, title, retitle, button } = await drafted(page);
  await page.unroute(POLL);
  await retitle("이전 초안");
  const first = await job(page);
  let errorCode = "NOT_PAGE_REQUEST";
  await page.route(POLL, (route) =>
    route.fulfill(answer({ jobId: "x", status: "failed", errorCode })),
  );
  await page.evaluate(() => (location.hash = ""));
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill("현재 모델은?");
  await prompt.press("Enter");
  await button("새로 만들기").click();
  await expect(chat.getByText(notPage)).toBeVisible();
  await expect(chat.getByText(/사이트를 만들지 못했어요/)).toHaveCount(0);
  await expect(ask).toHaveValue("현재 모델은?");
  await expect(title).toContainText("이전 초안");
  await expect.poll(() => job(page)).toBe(first);
  await expect(button("공개하기")).toBeEnabled();
  // 다른 실패는 지금 문구 그대로다.
  errorCode = "INVALID_OUTPUT";
  await page.evaluate(() => (location.hash = ""));
  await prompt.fill("꽃집");
  await prompt.press("Enter");
  await button("새로 만들기").click();
  await expect(
    chat.getByText("사이트를 만들지 못했어요. 내용을 확인하고 다시 보내주세요."),
  ).toBeVisible();
  await expect(chat.getByText(notPage)).toHaveCount(0);
});

test("새로고침 · 다시 만들기에 실패해도 이전 초안이 남는다", async ({ page }) => {
  const { chat, title, retitle, button } = await drafted(page);
  await page.unroute(POLL);
  await retitle("이전 초안");
  const first = await job(page);
  await page.evaluate(() => (location.hash = ""));
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill("mock:fail");
  await prompt.press("Enter");
  await button("새로 만들기").click();
  await expect.poll(() => job(page)).not.toBe(first);
  // 만드는 중에 새로고침해도 이전 초안이 보인다.
  await page.reload();
  await expect(title).toContainText("이전 초안");
  await expect(chat.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
  await expect.poll(() => job(page)).toBe(first);
  await page.reload();
  await expect(title).toContainText("이전 초안");
  await expect(chat.getByText(demo.a.prompt)).toBeVisible();
  await expect(chat.getByText("mock:fail")).toHaveCount(0);
  await expect(button("공개하기")).toBeEnabled();
});

test("다시 만들기에 실패한 뒤 · 고른 부분은 새로 만들지 않고 고친다", async ({ page }) => {
  const { chat, held, ask, title, about, retitle, button } = await drafted(page);
  held.on = false;
  await retitle("이전 초안");
  await page.evaluate(() => (location.hash = ""));
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill("mock:fail");
  await prompt.press("Enter");
  await button("새로 만들기").click();
  await expect(chat.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
  await title.click();
  await expect(about).toContainText("제목");
  const edits = page.waitForRequest(EDITS);
  await ask.fill("고른 제목만 바꾸기");
  await ask.press("Enter");
  expect((await edits).postDataJSON().selected).toBe("title");
  await expect(title).toContainText("고른 제목만 바꾸기");
  // 새로고침해도 실패한 요청이 아니라 초안을 만든 요청이 남는다.
  await page.reload();
  await expect(title).toContainText("고른 제목만 바꾸기");
  await expect(chat.getByText(demo.a.prompt)).toBeVisible();
  await expect(chat.getByText("mock:fail")).toHaveCount(0);
});

test("로그인이 풀린 뒤 · 같은 계정이면 초안을 이어 쓰고 다른 계정이면 지운다", async ({ page }) => {
  const { title, retitle, send } = await drafted(page);
  await page.unroute(POLL);
  await retitle("로그인이 풀리기 전 제목");
  await expect(title).toContainText("로그인이 풀리기 전 제목");
  const expired = async (route: Route) => {
    await page.context().clearCookies();
    await route.fulfill(answer({}, 401));
  };
  await page.route(EDITS, expired);
  await send("제목을 바꿔줘");
  await expect(page).toHaveURL(/#login$/);
  await expect(page.getByText("로그인이 풀리기 전 제목")).toHaveCount(0);
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  await expect(title).toContainText("로그인이 풀리기 전 제목");
  // 로그인하지 않은 채 새로 열어도 남아 있다가, 다른 계정으로 로그인하면 지워진다.
  await page.context().clearCookies();
  await page.reload();
  await expect(page).toHaveURL(/#login$/);
  expect(await job(page)).not.toBeNull();
  await signIn(page, "kakao");
  expect(await job(page)).toBeNull();
  expect(await page.evaluate(() => sessionStorage.getItem("grigo-draft"))).toBeNull();
});

test("로그인이 풀리면 만들기와 공개도 로그인 화면으로 보낸다", async ({ page }) => {
  const expired = async (route: Route) => {
    if (route.request().method() !== "POST") return route.fallback();
    await page.context().clearCookies();
    await route.fulfill(answer({}, 401));
  };
  const { button } = await drafted(page);
  await page.route(HISTORY, expired);
  await button("공개하기").click();
  await page.getByLabel("내용을 모두 확인했어요").check();
  await page
    .getByRole("region", { name: "미리보기" })
    .getByRole("button", { name: "공개하기", exact: true })
    .click();
  await expect(page).toHaveURL(/#login$/);
  await signIn(page);
  await page.route("**/generations", expired);
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  // 다시 로그인하면 초안이 남아 있어 새로 만들기 전에 묻는다.
  await button("새로 만들기").click();
  await expect(page).toHaveURL(/#login$/);
  await expect(page.getByText(/사이트를 만들지 못했어요/)).toHaveCount(0);
});

test("공개 확인 · 공개하지 못한 이유를 알리고 응답이 없으면 잠금을 푼다", async ({ page }) => {
  const { held, button } = await drafted(page);
  held.on = false;
  const sheet = page.getByRole("region", { name: "미리보기" });
  const go = sheet.getByRole("button", { name: "공개하기", exact: true });
  const unsure = "공개됐는지 확인하지 못했어요.\n공개하기를 다시 눌러 확인해주세요.";
  let act: (route: Route) => unknown = () => {};
  await page.route(HISTORY, (route) =>
    route.request().method() === "POST" ? act(route) : route.fallback(),
  );
  await button("공개하기").click();
  await sheet.getByLabel("내용을 모두 확인했어요").check();
  for (const [status, text, detail] of [
    [403, "로그인한 계정이 바뀌어서 공개하지 못했어요.\n새로고침한 뒤 계정을 확인해주세요."],
    [409, "다른 창에서 이미 공개했어요.\n새로고침해도 안 되면 새로 만들어주세요."],
    [422, "지금 페이지에 공개할 수 없는 내용이 있어요.\n내용을 고친 뒤 다시 공개해주세요."],
    [422, "아직 지원하지 않는 기능으로 가는 버튼이 있어 공개하지 못했어요.\n채팅으로 그 버튼을 바꿔 달라고 하거나 페이지를 새로 만들어주세요.", "UNKNOWN_FEATURE"],
    [500, unsure],
  ] as const) {
    act = (route) => route.fulfill(answer({ detail }, status));
    await go.click();
    await expect(sheet.getByRole("status")).toHaveText(text, { useInnerText: true });
  }
  // 좁은 화면에서도 버튼 아래의 안내가 가려지지 않는다.
  await page.setViewportSize({ width: 375, height: 740 });
  await page.getByRole("button", { name: "화면 보기", exact: true }).click();
  await go.click();
  await expect(sheet.getByRole("status")).toBeInViewport({ ratio: 1 });
  await page.setViewportSize({ width: 1280, height: 720 });
  // 답이 오지 않으면 10초 뒤에 다시 누를 수 있다.
  act = () => {};
  await go.click();
  await expect(sheet.getByRole("status")).toHaveCount(0);
  await expect(sheet.getByRole("status")).toHaveText(unsure, { useInnerText: true, timeout: 15_000 });
  await expect(go).toBeEnabled();
  act = (route) => route.fallback();
  await page.unroute(HISTORY);
  await go.click();
  await expect(page.getByRole("heading", { name: "사이트를 공개했어요" })).toBeVisible();
});

test("만들기 · 2000자를 넘으면 보내지 않고, 사이트가 없으면 작업공간을 열고 만든다", async ({ page }) => {
  await signIn(page);
  let sent = 0;
  await page.route("**/generations", (route) => {
    sent++;
    return route.fulfill(answer({ jobId: "held", status: "running" }, 202));
  });
  await page.route(POLL, (route) => route.fulfill(answer({ jobId: "held", status: "running" })));
  await page.route(CANCEL, (route) => route.fulfill(answer({})));
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill("가".repeat(1500));
  await prompt.press("Enter");
  const ask = page.getByLabel("바꾸고 싶은 점");
  await expect.poll(() => job(page)).toBe("held");
  await ask.fill("나".repeat(1500));
  await page.getByRole("button", { name: "만들기 멈추기" }).click();
  await ask.press("Enter");
  await expect(page.getByText("2000자 안으로 줄여서 다시 보내주세요.")).toBeVisible();
  // 줄일 수 있게 쓴 글을 그대로 둔다.
  await expect(ask).toHaveValue("가".repeat(1500) + "\n" + "나".repeat(1500));
  expect(sent).toBe(1);
  await ask.fill("짧게 줄인 요청");
  await ask.press("Enter");
  await expect.poll(() => sent).toBe(2);

  await page.route("**/v1/auth/me", (route) =>
    route.fulfill(answer({ userId: "none", provider: "google", name: "새 계정", profileImageUrl: null, siteId: null })),
  );
  const mine = "founder-" + "0".repeat(32);
  let refused = true,
    opened = 0;
  await page.route("**/v1/auth/site", (route) => {
    opened++;
    return refused
      ? route.fulfill(answer({ detail: "Unresolved founder assignment" }, 403))
      : route.fulfill(answer({ userId: "none", provider: "google", name: "새 계정", profileImageUrl: null, siteId: mine }));
  });
  await page.goto("http://127.0.0.1:3000/");
  await expect(page.getByRole("button", { name: "보내기" })).toBeEnabled();
  await prompt.fill("꽃집 홈페이지");
  await prompt.press("Enter");
  // 작업공간을 열 수 없는 계정이면 보내지 않고 알린다.
  await expect(page.getByText("이 계정의 사이트를 확인하지 못했어요.")).toBeVisible();
  expect(sent).toBe(2);
  // 열리면 그 작업공간으로 보낸다. 로그인만 했을 때는 열지 않는다.
  refused = false;
  opened = 0;
  await page.goto("http://127.0.0.1:3000/");
  await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  expect(opened).toBe(0);
  const request = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/generations"));
  await prompt.fill("꽃집 홈페이지");
  await prompt.press("Enter");
  expect((await request).url()).toContain(`/v1/sites/${mine}/generations`);
  expect(opened).toBe(1);
});

test("파일 첨부 · 업로드 후 생성과 수정 요청에 fileIds를 함께 보내고 실패 시 안내한다", async ({ page }) => {
  await signIn(page);
  const uploaded: string[] = [];
  const sentFileIds: (string[] | undefined)[] = [];
  page.on("response", async (res) => {
    if (res.request().method() === "POST" && /\/files\?/.test(res.url()) && res.status() === 201) {
      const data = await res.json();
      uploaded.push(data.fileId);
    }
  });
  page.on("request", (req) => {
    if (req.method() === "POST" && /\/(generations|edits)$/.test(new URL(req.url()).pathname)) {
      sentFileIds.push(req.postDataJSON()?.fileIds);
    }
  });
  const attachText = (name: string, body: string) =>
    page.locator('.g-prompt input[type="file"]').setInputFiles({
      name,
      mimeType: "text/plain",
      buffer: Buffer.from(body, "utf8"),
    });
  await attachText("메뉴판.txt", "아메리카노 4500원");
  const chat = await make(page);
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  expect(uploaded).toHaveLength(1);
  expect(sentFileIds[0]).toEqual([uploaded[0]]);

  const ask = page.getByLabel("바꾸고 싶은 점");
  await ask.fill("첨부 없이 고치기");
  await ask.press("Enter");
  await expect(chat.getByText("페이지를 바꿨어요.")).toHaveCount(1);
  expect(sentFileIds[1]).toBeUndefined();

  await attachText("추가메뉴.txt", "라떼 5000원");
  await ask.fill("첨부하고 고치기");
  await ask.press("Enter");
  await expect(chat.getByText("페이지를 바꿨어요.")).toHaveCount(2);
  expect(uploaded).toHaveLength(2);
  expect(sentFileIds[2]).toEqual([uploaded[1]]);

  // 지원하지 않는 파일은 업로드를 막고 재시도 방법을 안내하며 첨부 목록을 되돌려놓는다.
  await page.locator('.g-prompt input[type="file"]').setInputFiles({
    name: "bad.exe",
    mimeType: "application/octet-stream",
    buffer: Buffer.from("MZ"),
  });
  await ask.fill("잘못된 파일 첨부");
  await ask.press("Enter");
  await expect(chat.getByText(/지원하지 않는 파일 형식이에요/)).toBeVisible();
  await expect(page.getByRole("list", { name: "첨부한 파일" }).getByText("bad.exe")).toBeVisible();

  // 실패한 첨부를 지우고 다시 성공한 뒤 첫 화면을 왕복해도 예전 첨부가 되살아나지 않는다.
  await page.getByRole("button", { name: "bad.exe 삭제" }).click();
  await ask.fill("첨부 없이 다시 고치기");
  await ask.press("Enter");
  await expect(chat.getByText("페이지를 바꿨어요.")).toHaveCount(3);
  await page.evaluate(() => (location.hash = ""));
  await page.getByRole("button", { name: /계정 메뉴$/ }).click();
  await page.getByRole("button", { name: "내 사이트 가기" }).click();
  await expect(page.getByRole("list", { name: "첨부한 파일" })).toHaveCount(0);
});

test("방문자 화면 · 없는 사이트, 서버 오류, 점검 중을 구분한다", async ({ page }) => {
  const url = "http://127.0.0.1:3001/?site=founder-b";
  const headers = {
    "access-control-allow-origin": "http://127.0.0.1:3001",
    "access-control-allow-credentials": "true",
  };
  const title = page.getByRole("heading", { level: 1 });
  const missing = "사이트를 찾을 수 없어요";
  const broken = "사이트를 불러오지 못했어요";
  const reply = async (act: (route: Route) => unknown) => {
    await page.unroute("**/sites/*");
    await page.route("**/sites/*", act);
    await page.goto(url);
  };
  // 로그인 확인까지 함께 실패해도 사이트 안내만 보인다.
  await page.route("**/auth/me?*", (route) => route.abort());
  await reply((route) => route.fulfill({ status: 500, json: {}, headers }));
  await expect(title).toHaveText(broken);
  await expect(page.getByText("로그인 상태를 확인하지 못했어요.")).toHaveCount(0);
  await reply((route) => route.abort());
  await expect(title).toHaveText(broken);
  // 공개를 내린 것이 아닌 503은 점검 중으로 보여주지 않는다.
  await reply((route) => route.fulfill({ status: 503, json: {}, headers }));
  await expect(title).toHaveText(broken);
  // 받은 내용을 그리지 못해도 오류 내용 대신 같은 화면을 보여준다.
  await reply((route) => route.fulfill({ json: { siteId: "founder-b", releaseId: "v1" }, headers }));
  await expect(title).toHaveText(broken);
  await expect(page.locator("body")).not.toContainText(/TypeError|undefined|error/i);
  // 다시 시도를 키보드로 누르면 새로 불러온다.
  await page.unroute("**/sites/*");
  await page.getByRole("button", { name: "다시 시도" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".landing")).toBeVisible();
  await expect(page.getByText(broken)).toHaveCount(0);
  await reply((route) => route.fulfill({ status: 404, json: {}, headers }));
  await expect(title).toHaveText(missing);
  await expect(page.getByRole("button")).toHaveCount(0);
  await page.goto("http://127.0.0.1:3001/?site=nobody");
  await expect(title).toHaveText(missing);
});

// CI에는 받은 화면 코드(public/sections)가 없다. 클릭 처리는 저장소의 section-page.js를 그대로 쓰고,
// 나머지는 섹션의 props.html을 이어 붙이는 가짜로 답한다. 바깥 사이트에는 접속하지 않는다.
// 새 탭의 첫 요청은 가로채기를 놓칠 수 있어, 시험 서버의 실제 주소를 바깥 링크로 쓴다. 공개 페이지(3001)와 출처가 다르다.
const SOCIAL = "http://127.0.0.1:8001/health";
const socialSpec = {
  schemaVersion: 2,
  siteName: "소셜 공방",
  theme: "light",
  blocks: [
    {
      id: "hero",
      type: "Hero",
      props: {
        title: "소셜 공방",
        html: '<section style="height:1200px"><nav><ul><li><a href="#courses">수업 보기</a></li></ul></nav><h1>소셜 공방</h1></section>',
      },
    },
    { id: "courses", type: "Cards", props: { html: '<section id="courses" style="height:600px"><h2>수업 목록</h2></section>' } },
    {
      id: "footer",
      type: "SiteFooter",
      props: { html: `<footer><a href="${SOCIAL}">인스타그램</a> <a href="tel:0212345678">02-1234-5678</a></footer>` },
    },
  ],
};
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
    if (name === "page-parts.js") return route.fulfill({ path: "packages/renderer/section-parts.js" });
    if (!(name in files)) return route.fulfill({ status: 404 });
    return route.fulfill({ body: files[name], contentType: name.endsWith(".css") ? "text/css" : "text/javascript" });
  });
}

test("섹션 페이지 · 폭 360에서 시험 결제와 약도 아래 본문까지 스크롤한다", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 640 });
  await fakeSections(page);
  await page.route("**/sites/founder-b", route => route.fulfill({
    json: { siteId: "founder-b", releaseId: "v1", spec: socialSpec,
      pages: [{ pageId: "p_info", path: "info", title: "안내", spec: socialSpec }] },
    headers: { "access-control-allow-origin": "*" },
  }));
  await page.goto("http://127.0.0.1:3001/?site=founder-b");
  await expect(page.getByRole("navigation", { name: "페이지 이동" })).toBeVisible();
  const frame = page.locator("iframe.section-page");
  await expect(frame).toBeInViewport({ ratio: 0.99 });
  const normal = await frame.evaluate(node => node.clientHeight);
  expect(normal).toBeLessThan(640);
  // 기본 CI 빌드에서는 시험 기능을 켜지 않는다. 같은 위치에 가상 카드만 추가한다.
  for (const panel of ["g-trial-checkout", "g-trial-location"]) {
    await frame.evaluate((node, name) => {
      const card = document.createElement("section");
      card.className = name;
      card.style.height = "400px";
      node.before(card);
    }, panel);
    await expect.poll(() => frame.evaluate(node => node.clientHeight)).toBeGreaterThanOrEqual(640);
  }
  await expect(frame).not.toBeInViewport();
  await page.mouse.move(25, 250);
  await page.mouse.wheel(0, 2000);
  await expect(frame).toBeInViewport({ ratio: 0.99 });
  await page.locator(".g-trial-checkout").evaluate(node => node.remove());
  expect(await frame.evaluate(node => node.clientHeight)).toBeGreaterThanOrEqual(640);
  await page.locator(".g-trial-location").evaluate(node => node.remove());
  expect(await frame.evaluate(node => node.clientHeight)).toBe(normal);
});

test("섹션 페이지 · 공개 화면의 소셜 링크는 새 탭에서 열고 페이지는 남긴다", async ({ page, context }) => {
  await fakeSections(page);
  await page.route("**/sites/founder-b", (route) =>
    route.fulfill({
      json: { siteId: "founder-b", releaseId: "v9", spec: socialSpec },
      headers: { "access-control-allow-origin": "*" },
    }),
  );
  await page.goto("http://127.0.0.1:3001/?site=founder-b");
  const frame = page.frameLocator("iframe.section-page");
  // 페이지 안 이동은 새 탭을 열지 않는다. 소셜 링크를 누르면 푸터까지 내려가므로 먼저 본다.
  await expect(frame.locator("#courses")).not.toBeInViewport();
  await frame.getByRole("link", { name: "수업 보기" }).click();
  await expect(frame.locator("#courses")).toBeInViewport();
  expect(context.pages()).toHaveLength(1);

  const social = frame.getByRole("link", { name: "인스타그램" });
  await expect(social).toHaveAttribute("rel", /noopener/);
  for (const open of [
    () => social.click(),
    () => social.press("Enter"),
    () => social.click({ button: "middle" }),
    () => social.click({ modifiers: ["ControlOrMeta"] }),
  ]) {
    const [tab] = await Promise.all([context.waitForEvent("page"), open()]);
    await expect(tab).toHaveURL(SOCIAL);
    expect(await tab.evaluate(() => window.opener)).toBeNull();
    await tab.close();
    await page.bringToFront();
  }
  await expect(page).toHaveURL("http://127.0.0.1:3001/?site=founder-b");
  await expect(frame.getByRole("heading", { name: "수업 목록" })).toHaveCount(1);

  // 전화 링크는 기본 동작을 그대로 둔다. 전화 앱은 열지 않게 기록한 뒤에 막는다.
  const tel = frame.getByRole("link", { name: "02-1234-5678" });
  await frame.locator("body").evaluate(() =>
    addEventListener("click", (e) => {
      (window.parent as any).telPrevented = e.defaultPrevented;
      e.preventDefault();
    }),
  );
  await tel.click();
  expect(await page.evaluate(() => (window as any).telPrevented)).toBe(false);
  await expect(tel).not.toHaveAttribute("target");
});

test("섹션 페이지 · 카드를 모두 뺀 탭은 함께 없애고 남은 탭을 연다", async ({ page }) => {
  await fakeSections(page);
  const html =
    '<section data-tabs><h2>수강료</h2><div role="tablist">' +
    '<button role="tab" aria-controls="p0" aria-selected="true" tabindex="0">평일</button>' +
    '<button role="tab" aria-controls="p1" aria-selected="false" tabindex="-1">주말</button></div>' +
    '<div class="weekday" role="tabpanel" id="p0"><p>평일 수업</p></div>' +
    '<div class="weekend" role="tabpanel" id="p1" hidden><p>주말 수업</p></div></section>';
  let hidden = ["@weekday.0"];
  await page.route("**/sites/founder-b", (route) =>
    route.fulfill({
      json: { siteId: "founder-b", releaseId: "v9", spec: { ...socialSpec, blocks: socialSpec.blocks.map((b) => (b.id === "courses" ? { ...b, props: { html }, hidden } : b)) } },
      headers: { "access-control-allow-origin": "*" },
    }),
  );
  await page.goto("http://127.0.0.1:3001/?site=founder-b");
  const frame = page.frameLocator("iframe.section-page");
  await expect(frame.getByText("주말 수업")).toBeVisible();
  await expect(frame.getByRole("tab")).toHaveText(["주말"]);
  await expect(frame.getByRole("tab")).toHaveAttribute("aria-selected", "true");
  hidden = ["@weekday.0", "@weekend.0"];
  await page.reload();
  await expect(frame.getByRole("heading", { name: "수강료" })).toBeVisible();
  await expect(frame.getByRole("tab")).toHaveCount(0);
});

test("섹션 페이지 · 여러 부분을 골라 입력창에 담고 한꺼번에 뺀다", async ({ page }) => {
  await fakeSections(page);
  const html =
    '<section id="courses" style="padding:80px"><h2 style="margin:0">수업 목록</h2><p>주말에 만나요</p><a class="site-button" href="#courses">신청하기</a></section>';
  const spec = { ...socialSpec, blocks: socialSpec.blocks.map((b) => (b.id === "courses" ? { ...b, props: { html } } : b)) };
  const job = { jobId: "parts", status: "succeeded", revision: 1, spec };
  let saved: any, sent: any, failed = false;
  await page.route(DRAFT, (route) => {
    if (route.request().method() === "GET") return route.fulfill(answer({ spec, jobId: "parts", revision: 1, version: 1 }));
    saved = route.request().postDataJSON();
    return route.fulfill(answer({ ...saved, version: saved.version + 1 }));
  });
  await page.route(POLL, (route) =>
    route.fulfill(answer(route.request().url().endsWith("/parts") ? job : failed ? { jobId: "held", status: "failed", revision: 1, errorCode: "GENERATION_FAILED" } : { jobId: "held", status: "running", revision: 1 })),
  );
  await page.route(EDITS, (route) => {
    sent = route.request().postDataJSON();
    return route.fulfill(answer({ jobId: "held", status: "running", revision: 1 }, 202));
  });
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  const frame = page.frameLocator("iframe.section-page");
  const title = frame.getByRole("heading", { name: "수업 목록" });
  const button = frame.getByRole("link", { name: "신청하기" });
  const picks = page.getByRole("list", { name: "요청할 부분" }).getByRole("listitem");
  const bar = page.getByRole("toolbar", { name: "편집 도구" });
  await expect(frame.locator("body")).toHaveClass(/edit/);

  // 제목부터 버튼까지 끌어서 감싼다.
  await title.scrollIntoViewIfNeeded();
  const [from, to] = [(await title.boundingBox())!, (await button.boundingBox())!];
  await page.mouse.move(from.x - 20, from.y - 20);
  await page.mouse.down();
  await page.mouse.move(from.x + 50, from.y + 20);
  await page.mouse.move(from.x + from.width + 10, to.y + to.height + 10);
  await page.mouse.up();
  await expect(picks).toHaveText(["수업 목록", "주말에 만나요", "버튼 · 신청하기"]);
  await page.getByRole("button", { name: "주말에 만나요 선택 해제" }).click();
  await expect(picks).toHaveText(["수업 목록", "버튼 · 신청하기"]);

  await bar.getByRole("button", { name: "지우기" }).click();
  await expect(title).toHaveCount(0);
  await expect(button).toHaveCount(0);
  await expect(frame.getByText("주말에 만나요")).toBeVisible();
  await expect.poll(() => saved?.spec.blocks[1].hidden?.length).toBe(2);
  await bar.getByRole("button", { name: "되돌리기" }).click();
  await expect(title).toBeVisible();

  // 하나 남은 섹션과 첫 화면은 안의 것을 모두 빼서 비우지 못한다.
  await title.click();
  await frame.getByText("주말에 만나요").click({ modifiers: ["Shift"] });
  await button.click({ modifiers: ["Shift"] });
  await expect(picks).toHaveCount(3);
  await bar.getByRole("button", { name: "지우기" }).click();
  await expect(page.getByText("페이지에는 내용이 하나 이상 있어야 해요.")).toBeVisible();
  await expect(title).toBeVisible();
  const hero = frame.getByRole("heading", { name: "소셜 공방" });
  await hero.click();
  await frame.getByText("수업 보기").click({ modifiers: ["Shift"] });
  await bar.getByRole("button", { name: "지우기" }).click();
  await expect(page.getByText("메뉴와 첫 화면, 맨 아래에는 내용이 하나 이상 있어야 해요.")).toBeVisible();
  await expect(hero).toBeVisible();

  // 고른 부분만 AI 수정 요청에 담는다.
  await title.click();
  await frame.getByText("주말에 만나요").click({ modifiers: ["Shift"] });
  await expect(picks).toHaveCount(2);
  // 글자를 칠 때마다 미리보기의 편집 표시를 다시 만들지 않는다.
  const body = frame.locator("body");
  await body.evaluate((at) => {
    (window as any).redraws = 0;
    new MutationObserver(() => (window as any).redraws++).observe(at, { childList: true, subtree: true, attributes: true });
  });
  await page.getByLabel("바꾸고 싶은 점").pressSequentially("더 짧게");
  expect(await body.evaluate(() => (window as any).redraws)).toBe(0);
  await page.getByLabel("바꾸고 싶은 점").press("Enter");
  await expect.poll(() => sent?.parts).toEqual(["courses/@h2.0", "courses/@p.0"]);
  // 고치지 못하면 고른 부분도 돌려놓아, 다시 보낼 때 범위가 넓어지지 않는다.
  failed = true;
  await expect(page.getByLabel("바꾸고 싶은 점")).toHaveValue("더 짧게");
  await expect(picks).toHaveText(["수업 목록", "주말에 만나요"]);

  // 좁은 화면에서 AI에게 요청을 눌러도 고른 채로 채팅이 열린다.
  await page.setViewportSize({ width: 800, height: 900 });
  await page.getByRole("button", { name: "화면 보기", exact: true }).click();
  await bar.getByRole("button", { name: "AI에게 요청" }).click();
  await expect(picks).toHaveText(["수업 목록", "주말에 만나요"]);
});

test("섹션 페이지 · 겹쳐 고른 것을 하나 풀어도 섹션이 비는지 다시 센다", async ({ page }) => {
  await fakeSections(page);
  await page.route("**/sections/lengths.js", (route) =>
    route.fulfill({ contentType: "text/javascript", body: 'export default { Cards: { "cards.title": 20, "cards.note": 20 }, HeroSplit: { "cards.title": 20, "cards.note": 20 } };' }));
  const block = (id: string, type: string, title: string, note: string) => ({
    id, type, variant: "basic",
    props: {
      cards: [{ title, note }],
      html: `<section id="${id}" style="padding:60px"><div><article style="padding:40px"><h2>${title}</h2><p>${note}</p></article></div></section>`,
    },
  });
  const spec = { ...socialSpec, blocks: [
    block("hero", "HeroSplit", "첫 제목", "첫 설명"),
    block("one", "Cards", "카드 제목", "카드 설명"),
    block("two", "Cards", "다른 제목", "다른 설명"),
  ] };
  let saved: any;
  await page.route(DRAFT, (route) => {
    if (route.request().method() === "GET") return route.fulfill(answer({ spec, jobId: "nested", revision: 1, version: 1 }));
    saved = route.request().postDataJSON();
    return route.fulfill(answer({ ...saved, version: saved.version + 1 }));
  });
  await page.route(POLL, (route) => route.fulfill(answer({ jobId: "nested", status: "succeeded", revision: 1, spec })));
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  const frame = page.frameLocator("iframe.section-page");
  const remove = page.getByRole("toolbar", { name: "편집 도구" }).getByRole("button", { name: "지우기" });
  const undo = page.getByRole("button", { name: "되돌리기", exact: true });
  const picks = page.getByRole("list", { name: "요청할 부분" }).getByRole("listitem");
  const card = (id: string) => frame.locator(`[data-block="${id}"] article`);
  const more = { modifiers: ["Shift" as const] };
  const drop = (name: string) => page.getByRole("button", { name: name + " 선택 해제" }).click();
  await expect(frame.locator("body")).toHaveClass(/edit/);

  // 카드가 남았으면 안의 제목을 풀어도 첫 화면은 빈다.
  await frame.getByText("첫 제목").click();
  await card("hero").click({ ...more, position: { x: 8, y: 8 } });
  await expect(picks).toHaveCount(2);
  await drop("첫 제목");
  await expect(picks).toHaveCount(1);
  await remove.click();
  await expect(page.getByText("메뉴와 첫 화면, 맨 아래에는 내용이 하나 이상 있어야 해요.")).toBeVisible();
  await expect(card("hero")).toBeVisible();

  // 카드를 풀어도 안의 것을 모두 골랐으면 섹션째 지운다.
  await frame.getByText("카드 제목").click();
  await frame.getByText("카드 설명").click(more);
  await card("one").click({ ...more, position: { x: 8, y: 8 } });
  await expect(picks).toHaveCount(3);
  await picks.filter({ hasText: "카드 ·" }).getByRole("button").click();
  await expect(picks).toHaveText(["카드 제목", "카드 설명"]);
  await remove.click();
  await expect.poll(() => saved?.spec.blocks.map((b: any) => b.id)).toEqual(["hero", "two"]);
  await undo.click();

  // 실제로 남는 것이 있으면 섹션은 그대로 둔다.
  await frame.getByText("카드 제목").click();
  await frame.getByText("카드 설명").click(more);
  await drop("카드 설명");
  await remove.click();
  await expect.poll(() => saved?.spec.blocks.find((b: any) => b.id === "one")?.hidden).toEqual(["cards.0.title"]);
});

test("섹션 페이지 · 아이콘을 골라서 뺀다", async ({ page }) => {
  await fakeSections(page);
  const html =
    '<section id="courses" style="padding:80px"><svg class="site-icon" width="48" height="48" viewBox="0 0 48 48"><circle cx="24" cy="24" r="24"/></svg><h2>수업 목록</h2></section>';
  const spec = { ...socialSpec, blocks: socialSpec.blocks.map((b) => (b.id === "courses" ? { ...b, props: { html } } : b)) };
  let saved: any;
  await page.route(DRAFT, (route) => {
    if (route.request().method() === "GET") return route.fulfill(answer({ spec, jobId: "icon", revision: 1, version: 1 }));
    saved = route.request().postDataJSON();
    return route.fulfill(answer({ ...saved, version: saved.version + 1 }));
  });
  await page.route(POLL, (route) => route.fulfill(answer({ jobId: "icon", status: "succeeded", revision: 1, spec })));
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  const frame = page.frameLocator("iframe.section-page");
  const icon = frame.locator("svg.site-icon");
  const picks = page.getByRole("list", { name: "요청할 부분" }).getByRole("listitem");
  const bar = page.getByRole("toolbar", { name: "편집 도구" });
  await expect(frame.locator("body")).toHaveClass(/edit/);

  await icon.click();
  await expect(picks).toHaveText(["아이콘"]);
  await bar.getByRole("button", { name: "지우기" }).click();
  await expect(icon).toHaveCount(0);
  await expect(frame.getByRole("heading", { name: "수업 목록" })).toBeVisible();
  await expect.poll(() => saved?.spec.blocks[1].hidden).toEqual(["@site-icon.0"]);
  await bar.getByRole("button", { name: "되돌리기" }).click();
  await expect(icon).toBeVisible();
});

test("섹션 페이지 · 올린 사진이 든 섹션에서 사진만 골라서 뺀다", async ({ page }) => {
  await fakeSections(page);
  const image = "asset_upload_" + "a".repeat(32);
  const html = `<section id="courses" style="padding:80px"><img src="assets/${image.slice(6)}.svg" width="120" height="80" alt=""><h2>수업 목록</h2></section>`;
  const spec = { ...socialSpec, blocks: socialSpec.blocks.map((b) => (b.id === "courses" ? { ...b, background: "tint", props: { html, image } } : b)) };
  let saved: any;
  await page.route(DRAFT, (route) => {
    if (route.request().method() === "GET") return route.fulfill(answer({ spec, jobId: "upload", revision: 1, version: 1 }));
    saved = route.request().postDataJSON();
    return route.fulfill(answer({ ...saved, version: saved.version + 1 }));
  });
  await page.route(POLL, (route) => route.fulfill(answer({ jobId: "upload", status: "succeeded", revision: 1, spec })));
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  const frame = page.frameLocator("iframe.section-page");
  const photo = frame.locator("img[data-upload]");
  await expect(frame.locator("body")).toHaveClass(/edit/);
  await photo.click();
  await page.getByRole("toolbar", { name: "편집 도구" }).getByRole("button", { name: "지우기" }).click();
  await expect(photo).toHaveCount(0);
  await expect(frame.getByRole("heading", { name: "수업 목록" })).toBeVisible();
  await expect.poll(() => saved?.spec.blocks[1]).toMatchObject({ hidden: ["image"], background: "tint" });
});

test("섹션 페이지 · 넘기는 카드를 모두 빼면 빈 섹션을 남기지 않고, 첫 화면은 비우지 못한다", async ({ page }) => {
  await fakeSections(page);
  // 넘김 단추의 그림은 카드를 모두 빼면 함께 없어지므로 남은 내용으로 세지 않는다.
  const slides = (...names: string[]) =>
    `<div data-carousel>${names.map((n) => `<p>${n}</p>`).join("")}<button type="button" aria-label="다음"><svg width="16" height="16"><path d="M0 0h9v9z"/></svg></button></div>`;
  const spec = {
    ...socialSpec,
    blocks: [
      { id: "menu", type: "SiteHeader", variant: "basic", props: { html: "" } },
      // 상단바는 첫 화면 안에 그려진다.
      { id: "hero", type: "SlideHero", variant: "slides", props: { html: `<section style="padding:40px"><header>메뉴 이름</header>${slides("첫 화면 글")}</section>` } },
      { id: "cards", type: "Cards", variant: "basic", props: { html: `<section style="padding:40px">${slides("카드 하나", "카드 둘")}</section>` } },
      { id: "about", type: "About", variant: "basic", props: { html: '<section style="padding:40px"><h2>공방 소개</h2></section>' } },
    ],
  };
  let saved: any;
  await page.route(DRAFT, (route) => {
    if (route.request().method() === "GET") return route.fulfill(answer({ spec, jobId: "slides", revision: 1, version: 1 }));
    saved = route.request().postDataJSON();
    return route.fulfill(answer({ ...saved, version: saved.version + 1 }));
  });
  await page.route(POLL, (route) => route.fulfill(answer({ jobId: "slides", status: "succeeded", revision: 1, spec })));
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  const frame = page.frameLocator("iframe.section-page");
  const bar = page.getByRole("toolbar", { name: "편집 도구" });
  const ids = () => frame.locator("[data-block]").evaluateAll((all) => all.map((e) => (e as HTMLElement).dataset.block).sort());
  await expect(frame.locator("body")).toHaveClass(/edit/);
  await expect.poll(ids).toEqual(["about", "cards", "hero", "menu"]);

  const hero = frame.getByText("첫 화면 글");
  await hero.click();
  await bar.getByRole("button", { name: "지우기" }).click();
  await expect(page.getByText("메뉴와 첫 화면, 맨 아래에는 내용이 하나 이상 있어야 해요.")).toBeVisible();
  await expect(hero).toBeVisible();

  // 카드가 하나라도 남으면 섹션과 넘김 단추를 그대로 둔다.
  await frame.getByText("카드 하나").click();
  await bar.getByRole("button", { name: "지우기" }).click();
  await expect.poll(() => saved?.spec.blocks.find((b: any) => b.id === "cards")?.hidden).toEqual(["@p.0"]);
  await expect(frame.locator('[data-block="cards"] button')).toBeVisible();
  await bar.getByRole("button", { name: "되돌리기" }).click();

  await frame.getByText("카드 하나").click();
  await frame.getByText("카드 둘").click({ modifiers: ["Shift"] });
  await bar.getByRole("button", { name: "지우기" }).click();
  await expect.poll(() => saved?.spec.blocks.map((b: any) => b.id)).toEqual(["menu", "hero", "about"]);
  await expect.poll(ids).toEqual(["about", "hero", "menu"]);
  await bar.getByRole("button", { name: "되돌리기" }).click();
  await expect(frame.getByText("카드 둘")).toBeVisible();
});

test("섹션 페이지 · 손가락으로 누를 때마다 부분을 더하고 뺀다", async ({ browser }) => {
  const context = await browser.newContext({ hasTouch: true });
  const page = await context.newPage();
  // Safari의 click에는 pointerType이 없다.
  await page.addInitScript(() => {
    const kind = Object.getOwnPropertyDescriptor(PointerEvent.prototype, "pointerType")!.get!;
    Object.defineProperty(PointerEvent.prototype, "pointerType", {
      get() {
        return this.type === "click" ? undefined : kind.call(this);
      },
    });
  });
  await fakeSections(page);
  const html = '<section id="courses" style="padding:80px"><h2>수업 목록</h2><p>주말에 만나요</p></section>';
  const spec = { ...socialSpec, blocks: socialSpec.blocks.map((b) => (b.id === "courses" ? { ...b, props: { html } } : b)) };
  await page.route(DRAFT, (route) =>
    route.request().method() === "GET"
      ? route.fulfill(answer({ spec, jobId: "touch", revision: 1, version: 1 }))
      : route.fulfill(answer({ ...route.request().postDataJSON(), version: 2 })),
  );
  await page.route(POLL, (route) => route.fulfill(answer({ jobId: "touch", status: "succeeded", revision: 1, spec })));
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  const frame = page.frameLocator("iframe.section-page");
  const title = frame.getByRole("heading", { name: "수업 목록" });
  const text = frame.getByText("주말에 만나요");
  const picks = page.getByRole("list", { name: "요청할 부분" }).getByRole("listitem");
  await expect(frame.locator("body")).toHaveClass(/edit/);

  await title.tap();
  await text.tap();
  await expect(picks).toHaveText(["수업 목록", "주말에 만나요"]);
  await title.tap();
  await expect(picks).toHaveText(["주말에 만나요"]);
  // 마우스로 누르면 그것만 고른다.
  await title.click();
  await expect(picks).toHaveText(["수업 목록"]);
  await context.close();
});

test("섹션 페이지 · 편집 화면과 미리보기에서는 외부 링크로 이동하지 않는다", async ({ page, context }) => {
  await fakeSections(page);
  const saved = { spec: socialSpec, jobId: "social", revision: 1, version: 1 };
  await page.route(DRAFT, (route) =>
    route.request().method() === "GET" ? route.fulfill(answer(saved)) : route.fallback(),
  );
  await page.route(POLL, (route) =>
    route.fulfill(
      answer(
        route.request().url().endsWith("/social")
          ? { jobId: "social", status: "succeeded", revision: 1, spec: socialSpec }
          : { jobId: "held", status: "running", revision: 1 },
      ),
    ),
  );
  await page.route(EDITS, (route) => route.fulfill(answer({ jobId: "held", status: "running", revision: 1 }, 202)));
  await page.route(CANCEL, (route) => route.fulfill(answer({})));
  let visits = 0;
  context.on("request", (r) => r.url().startsWith(SOCIAL) && visits++);
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  const frame = page.frameLocator("iframe.section-page");
  const social = frame.getByRole("link", { name: "인스타그램" });
  await expect(frame.locator("body")).toHaveClass(/edit/);
  // 링크를 누른 뒤 iframe이 이동해도 남도록 바깥 창에 기록한다.
  await frame.locator("body").evaluate(() => {
    const out = window.parent as any;
    out.clicks = [];
    for (const type of ["click", "auxclick"])
      addEventListener(type, (e) => out.clicks.push(`${type} ${e.defaultPrevented}`));
  });
  await social.click();
  await social.click({ button: "middle" });
  await social.press("Enter");
  await social.click({ modifiers: ["ControlOrMeta"] });

  // 고치는 동안에는 미리보기 상태다.
  await page.getByLabel("바꾸고 싶은 점").fill("소개를 짧게");
  await page.getByLabel("바꾸고 싶은 점").press("Enter");
  await expect(frame.locator(".fixing").first()).toBeAttached();
  await expect(frame.locator("body")).not.toHaveClass(/edit/);
  await social.click({ button: "middle" });
  await social.click();
  await social.press("Enter");
  await social.click({ modifiers: ["ControlOrMeta"] });
  await frame.getByRole("link", { name: "02-1234-5678" }).click();
  expect(await page.evaluate(() => (window as any).clicks)).toEqual([
    // 편집 화면
    "click true",
    "auxclick true",
    "click true",
    "click true",
    // 미리보기
    "auxclick true",
    "click true",
    "click true",
    "click true",
    "click true",
  ]);
  expect(context.pages()).toHaveLength(1);
  expect(visits).toBe(0);
});

test("없는 주소 · 두 앱 모두 한국어 404 화면을 보여준다", async ({ page }) => {
  // 배포 서버처럼 없는 주소에 빌드한 404.html을 404로 돌려준다.
  for (const [port, app] of [
    [3000, "studio"],
    [3001, "runtime-web"],
  ] as const)
    await page.route(`http://127.0.0.1:${port}/no/such/page`, (route) =>
      route.fulfill({ status: 404, path: `apps/${app}/out/404.html` }),
    );
  await page.setViewportSize({ width: 375, height: 740 });
  await page.goto("http://127.0.0.1:3001/no/such/page");
  await expect(page.getByRole("heading", { name: "사이트를 찾을 수 없어요" })).toBeInViewport({ ratio: 1 });
  await page.goto("http://127.0.0.1:3000/no/such/page");
  await expect(page.getByRole("heading", { name: "찾는 페이지가 없어요" })).toBeInViewport({ ratio: 1 });
  await expect(page.locator("body")).not.toContainText("This page could not be found");
  const home = page.getByRole("link", { name: "첫 화면으로 가기" });
  await expect(home).toBeInViewport({ ratio: 1 });
  await home.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL("http://127.0.0.1:3000/");
  await expect(page.getByLabel("어떤 홈페이지를 만들고 싶으세요?")).toBeVisible();
});

test("앱 서버 멈춤 · 두 앱 모두 정적 502·503·504 화면만으로 안내하고 다시 시도한다", async ({ page }) => {
  // 앱 서버가 멈춘 배포 서버처럼 nginx가 정적 파일을 503으로 돌려준다. 다른 요청은 모두 끊는다.
  const extra: string[] = [];
  let opened = 0;
  await page.route("**/*", (route) => {
    const url = route.request().url();
    if (!url.endsWith("/down/page")) {
      extra.push(url);
      return route.abort();
    }
    opened++;
    const app = url.includes(":3000/") ? "studio" : "runtime-web";
    return route.fulfill({ status: 503, path: `apps/${app}/offline/unavailable.html` });
  });
  await page.setViewportSize({ width: 375, height: 740 });
  for (const [port, heading] of [
    [3000, "잠시 이용할 수 없어요"],
    [3001, "사이트를 잠시 열 수 없어요"],
  ] as const) {
    const res = await page.goto(`http://127.0.0.1:${port}/down/page`);
    expect(res?.status()).toBe(503);
    await expect(page.getByRole("heading", { name: heading })).toBeInViewport({ ratio: 1 });
    const retry = page.getByRole("link", { name: "다시 시도" });
    await expect(retry).toBeInViewport({ ratio: 1 });
    const before = opened;
    await retry.focus();
    await page.keyboard.press("Enter");
    await expect.poll(() => opened).toBe(before + 1);
    await expect(page).toHaveURL(`http://127.0.0.1:${port}/down/page`);
  }
  // 제작 화면에서 멈췄으면 다시 시도해도 제작 화면 주소로 연다.
  await page.goto("http://127.0.0.1:3000/down/page#make");
  const before = opened;
  await page.getByRole("link", { name: "다시 시도" }).click();
  await expect.poll(() => opened).toBe(before + 1);
  await expect(page).toHaveURL("http://127.0.0.1:3000/down/page#make");
  expect(extra).toEqual([]);
});

test("화면 오류 · 오류 내용 없이 안내하고 다시 시도하면 이어서 고친다", async ({ page }) => {
  const { held, title, retitle } = await drafted(page);
  await retitle("오류 나기 전 제목");
  held.on = false;
  // 그릴 수 없는 초안이 남은 것처럼 만든다.
  const good = await page.evaluate(() => {
    const draft = sessionStorage.getItem("grigo-draft")!;
    sessionStorage.setItem("grigo-draft", JSON.stringify({ ...JSON.parse(draft), spec: {} }));
    return draft;
  });
  await page.reload();
  const broken = page.getByRole("heading", { name: "화면을 열지 못했어요" });
  await expect(broken).toBeVisible();
  await expect(page.locator("body")).not.toContainText(/TypeError|undefined|error/i);
  await page.evaluate((draft) => sessionStorage.setItem("grigo-draft", draft), good);
  await page.getByRole("button", { name: "다시 시도" }).click();
  await expect(title).toContainText("오류 나기 전 제목");
  await expect(broken).toHaveCount(0);
});

test("첫 화면 · 파일 첨부", async ({ page }) => {
  await page.goto("http://127.0.0.1:3000");
  const box = page.locator(".g-prompt");
  const drop = page.getByText("파일을 여기에 올려주세요");
  const plus = page.getByRole("button", { name: "파일 첨부" });
  const list = page.getByRole("list", { name: "첨부한 파일" });
  const dragged = (name: string) =>
    page.evaluateHandle((name) => {
      const data = new DataTransfer();
      data.items.add(new File(["x"], name, { lastModified: 1 }));
      return data;
    }, name);
  const login = async () => {
    await page.getByRole("button", { name: "카카오 로그인" }).click();
    await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  };

  // 로그인 전에는 +와 끌어다 놓기 모두 로그인으로 보낸다.
  await plus.click();
  await expect(page).toHaveURL(/#login$/);
  await page.goBack();
  const early = await dragged("early.txt");
  await box.dispatchEvent("dragenter", { dataTransfer: early });
  await expect(drop).toBeHidden();
  await box.dispatchEvent("drop", { dataTransfer: early });
  await expect(page).toHaveURL(/#login$/);
  await login();
  await expect(list).toBeHidden();

  // 삭제한 파일을 다시 고를 수 있다.
  const file = {
    name: "menu.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("x"),
  };
  for (let i = 0; i < 2; i++) {
    const chooser = page.waitForEvent("filechooser");
    await plus.click();
    await (await chooser).setFiles(file);
    await expect(list.getByText("menu.pdf")).toBeVisible();
    if (!i) await page.getByRole("button", { name: "menu.pdf 삭제" }).click();
    if (!i) await expect(list).toBeHidden();
  }

  const data = await dragged("logo.png");
  await box.dispatchEvent("dragenter", { dataTransfer: data });
  await expect(drop).toBeVisible();
  await page.locator(".g-drop").dispatchEvent("dragleave");
  await expect(drop).toBeHidden();
  await box.dispatchEvent("dragenter", { dataTransfer: data });
  await page.locator(".g-drop").dispatchEvent("drop", { dataTransfer: data });
  await expect(drop).toBeHidden();
  await expect(list.getByRole("listitem")).toHaveCount(2);
});

test("첫 화면 · 로그인 상태를 확인하는 동안에는 파일을 받지 않는다", async ({ page }) => {
  let answered = () => {};
  const known = new Promise<void>((done) => (answered = done));
  await page.route("**/v1/auth/me", async (route) => {
    await known;
    await route.continue();
  });
  await page.goto("http://127.0.0.1:3000");
  const box = page.locator(".g-prompt");
  const plus = page.getByRole("button", { name: "파일 첨부" });
  const data = await page.evaluateHandle(() => {
    const data = new DataTransfer();
    data.items.add(new File(["x"], "early.txt"));
    return data;
  });
  await page.getByLabel("어떤 홈페이지를 만들고 싶으세요?").fill("먼저 쓴 글");
  await expect(plus).toBeDisabled();
  await box.dispatchEvent("dragenter", { dataTransfer: data });
  await expect(page.getByText("파일을 여기에 올려주세요")).toBeHidden();
  await box.dispatchEvent("drop", { dataTransfer: data });
  await expect(page.getByRole("list", { name: "첨부한 파일" })).toBeHidden();
  // 비로그인으로 확인되면 원래대로 로그인 화면으로 보낸다.
  answered();
  await plus.click();
  await expect(page).toHaveURL(/#login$/);
});

test("모바일 · 채팅과 화면 따로 보기", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signIn(page);
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  const chat = page.getByRole("region", { name: "채팅" });
  const view = page.getByRole("region", { name: "미리보기" });
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  const title = view.locator('[data-block="title"]');
  // 완성돼도 채팅에 머물고, 카드로 화면을 연다.
  await expect(button("완성된 화면 보기")).toBeVisible();
  await expect(chat).toBeVisible();
  await expect(view).toBeHidden();
  await expect(button("공개하기")).toBeHidden();
  await button("완성된 화면 보기").click();
  await expect(title).toBeVisible();
  await expect(chat).toBeHidden();
  await expect(button("공개하기")).toBeEnabled();
  // 뒤로 가기와 < 채팅 모두 채팅으로 돌아온다.
  await page.goBack();
  await expect(chat).toBeVisible();
  await button("화면 보기").click();
  await expect(title).toBeVisible();
  await button("채팅").click();
  await expect(chat).toBeVisible();
  await expect(page).toHaveURL(/#make$/);
  // 고른 부분을 담아 채팅으로 돌아온다.
  await button("화면 보기").click();
  await button("AI에게 요청").click();
  await title.click();
  await expect(chat).toBeVisible();
  await expect(page.getByLabel("바꾸고 싶은 점")).toBeFocused();
  await expect(page.getByRole("list", { name: "요청할 부분" })).toBeVisible();
  // 프로필은 화면 쪽에 열리고 새로고침해도 화면에 머문다.
  await page.getByRole("button", { name: "Demo Founder" }).click();
  await expect(page.getByRole("heading", { name: "계정" })).toBeVisible();
  await button("분석").click();
  await expect(title).toBeHidden();
  await page.reload();
  await expect(title).toBeVisible();
  await button("채팅").click();
  await expect(chat).toBeVisible();
});

test("마이페이지 · 응답 유실 후 같은 게시 요청만 조회하고 이전 주소를 유지한다", async ({ page }) => {
  await signIn(page);
  let reads = 0;
  const writes: string[] = [];
  page.on("request", request => {
    if (request.method() === "POST" && request.url().endsWith("/releases")) writes.push(request.url());
  });
  await page.route("**/sites/founder-a/domains", route => route.fulfill(answer({
    primary: "shop", primaryUrl: "https://shop.example.org/", slugs: ["shop"],
  })));
  await page.route("**/sites/founder-a/publication?includeRequest=true", route =>
    route.fulfill(answer({ status: "live", latestRequestId: "lost", reopenUntil: null })));
  await page.route("**/sites/founder-a/releases/lost", route =>
    ++reads === 1 ? route.abort() : reads === 2
      ? route.fulfill(answer({ requestId: "lost", status: "pending" }))
      : route.fulfill(answer({
      requestId: "lost", status: "failed", errorCode: "PUBLISH_TIMEOUT",
    })));
  await page.getByRole("button", { name: /계정 메뉴$/ }).click();
  await page.getByRole("button", { name: "계정", exact: true }).click();
  const card = page.getByRole("region", { name: "사이트 관리" });
  await expect(card.getByRole("alert")).toBeVisible();
  await expect(card.getByRole("link")).toHaveAttribute("href", "https://shop.example.org/?owner=1");
  await card.getByRole("button", { name: "다시 확인" }).click();
  await expect(card).toContainText("새 공개 요청을 처리하고 있어요");
  await expect(card).toContainText("기존 공개본은 계속 볼 수 있어요", { timeout: 12000 });
  await expect(card.getByRole("link")).toHaveText("https://shop.example.org/");
  await expect(card.getByRole("link")).toHaveAttribute("href", "https://shop.example.org/?owner=1");
  expect(reads).toBe(3);
  expect(writes).toEqual([]);
});

test("마이페이지 · 소유 사이트별 공개 상태를 각각 표시한다", async ({ page }) => {
  await signIn(page);
  await page.route("**/v1/sites", route => route.fulfill(answer([
    { siteId: "founder-a", name: "꽃집" },
    { siteId: "founder-two", name: "사진관" },
    { siteId: "founder-three", name: "공방" },
  ])));
  await page.route("**/sites/founder-two/publication", route =>
    route.fulfill(answer({ status: "unpublished", reopenUntil: null })));
  await page.route("**/sites/founder-three/publication", route =>
    route.fulfill(answer({ status: "live", reopenUntil: null })));
  await page.getByRole("button", { name: /계정 메뉴$/ }).click();
  await page.getByRole("button", { name: "계정", exact: true }).click();
  if (process.env.NEXT_PUBLIC_DOMAIN_PUBLISH !== "1") {
    const card = page.getByRole("region", { name: "사이트 관리" });
    await expect(card.getByRole("button", { name: "사이트 편집" })).toBeVisible();
    await expect(page.getByRole("button", { name: /사진관|공방/ })).toHaveCount(0);
    return;
  }
  await expect(page.getByRole("button", { name: /꽃집.*편집 중/ })).toBeDisabled();
  await expect(page.getByRole("button", { name: /사진관.*공개 중지/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /공방.*공개 중/ })).toBeVisible();
  await page.route("**/sites/founder-two/domains", route =>
    route.fulfill(answer({ primary: "photo", primaryUrl: "https://photo.example.org/", slugs: ["photo"] })));
  await page.route("**/sites/founder-two/publication?includeRequest=true", route =>
    route.fulfill(answer({ status: "unpublished", reopenUntil: null })));
  await page.getByRole("button", { name: /사진관.*공개 중지/ }).click();
  await expect(page.getByRole("button", { name: "Demo Founder" })).toBeVisible();
  await page.getByRole("button", { name: "Demo Founder" }).click();
  const selected = page.getByRole("region", { name: "사이트 관리" });
  await expect(selected).toContainText("공개 내림");
  await expect(selected).toContainText("photo.example.org");
  await expect(selected.getByRole("link")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /사진관.*편집 중/ })).toBeDisabled();
});

test("마이페이지 · 공개 상태 조회를 재시도하고 방문 분석으로 들어간다", async ({ page }) => {
  await signIn(page);
  let failed = true;
  await page.route("**/sites/founder-a/domains", route =>
    route.fulfill(answer({ primary: null, slugs: [] })),
  );
  await page.route("**/sites/founder-a/publication?includeRequest=true", route =>
    failed ? route.abort() : route.fulfill(answer({ status: "live", reopenUntil: null })),
  );
  await page.getByRole("button", { name: /계정 메뉴$/ }).click();
  await page.getByRole("button", { name: "계정", exact: true }).click();
  const card = page.getByRole("region", { name: "사이트 관리" });
  await expect(card.getByRole("alert")).toBeVisible();
  failed = false;
  await card.getByRole("button", { name: "다시 확인" }).click();
  await expect(card.getByText("공개 중", { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 375, height: 800 });
  await expect(card.getByRole("link")).toHaveAttribute("href", /\?site=founder-a&owner=1$/);
  const pending = page.waitForRequest(req => req.url().endsWith("/publication?includeRequest=true"));
  let resume!: () => void;
  const delay = new Promise<void>(resolve => { resume = resolve; });
  await page.route("**/sites/founder-a/publication?includeRequest=true", async route => {
    await delay;
    await route.fulfill(answer({ status: "live", reopenUntil: null }));
  }, { times: 1 });
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await pending;
  try {
    await expect(card).toHaveAttribute("aria-busy", "true");
    await expect(card.getByRole("button", { name: "사이트 편집" })).toBeVisible();
    await expect(card.getByRole("link")).toBeVisible();
  } finally {
    resume();
  }
  await card.getByRole("button", { name: "방문 분석" }).click();
  await expect(card.getByRole("button", { name: "사이트 편집" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^(분석|대시보드)$/ })).toHaveAttribute("aria-current", "page");
});

test("로그인 · 새로고침 유지와 동의 취소", async ({ page }) => {
  const avatar = page.getByAltText("내 프로필");
  // 동의를 취소하고 돌아오면 로그인 전 상태이고 주소의 ?denied=1은 지운다.
  await page.goto("http://127.0.0.1:8000/v1/auth/kakao/start?deny=true");
  await expect(page).toHaveURL("http://127.0.0.1:3000/");
  await expect(page.getByRole("button", { name: "로그인", exact: true })).toBeVisible();
  await expect(avatar).toBeHidden();
  // 로그인은 새로고침해도 유지되고, 다른 계정으로 바꾸면 이전 계정의 생성 작업을 이어 받지 않는다.
  await signIn(page);
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  await expect(page).toHaveURL(/#make$/);
  const job = () => page.evaluate(() => sessionStorage.getItem("grigo-job"));
  await expect.poll(job).not.toBeNull();
  const started = await job();
  await page.reload();
  await expect(avatar).toBeVisible();
  expect(await job()).toBe(started);
  await page.goto("http://127.0.0.1:8000/v1/auth/kakao/start");
  await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  expect(await job()).toBeNull();
});

test("로그아웃 · 뒤로 가도 이전 계정의 내용이 보이지 않는다", async ({ page }) => {
  await signIn(page);
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  await expect(page).toHaveURL(/#make$/);
  const chat = page.getByRole("region", { name: "채팅" });
  const view = page.getByRole("region", { name: "미리보기" });
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  await expect(view.getByRole("heading", { name: demo.a.spec.blocks[0].text })).toBeVisible();
  // 제작 화면의 계정 페이지에서 로그아웃한다.
  await page.getByRole("button", { name: "Demo Founder" }).click();
  await page.getByRole("button", { name: "로그아웃" }).click();
  await expect(page.getByRole("button", { name: "로그인", exact: true })).toBeVisible();
  await expect(prompt).toHaveValue("");
  // 제작 화면 대신 로그인 화면이 나오고, 다시 뒤로 가면 첫 화면이다.
  await page.goBack();
  await expect(page).toHaveURL(/#login$/);
  await expect(page.getByRole("button", { name: "Google로 로그인" })).toBeVisible();
  await expect(chat).toHaveCount(0);
  await expect(page.getByText(demo.a.prompt)).toHaveCount(0);
  await expect(page.getByText(demo.a.spec.blocks[0].text)).toHaveCount(0);
  await page.goBack();
  await expect(prompt).toBeVisible();
});

test("로그인 확인 · 확인하기 전과 비로그인에는 제작 화면을 보여주지 않는다", async ({ page }) => {
  let answer = () => {};
  const held = new Promise<void>((done) => (answer = done));
  await page.route("**/v1/auth/me", async (route) => {
    await held;
    await route.continue();
  });
  const chat = page.getByRole("region", { name: "채팅" });
  await page.goto("http://127.0.0.1:3000/#make");
  await expect(page.getByText("로그인 상태를 확인하고 있어요")).toBeVisible();
  await expect(chat).toHaveCount(0);
  answer();
  await expect(page).toHaveURL(/#login$/);
  await expect(page.getByRole("button", { name: "Google로 로그인" })).toBeVisible();
  await expect(chat).toHaveCount(0);
});

test("로그인 확인 · 잠깐 실패해도 만들던 작업을 이어 간다", async ({ page }) => {
  await signIn(page);
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  const saved = () =>
    page.evaluate(() => ["grigo-user", "grigo-job", "grigo-prompt"].map((k) => sessionStorage.getItem(k)));
  await expect.poll(async () => (await saved())[1]).not.toBeNull();
  const before = await saved();
  const chat = page.getByRole("region", { name: "채팅" });
  const failed = page.getByRole("heading", { name: "로그인 상태를 확인하지 못했어요" });
  const retry = page.getByRole("button", { name: "다시 시도" });
  // 서버 오류와 연결 끊김 모두 비로그인으로 보지 않는다.
  let down: "error" | "offline" = "error";
  await page.route("**/v1/auth/me", (route) =>
    down === "error" ? route.fulfill({ status: 500 }) : route.abort(),
  );
  await page.reload();
  await expect(failed).toBeVisible();
  await expect(chat).toHaveCount(0);
  expect(await saved()).toEqual(before);
  // 배경 없는 버튼은 초안 확인에 실패한 곳에서만 쓴다.
  await expect(retry).not.toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  down = "offline";
  const asked = page.waitForEvent("requestfailed");
  await retry.click();
  await asked;
  await expect(retry).toBeEnabled();
  expect(await saved()).toEqual(before);
  await page.unroute("**/v1/auth/me");
  await retry.click();
  await expect(page).toHaveURL(/#make$/);
  await expect(chat.getByText(demo.a.prompt)).toBeVisible();
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  expect(await saved()).toEqual(before);
});

// 첫 화면에서 요청을 보내 제작 화면을 연다.
async function make(page: Page) {
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  // 서버에 저장한 초안이 열려 있으면 새로 만들기 전에 묻는다.
  await page.waitForFunction(() => location.hash === "#make" || !!document.querySelector("dialog[open]"));
  const renew = page.getByRole("alertdialog", { name: "새로 만들까요?" });
  if (await renew.isVisible()) await renew.getByRole("button", { name: "새로 만들기" }).click();
  await expect(page).toHaveURL(/#make$/);
  return page.getByRole("region", { name: "채팅" });
}
const job = (page: Page) => page.evaluate(() => sessionStorage.getItem("grigo-job"));
const POLL = /\/generations\/[^/]+$/;
const CANCEL = /\/generations\/([^/]+)\/cancel$/;
// 서버가 취소한 작업 번호. 끝난 작업이 아니라 실제로 취소된 것만 센다.
function cancels(page: Page) {
  const ids: string[] = [];
  page.on("response", async (r) => {
    const id = r.url().match(CANCEL)?.[1];
    if (id && (await r.json()).errorCode === "CANCELLED") ids.push(id);
  });
  return ids;
}

test("만드는 중 · 잠깐 끊겨도 이어서 확인하고 새로 만들지 않는다", async ({ page }) => {
  await signIn(page);
  let polls = 0,
    starts = 0;
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/generations")) starts++;
  });
  await page.route(POLL, (route) => {
    polls++;
    if (polls === 1) return route.fulfill({ status: 503 });
    if (polls === 2) return route.abort();
    return route.continue();
  });
  const chat = await make(page);
  await expect.poll(() => polls).toBe(2);
  await expect(chat.getByRole("button", { name: "다시 시도" })).toHaveCount(0);
  await expect(chat.getByText(/사이트를 만들지 못했어요/)).toHaveCount(0);
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  expect(starts).toBe(1);
});

test("만드는 중 · 오래 끊기면 다시 시도로 이어 간다", async ({ page }) => {
  await page.clock.install();
  await signIn(page);
  let down = true;
  await page.route(POLL, (route) => (down ? route.abort() : route.continue()));
  const failedOnce = page.waitForEvent("requestfailed");
  const chat = await make(page);
  await failedOnce;
  const notice = chat.getByText(/진행 상황을 확인하지 못했어요/);
  const retry = chat.getByRole("button", { name: "다시 시도" });
  await page.clock.runFor(20_000);
  await expect(notice).toHaveCount(0);
  await expect(async () => {
    await page.clock.runFor(2_000);
    await expect(retry).toBeVisible({ timeout: 200 });
  }).toPass();
  const before = await job(page);
  expect(before).not.toBeNull();
  // 다시 눌러도 끊겨 있으면 같은 안내로 돌아온다.
  await retry.click();
  await expect(chat.getByRole("button", { name: "확인하는 중" })).toBeDisabled();
  await page.clock.runFor(1_000);
  await expect(retry).toBeEnabled();
  expect(await job(page)).toBe(before);
  down = false;
  await retry.click();
  await expect(async () => {
    await page.clock.runFor(1_000);
    await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible({ timeout: 200 });
  }).toPass();
  await expect(notice).toHaveCount(0);
  expect(await job(page)).toBe(before);
});

test("만드는 중 · 서버가 실패라고 하거나 로그인이 풀리면 다시 확인하지 않는다", async ({ page }) => {
  await signIn(page);
  await page.route(POLL, (route) =>
    route.fulfill({
      json: { jobId: "x", status: "failed", errorCode: "GENERATION_FAILED" },
      headers: {
        "access-control-allow-origin": "http://127.0.0.1:3000",
        "access-control-allow-credentials": "true",
      },
    }),
  );
  const chat = await make(page);
  await expect(chat.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
  await expect(chat.getByLabel("바꾸고 싶은 점")).toHaveValue(demo.a.prompt);
  expect(await job(page)).toBeNull();
  // 만드는 중에 세션이 끝나면 로그인 화면으로 보내고 화면에 이전 내용을 남기지 않는다.
  await page.unroute(POLL);
  await page.route(POLL, async (route) => {
    await page.context().clearCookies();
    await route.fulfill({
      status: 401,
      headers: {
        "access-control-allow-origin": "http://127.0.0.1:3000",
        "access-control-allow-credentials": "true",
      },
    });
  });
  await chat.getByRole("button", { name: "보내기" }).click();
  await expect(page).toHaveURL(/#login$/);
  await expect(page.getByText(demo.a.prompt)).toHaveCount(0);
  // 같은 계정으로 다시 로그인하면 만들던 작업을 이어 간다.
  const running = await job(page);
  expect(running).not.toBeNull();
  await page.unroute(POLL);
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  expect(await job(page)).toBe(running);
});

test("만드는 중 · 멈추고 고쳐서 다시 보낸다", async ({ page }) => {
  await signIn(page);
  const cancelled = cancels(page);
  let starts = 0;
  // 접수 응답이 늦을 때 멈춰도 뒤늦게 온 작업을 이어 가지 않는다.
  let accept = () => {};
  const held = new Promise<void>((done) => (accept = done));
  await page.route("**/generations", async (route) => {
    if (route.request().method() === "POST" && ++starts === 1) await held;
    await route.fallback();
  });
  const chat = await make(page);
  const stop = chat.getByRole("button", { name: "만들기 멈추기" });
  const send = chat.getByRole("button", { name: "보내기" });
  const input = chat.getByLabel("바꾸고 싶은 점");
  // 물을 것이 있는지 확인한 뒤에 만들기를 보낸다.
  await expect.poll(() => starts).toBe(1);
  // 두 번 눌러도 멈추기만 하고 다시 보내지 않는다.
  await stop.dblclick();
  await expect(chat.getByText(/만들기를 멈췄어요/)).toBeVisible();
  await expect(input).toHaveValue(demo.a.prompt);
  await expect(send).toBeEnabled();
  const late = page.waitForResponse((r) => r.url().endsWith("/generations") && r.request().method() === "POST");
  accept();
  const { jobId } = await (await late).json();
  // 번호를 늦게 받아도 서버 작업을 취소한다.
  await expect.poll(() => cancelled).toEqual([jobId]);
  await page.waitForTimeout(2500);
  expect(starts).toBe(1);
  expect(await job(page)).toBeNull();
  await expect(chat.getByText("첫 화면이 완성됐어요")).toHaveCount(0);
  // 접수된 뒤에 멈추면 새로고침해도 그 작업을 이어 가지 않는다.
  await input.fill("도자기 공방 사이트를 만들어줘");
  await send.dblclick();
  await expect(stop).toBeVisible();
  await expect.poll(() => job(page)).not.toBeNull();
  const running = await job(page);
  await stop.click();
  expect(await job(page)).toBeNull();
  await expect.poll(() => cancelled).toEqual([jobId, running]);
  await expect(input).toHaveValue("도자기 공방 사이트를 만들어줘");
  // 바로 고쳐 쓸 수 있게 입력창으로 옮긴다.
  await expect(input).toBeFocused();
  await input.press("Enter");
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  await expect(send).toBeVisible();
  expect(starts).toBe(3);
});

test("만드는 중 · 써 둔 글이 있어도 멈추거나 실패하면 원래 요청이 함께 남는다", async ({ page }) => {
  await signIn(page);
  // 쓰는 사이에 완성되지 않도록 접수 응답을 잡아 둔다.
  let fail = () => {};
  await page.route("**/generations", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    await new Promise<void>((done) => (fail = done));
    await route.abort();
  });
  const chat = await make(page);
  const stop = chat.getByRole("button", { name: "만들기 멈추기" });
  const input = chat.getByLabel("바꾸고 싶은 점");
  const more = "제목을 더 친근하게 바꿔줘";
  const both = demo.a.prompt + "\n" + more;
  // 만드는 중에는 Enter를 눌러도 보내지 않고 쓴 글을 남긴다.
  await expect(stop).toBeVisible();
  await input.fill(more);
  await input.press("Enter");
  await expect(input).toHaveValue(more);
  await stop.click();
  await expect(input).toHaveValue(both);
  // 두 요청을 함께 보낸다.
  const sent = page.waitForRequest((r) => r.url().endsWith("/generations") && r.method() === "POST");
  await input.press("Enter");
  expect((await sent).postDataJSON().prompt).toBe(both);
  // 원래 요청이 이미 들어 있으면 또 붙이지 않는다.
  await input.fill(both + " 색도 골라줘");
  await stop.click();
  await expect(input).toHaveValue(both + " 색도 골라줘");
  // 멈추지 않고 실패해도 똑같이 남긴다.
  const again = page.waitForRequest((r) => r.url().endsWith("/generations") && r.method() === "POST");
  await input.fill("꽃집 사이트를 만들어줘");
  await input.press("Enter");
  await again;
  await input.fill(more);
  fail();
  await expect(chat.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
  await expect(input).toHaveValue("꽃집 사이트를 만들어줘\n" + more);
});

// 채팅 수정. 결과가 오는 시점을 시험이 정할 수 있게 조회 응답을 잡아 둔다.
const EDITS = /\/generations\/[^/]+\/edits$/;
const answer = (json: object, status = 200) => ({
  status,
  json,
  headers: {
    "access-control-allow-origin": "http://127.0.0.1:3000",
    "access-control-allow-credentials": "true",
  },
});
async function drafted(page: Page) {
  await signIn(page);
  const chat = await make(page);
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  const held = { on: true };
  await page.route(POLL, (route) =>
    held.on ? route.fulfill(answer({ jobId: "held", status: "running" })) : route.continue(),
  );
  const ask = page.getByLabel("바꾸고 싶은 점");
  return {
    chat,
    held,
    ask,
    title: page.locator('[data-block="title"]'),
    about: page.getByRole("list", { name: "요청할 부분" }),
    button: (name: string) => page.getByRole("button", { name, exact: true }),
    async send(text: string) {
      await ask.fill(text);
      await ask.press("Enter");
    },
    // 공개하지 않은 마우스 편집을 남긴다.
    async retitle(text: string) {
      await page.locator('[data-block="title"]').dblclick();
      await page.getByLabel("제목", { exact: true }).fill(text);
      await page.keyboard.press("Enter");
    },
  };
}

test("채팅 수정 · 고치는 동안 잠그고 되돌리기와 공개까지 이어진다", async ({ page }) => {
  const { chat, held, ask, title, about, button, send, retitle } = await drafted(page);
  await retitle("직접 고친 제목");
  await title.click();
  await expect(about).toHaveText("제목");
  const before = await title.boundingBox();
  const request = page.waitForRequest(EDITS);
  await send("더 짧은 제목");
  const body = (await request).postDataJSON();
  expect(body).toMatchObject({ revision: 1, request: "더 짧은 제목", selected: "title" });
  expect(body.spec.blocks[0].text).toBe("직접 고친 제목");

  // 고치는 동안에는 사이트 이름도 바꿀 수 없다.
  await expect(button("사이트 이름 변경")).toBeDisabled();
  // 고르고 있던 부분에 틀이 보이고 자리는 그대로다. 편집, 공개, 단축키가 모두 막힌다.
  await expect(title.locator(".g-frame")).toHaveText("고치는 중");
  expect(await title.boundingBox()).toEqual(before);
  await expect(button("공개하기")).toBeDisabled();
  await expect(button("되돌리기")).toBeHidden();
  await expect(page.locator(".handle")).toHaveCount(0);
  await title.dblclick();
  await page.keyboard.press("ControlOrMeta+z");
  await expect(title.locator("textarea")).toHaveCount(0);
  await expect(title).toContainText("직접 고친 제목");
  await expect(about).toBeHidden();
  held.on = false;

  await expect(chat.getByText("제목을 바꿨어요.")).toBeVisible();
  await expect(title).toContainText("더 짧은 제목");
  await expect(page.locator(".g-frame")).toHaveCount(0);
  // 처음 만들 때의 네 단계도 완료로 남는다.
  await expect(chat.locator(".g-steps .ok")).toHaveCount(5);
  await expect(ask).toHaveValue("");
  const edited = await job(page);
  await button("되돌리기").click();
  await expect(title).toContainText("직접 고친 제목");
  await expect.poll(() => job(page)).not.toBe(edited);
  await button("다시 하기").click();
  await expect(title).toContainText("더 짧은 제목");
  await expect.poll(() => job(page)).toBe(edited);

  await publish(page);
  // 공개하면 서버가 이전 작업의 초안을 더 받지 않으므로 그 기록은 지운다.
  await expect(button("되돌리기")).toBeDisabled();
  await expect(button("다시 하기")).toBeDisabled();
  // 공개한 작업에서 이어서 직접 고치고, AI로도 고치고, 다시 공개한다.
  await retitle("공개 뒤 제목");
  await button("되돌리기").click();
  await button("다시 하기").click();
  await publish(page, true);
  await send("마지막 제목");
  await expect(chat.getByText("페이지를 바꿨어요.")).toBeVisible();
  await publish(page, true);
  await page.goto("http://127.0.0.1:3001/?site=founder-a");
  await expect(page.getByText("마지막 제목")).toBeVisible();
  await expect(page.locator(".g-frame")).toHaveCount(0);
});

test("채팅 수정 · 실패하면 페이지를 두고 같은 요청을 다시 보낸다", async ({ page }) => {
  const { chat, held, ask, title, about, button, send, retitle } = await drafted(page);
  held.on = false;
  await retitle("직접 고친 제목");
  await title.click();
  const sent: { url: string; key: string }[] = [];
  // 고치기 전에 보내는 초안 저장은 세지 않는다.
  page.on("request", (r) => {
    if (r.method() === "POST" && !DRAFT.test(r.url()))
      sent.push({ url: r.url(), key: r.headers()["idempotency-key"] });
  });
  await send("mock:fail");
  const failed = chat.getByText("잠시 문제가 생겨서 고치지 못했어요. 다시 한번 보내주세요.");
  await expect(failed).toHaveCount(1);
  await expect(title).toContainText("직접 고친 제목");
  await expect(ask).toHaveValue("mock:fail");
  await expect(about).toHaveText("제목");
  await expect(button("되돌리기")).toBeEnabled();
  await expect(button("공개하기")).toBeEnabled();
  // 처음부터 새로 만들지 않고 새 수정으로 보낸다.
  await ask.press("Enter");
  await expect(failed).toHaveCount(2);
  expect(sent.map((r) => EDITS.test(r.url))).toEqual([true, true]);
  expect(sent[0].key).not.toBe(sent[1].key);
  // 접수됐는지 모르고 끊겼으면 같은 키로 다시 보낸다.
  await page.route(EDITS, (route) => route.abort());
  await send("새 제목");
  await expect(failed).toHaveCount(3);
  await page.unroute(EDITS);
  await ask.press("Enter");
  await expect(chat.getByText("제목을 바꿨어요.")).toBeVisible();
  expect(sent[2].key).toBe(sent[3].key);
});

test("채팅 수정 · 거절, 시간 초과, 하지 못한 이유를 알린다", async ({ page }) => {
  const { chat, held, ask, title, button, send } = await drafted(page);
  const shown = (text: string | RegExp) => expect(chat.getByText(text)).toBeVisible();
  await page.route(EDITS, (route) => route.fulfill(answer({ detail: "stale" }, 409)));
  await send("새 제목");
  await shown("이 페이지는 최신 상태가 아니에요. 새로고침한 뒤 다시 보내주세요.");
  await expect(ask).toHaveValue("새 제목");
  await page.unroute(EDITS);
  // 다시 보내도 거절되는 경우에는 할 일을 알린다. 페이지와 보낸 문장은 그대로 둔다.
  for (const [status, text] of [
    [403, "로그인한 계정이 바뀌어서 고치지 못했어요. 새로고침한 뒤 계정을 확인해주세요."],
    [422, "지금 페이지에 고칠 수 없는 내용이 있어요. 되돌리기를 누른 뒤 다시 보내주세요."],
    [429, "지금 만들고 있는 작업이 많아요. 잠시 뒤 다시 보내주세요."],
  ] as const) {
    await page.route(EDITS, (route) => route.fulfill(answer({ detail: "refused" }, status)));
    await send("새 제목");
    await shown(text);
    // 문장이 끝나면 줄을 바꾼다.
    expect(await chat.getByText(text).innerText()).toBe(text.replace(". ", ".\n"));
    await expect(title).toContainText(demo.a.spec.blocks[0].text);
    await expect(ask).toHaveValue("새 제목");
    await page.unroute(EDITS);
  }

  let result: object = { status: "failed", errorCode: "GENERATION_TIMEOUT" };
  await page.unroute(POLL);
  // 서버 작업이 끝난 뒤에 결과를 바꿔 준다. 먼저 끝내면 남은 작업이 동시 2건 한도에 걸린다.
  await page.route(POLL, async (route) => {
    const { status } = await (await route.fetch()).json();
    await route.fulfill(answer({ jobId: "x", ...(status === "running" ? { status } : result) }));
  });
  await send("새 제목");
  await shown(/시간이 너무 오래 걸려서/);
  result = { status: "failed", errorCode: "INVALID_OUTPUT" };
  await send("새 제목");
  await shown("AI가 요청을 제대로 이해하지 못했어요. 조금 더 자세히 적어서 보내주세요.");
  await expect(ask).toHaveValue("새 제목");
  await expect(title).toContainText(demo.a.spec.blocks[0].text);

  const { blocks, ...rest } = demo.a.spec;
  const done = (text: string) => ({
    status: "succeeded",
    revision: 1,
    spec: { ...rest, blocks: [{ ...blocks[0], text }, ...blocks.slice(1)] },
    reason: "색은 아직 바꿀 수 없어요.",
  });
  // 바뀐 내용이 없으면 되돌릴 것도 없다.
  result = done(blocks[0].text);
  await send("어두운 색으로 바꿔줘");
  await shown("페이지는 그대로 두었어요.");
  await expect(chat.locator(".g-reason")).toHaveText("안내색은 아직 바꿀 수 없어요.");
  await expect(button("되돌리기")).toBeDisabled();
  await expect(ask).toHaveValue("");
  result = done("짧은 제목");
  await send("제목을 줄이고 어둡게 바꿔줘");
  await shown("고칠 수 있는 부분만 바꿨어요.");
  await expect(title).toContainText("짧은 제목");
  await expect(chat.locator(".g-reason")).toHaveCount(2);
  expect(held.on).toBe(true);
});

test("채팅 수정 · 새로고침해도 이어 가고 멈추면 늦은 결과를 버린다", async ({ page }) => {
  const { chat, held, ask, title, about, button, send, retitle } = await drafted(page);
  const pending = () => page.evaluate(() => sessionStorage.getItem("grigo-edit"));
  await retitle("직접 고친 제목");
  // 공개하지 않은 편집까지 되살아난 채로 기다린다.
  await title.click();
  await send("새 제목");
  await expect.poll(pending).not.toBeNull();
  await page.reload();
  await expect(title).toContainText("직접 고친 제목");
  await expect(title.locator(".g-frame")).toBeVisible();
  held.on = false;
  await expect(chat.getByText("제목을 바꿨어요.")).toBeVisible();
  await expect(title).toContainText("새 제목");
  expect(await pending()).toBeNull();
  await button("되돌리기").click();
  await expect(title).toContainText("직접 고친 제목");

  held.on = true;
  await send("mock:fail");
  await expect.poll(pending).not.toBeNull();
  await page.reload();
  await expect(page.locator(".g-frame--page")).toBeVisible();
  held.on = false;
  await expect(chat.getByText(/^잠시 문제가 생겨서 고치지 못했어요/)).toBeVisible();
  await expect(title).toContainText("직접 고친 제목");

  held.on = true;
  await title.click();
  await ask.fill("늦은 제목");
  await ask.press("Enter");
  await expect.poll(pending).not.toBeNull();
  const cancelled = cancels(page);
  const { job: running } = JSON.parse((await pending())!);
  await button("고치기 멈추기").click();
  await expect.poll(() => cancelled).toEqual([running]);
  await expect(chat.getByText("고치기를 멈췄어요.")).toBeVisible();
  await expect(ask).toHaveValue("늦은 제목");
  await expect(about).toHaveText("제목");
  expect(await pending()).toBeNull();
  held.on = false;
  await page.waitForTimeout(1500);
  await expect(title).toContainText("직접 고친 제목");
  await expect(button("공개하기")).toBeEnabled();
});

test("멈추기 · 접수 전에 멈추고 같은 문장을 다시 보내도 새 요청은 이어진다", async ({ page }) => {
  const { chat, held, ask, title, button, send } = await drafted(page);
  const cancelled = cancels(page);
  const sent: { key: string; job: string }[] = [];
  let release = () => {};
  const late = new Promise<void>((done) => (release = done));
  await page.route(EDITS, async (route) => {
    const response = await route.fetch({ postData: legacyAIBody(route) });
    const first = !sent.length;
    sent.push({
      key: route.request().headers()["idempotency-key"],
      job: (await response.json()).jobId,
    });
    // 첫 요청의 접수 응답만 늦게 돌려준다.
    if (first) await late;
    await route.fulfill({ response });
  });
  await send("새 제목");
  await expect.poll(() => sent.length).toBe(1);
  await button("고치기 멈추기").click();
  await expect(ask).toHaveValue("새 제목");
  await ask.press("Enter");
  await expect.poll(() => sent.length).toBe(2);
  // 늦게 온 첫 응답은 첫 작업만 취소한다.
  const stopped = page.waitForResponse((r) => CANCEL.test(r.url()));
  release();
  expect((await stopped).url()).toContain(sent[0].job);
  held.on = false;
  await expect(chat.getByText("페이지를 바꿨어요.")).toBeVisible();
  await expect(chat.getByText(/고치지 못했어요/)).toHaveCount(0);
  await expect(title).toContainText("새 제목");
  expect(sent[1].key).not.toBe(sent[0].key);
  expect(sent[1].job).not.toBe(sent[0].job);
  expect(cancelled).not.toContain(sent[1].job);
});

test("멈추기 · 취소하지 못해도 화면은 바로 멈춘다", async ({ page }) => {
  await page.route(CANCEL, (route) => route.abort());
  const { chat, ask, title, button, send } = await drafted(page);
  const failed = page.waitForEvent("requestfailed", (r) => CANCEL.test(r.url()));
  await send("늦은 제목");
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem("grigo-edit"))).not.toBeNull();
  await button("고치기 멈추기").click();
  await failed;
  await expect(chat.getByText("고치기를 멈췄어요.")).toBeVisible();
  await expect(chat.getByText(/고치지 못했어요/)).toHaveCount(0);
  await expect(ask).toHaveValue("늦은 제목");
  await expect(title).toContainText(demo.a.spec.blocks[0].text);
  await expect(button("공개하기")).toBeEnabled();
});

test("만드는 중 · 첫 화면에서 새로 만들면 이전 작업을 취소한다", async ({ page }) => {
  await signIn(page);
  const cancelled = cancels(page);
  await page.route(POLL, (route) =>
    route.fulfill(answer({ jobId: "held", status: "running" })),
  );
  await make(page);
  await expect.poll(() => job(page)).not.toBeNull();
  const first = await job(page);
  await page.evaluate(() => (location.hash = ""));
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill("도자기 공방 사이트를 만들어줘");
  await prompt.press("Enter");
  // 취소 응답이 먼저 오더라도 새 작업이 접수돼야 afterEach가 그 작업까지 기다릴 수 있다.
  const replacing = page.waitForResponse(
    (r) => /\/generations$/.test(r.url()) && r.request().method() === "POST",
  );
  await page
    .getByRole("alertdialog", { name: "새로 만들까요?" })
    .getByRole("button", { name: "새로 만들기" })
    .click();
  await expect.poll(() => cancelled).toEqual([first]);
  const accepted = await replacing;
  expect(accepted.status()).toBe(202);
  const second = (await accepted.json()).jobId;
  expect(second).toBeTruthy();
  expect(second).not.toBe(first);
  await expect.poll(() => job(page)).toBe(second);
});

test("공개 확인 · 두 번 눌러야 공개되고 실패하면 확인 화면에 남는다", async ({ page }) => {
  const { chat, held, title, button, send, retitle } = await drafted(page);
  held.on = false;
  const top = page.getByRole("banner"),
    sheet = page.getByRole("region", { name: "미리보기" });
  const sent: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && /\/releases$/.test(r.url()))
      sent.push(r.headers()["idempotency-key"]);
  });
  await button("공개하기").click();
  await expect(page.getByRole("heading", { name: "이대로 공개할까요?" })).toBeFocused();
  await expect(sheet.getByText("http://127.0.0.1:3001/?site=founder-a")).toBeVisible();
  await expect(top.getByRole("button", { name: "공개하기" })).toBeDisabled();
  await expect(page.getByRole("toolbar", { name: "편집 도구" })).toBeHidden();
  await expect(top.locator("[aria-current]")).toHaveCount(0);
  const go = sheet.getByRole("button", { name: "공개하기", exact: true });
  await expect(go).toBeDisabled();
  await sheet.getByRole("button", { name: "더 고치기" }).click();
  await expect(title).toBeVisible();
  expect(sent).toHaveLength(0);

  // 확인 화면에서 채팅으로 고치면 사이트 화면으로 돌아온다.
  await button("공개하기").click();
  await send("채팅으로 고친 제목");
  await expect(chat.getByText("페이지를 바꿨어요.")).toBeVisible();
  await expect(title).toContainText("채팅으로 고친 제목");

  // 실패하면 확인 화면에 남고, 다시 누르면 같은 요청으로 이어진다.
  await page.route("**/releases", (route) => route.abort());
  await button("공개하기").click();
  await sheet.getByLabel("내용을 모두 확인했어요").check();
  await go.click();
  await expect(sheet.getByRole("status")).toBeVisible();
  await page.unroute("**/releases");
  await go.click();
  await expect(page.getByRole("heading", { name: "사이트를 공개했어요" })).toBeVisible();
  expect(sent).toHaveLength(2);
  expect(sent[0]).toBe(sent[1]);
  await expect(sheet.getByText(/^접수 번호 \S+$/)).toBeVisible();
  await sheet.getByRole("button", { name: "편집 화면으로 가기" }).click();

  // 공개한 사이트는 새 탭으로 연다.
  const [visitor] = await Promise.all([
    page.waitForEvent("popup"),
    top.getByRole("link", { name: "사이트 보기" }).click(),
  ]);
  await expect(visitor.getByText("채팅으로 고친 제목")).toBeVisible();

  // 취소하면 공개한 채로 남는다.
  const down = page.getByRole("alertdialog", { name: "공개를 내릴까요?" });
  await top.getByRole("button", { name: "공개 내리기" }).click();
  await expect(down).toContainText("일주일 동안은 바로 다시 열 수 있어요.");
  await expect(down.getByRole("button", { name: "공개 내리기" })).toBeEnabled();
  await down.getByRole("button", { name: "취소" }).click();
  await expect(down).toBeHidden();

  // 고치면 상단에는 다시 공개하기만 남고, 내리기는 확인 화면 아래에 있다. 다시 공개할 때는 체크하지 않는다.
  await retitle("공개 뒤 제목");
  await expect(top.getByRole("button", { name: "공개 내리기" })).toBeHidden();
  await button("다시 공개하기").click();
  await expect(sheet.getByRole("checkbox")).toHaveCount(0);
  await sheet.getByRole("button", { name: "공개 내리기" }).click();
  await expect(down).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("heading", { name: "바뀐 내용을 다시 공개할까요?" })).toBeVisible();
  // 다시 공개하기 전에는 방문자에게 이전 내용이 보인다.
  await visitor.reload();
  await expect(visitor.getByText("채팅으로 고친 제목")).toBeVisible();
});

test("공개 내리기 · 방문자에게 점검 중을 보여주고 새로고침한 뒤에도 다시 연다", async ({ page }) => {
  const { held, title, button, retitle } = await drafted(page);
  held.on = false;
  await page.unroute(HISTORY);
  await retitle("내렸다가 다시 여는 제목");
  await publish(page);
  const top = page.getByRole("banner");
  const down = page.getByRole("alertdialog", { name: "공개를 내릴까요?" });
  const run = down.getByRole("button", { name: "공개 내리기" });
  const closed = page.getByRole("status").filter({ hasText: "공개를 내렸어요" });
  const visitor = await page.context().newPage();
  const visit = () => visitor.goto("http://127.0.0.1:3001/?site=founder-a");

  // 실패하면 팝업에 알리고 공개한 채로 남는다.
  await page.route("**/unpublish", (route) => route.fulfill(answer({}, 500)));
  await top.getByRole("button", { name: "공개 내리기" }).click();
  await run.click();
  await expect(down.getByRole("alert")).toContainText("공개를 내리지 못했어요.");
  await visit();
  await expect(visitor.getByText("내렸다가 다시 여는 제목")).toBeVisible();
  await page.unroute("**/unpublish");
  await run.click();
  await expect(down).toBeHidden();
  await expect(closed).toBeVisible();
  await expect(top.getByRole("link", { name: "사이트 보기" })).toHaveCount(0);
  await visit();
  await expect(visitor.getByRole("heading", { name: "잠시 점검 중이에요" })).toBeVisible();
  await expect(visitor.getByText("내렸다가 다시 여는 제목")).toHaveCount(0);

  // 새로고침해도 내린 상태가 이어지고, 고친 내용은 다시 열어도 반영되지 않는다.
  await page.reload();
  await expect(closed).toBeVisible();
  await retitle("내린 뒤에 고친 제목");
  await page.route("**/reopen", (route) => route.fulfill(answer({}, 500)));
  await button("다시 열기").click();
  await expect(page.getByText(/사이트를 다시 열지 못했어요/)).toBeVisible();
  await expect(closed).toBeVisible();
  await page.unroute("**/reopen");
  await button("다시 열기").click();
  await expect(closed).toHaveCount(0);
  await expect(button("다시 공개하기")).toBeEnabled();
  await expect(title).toContainText("내린 뒤에 고친 제목");
  await visit();
  await expect(visitor.getByText("내렸다가 다시 여는 제목")).toBeVisible();
});

test("사이트 이름 · 바꾸면 푸터의 저작권 문구도 함께 바뀐다", async ({ page }) => {
  const props = { copyright: "© All. All rights reserved.", notice: "All 안내" };
  const spec = {
    schemaVersion: 2,
    pageType: "landing",
    // 저작권 문구의 다른 낱말과 겹치는 이름
    siteName: "All",
    theme: "clean-blue",
    brandColor: "#0059AF",
    blocks: [{ id: "el_001", type: "SiteFooter", variant: "basic", props }],
  };
  const saved = { jobId: "saved", revision: 1, spec, version: 1, savedAt: new Date().toISOString() };
  await signIn(page);
  await page.route(DRAFT, (route) =>
    route.request().method() === "GET" ? route.fulfill(answer(saved)) : route.fallback(),
  );
  await page.route(POLL, (route) => route.fulfill(answer({ ...saved, status: "succeeded" })));
  await page.goto("http://127.0.0.1:3000/#make");
  await page.reload();
  const sent = page.waitForRequest((r) => DRAFT.test(r.url()) && r.method() === "POST");
  await page.getByRole("button", { name: "사이트 이름 변경" }).click();
  const rename = page.getByRole("dialog", { name: "사이트 이름 변경" });
  await rename.getByRole("textbox").fill("새 $& 공방");
  await rename.getByRole("button", { name: "저장" }).click();
  const next = (await sent).postDataJSON().spec;
  expect(next.siteName).toBe("새 $& 공방");
  expect(next.blocks[0].props).toEqual({ ...props, copyright: "© 새 $& 공방. All rights reserved." });
});

test("공개 내리기 · 개인 작업공간도 새로고침한 뒤에 내리고 다시 연다", async ({ page }) => {
  // 모의 로그인에는 개인 작업공간이 없다. 화면에는 개인 siteId를 주고 요청은 서버의 A로 넘긴다.
  const mine = "founder-" + "1".repeat(32);
  await page.route("**/v1/auth/me", async (route) => {
    const response = await route.fetch();
    const who = await response.json();
    await route.fulfill({ response, json: who.userId ? { ...who, siteId: mine } : who });
  });
  let published = false;
  await page.route(`**/v1/sites/${mine}/**`, (route) => {
    const url = route.request().url();
    // 초안과 공개 전 이력은 다른 시험처럼 비어 있는 것으로 답한다.
    if (DRAFT.test(url) || (!published && HISTORY.test(url) && route.request().method() === "GET"))
      return route.fallback();
    return route.continue({
      url: url.replace(mine, "founder-a"),
      headers: { ...route.request().headers(), authorization: "Bearer dev-a" },
      ...(AI_REQUEST.test(url) && route.request().method() === "POST" ? { postData: legacyAIBody(route) } : {}),
    });
  });
  const { button, retitle } = await drafted(page);
  await page.unroute(POLL);
  await retitle("개인 작업공간 제목");
  await publish(page);
  published = true;
  const top = page.getByRole("banner");
  const closed = page.getByRole("status").filter({ hasText: "공개를 내렸어요" });

  await page.reload();
  await expect(top.getByRole("link", { name: "사이트 보기" })).toHaveAttribute("href", new RegExp(mine));
  await top.getByRole("button", { name: "공개 내리기" }).click();
  await page
    .getByRole("alertdialog", { name: "공개를 내릴까요?" })
    .getByRole("button", { name: "공개 내리기" })
    .click();
  await expect(closed).toBeVisible();

  await page.reload();
  await expect(closed).toBeVisible();
  await button("다시 열기").click();
  await expect(closed).toHaveCount(0);
  await expect(top.getByRole("button", { name: "공개 내리기" })).toBeVisible();
});

test("공개 내리기 · 변경 응답만 유실되면 서버 상태로 내리기와 다시 열기를 확인한다", async ({ page }) => {
  const { held, button, retitle } = await drafted(page);
  held.on = false;
  await page.unroute(HISTORY);
  await retitle("응답이 유실된 공개본");
  await publish(page);
  const visitor = await page.context().newPage();
  const visit = () => visitor.goto("http://127.0.0.1:3001/?site=founder-a");
  const changes: string[] = [];
  await page.route(/\/(unpublish|reopen)$/, async (route) => {
    changes.push(route.request().url().split("/").pop()!);
    const response = await route.fetch();
    expect(response.status()).toBe(200);
    await route.abort("failed");
  });
  await button("공개 내리기").click();
  await page.getByRole("alertdialog").getByRole("button", { name: "공개 내리기" }).click();
  await expect(button("다시 열기")).toBeVisible();
  await visit();
  await expect(visitor.getByRole("heading", { name: "잠시 점검 중이에요" })).toBeVisible();

  await page.bringToFront();
  await page.getByRole("button", { name: "Demo Founder" }).click();
  const card = page.getByRole("region", { name: "사이트 관리" });
  await expect(card).toContainText("공개 내림");
  await button("다시 열기").click();
  await expect(button("공개 내리기")).toBeVisible();
  await expect(card).toContainText("공개 중");
  await visit();
  await expect(visitor.getByText("응답이 유실된 공개본")).toBeVisible();
  expect(changes).toEqual(["unpublish", "reopen"]);
});

test("공개 내리기 · 상태 재조회까지 실패하면 확인이 필요하다고 알린다", async ({ page }) => {
  const { held, button } = await drafted(page);
  held.on = false;
  await publish(page);
  await page.route("**/unpublish", (route) => route.abort("timedout"));
  await page.route("**/publication", (route) => route.abort("failed"));
  await button("공개 내리기").click();
  const dialog = page.getByRole("alertdialog");
  await dialog.getByRole("button", { name: "공개 내리기" }).click();
  await expect(dialog.getByRole("alert")).toContainText("공개 상태를 확인하지 못했어요");
});

async function closedTab(page: Page) {
  const { held, button } = await drafted(page);
  held.on = false;
  await publish(page);
  const deadline = (await page.evaluate(() => Date.now())) + 60_000;
  const state = { status: "unpublished", reopenUntil: new Date(deadline).toISOString() };
  await page.route("**/unpublish", (route) => route.fulfill(answer(state)));
  await button("공개 내리기").click();
  await page.getByRole("alertdialog").getByRole("button", { name: "공개 내리기" }).click();
  await expect(button("다시 열기")).toBeVisible();
  return { button, deadline, state };
}

test("공개 내리기 · 탭을 열어 둔 채 기한이 지나면 공개하기로 바뀐다", async ({ page }) => {
  await page.clock.install();
  const { button } = await closedTab(page);
  await page.clock.fastForward(61_000);
  await expect(button("다시 열기")).toHaveCount(0);
  await expect(button("공개하기")).toBeEnabled();
  await expect(page.getByText(/다시 열기 기한이 지났어요/)).toBeVisible();
});

for (const expired of [true, false]) {
  test(`공개 내리기 · 다시 열기 409 후 ${expired ? "기한 만료" : "게시 진행 중"} 안내`, async ({ page }) => {
    const { button, deadline, state } = await closedTab(page);
    await page.route("**/reopen", (route) => route.fulfill(answer({}, 409)));
    await page.route("**/publication", (route) => route.fulfill(answer(state)));
    // 절전 탭처럼 타이머가 돌기 전에 시각만 바뀐 상황이다.
    if (expired) await page.clock.setFixedTime(new Date(deadline));
    const checked = page.waitForResponse("**/publication");
    await button("다시 열기").click();
    await checked;
    if (expired) {
      await expect(button("공개하기")).toBeEnabled();
      await expect(page.getByText(/다시 열기 기한이 지났어요/)).toBeVisible();
    } else {
      await expect(button("다시 열기")).toBeEnabled();
      await expect(page.getByText(/게시가 진행 중이에요/)).toBeVisible();
    }
    await expect(page.getByText(/잠시 후 다시 눌러주세요/)).toHaveCount(0);
  });
}

test("공개 내리기 · 로그인이 풀렸으면 로그인 화면으로 보낸다", async ({ page }) => {
  const { held, button } = await drafted(page);
  held.on = false;
  await publish(page);
  await page.route("**/unpublish", async (route) => {
    await page.context().clearCookies();
    await route.fulfill(answer({}, 401));
  });
  await button("공개 내리기").click();
  await page
    .getByRole("alertdialog", { name: "공개를 내릴까요?" })
    .getByRole("button", { name: "공개 내리기" })
    .click();
  await expect(page).toHaveURL(/#login$/);
});

test("공개 확인 · 새로 만든 페이지는 확인 목록을 다시 보여준다", async ({ page }) => {
  const { chat, held, title, button, send, retitle } = await drafted(page);
  held.on = false;
  await page.unroute(HISTORY);
  const sheet = page.getByRole("region", { name: "미리보기" });
  await publish(page);
  // 같은 페이지를 고친 것은 확인 목록 없이 다시 공개한다.
  await retitle("고친 제목");
  await publish(page, true);

  await page.getByRole("link", { name: "GRIGO 첫 화면" }).click();
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  await page
    .getByRole("alertdialog", { name: "새로 만들까요?" })
    .getByRole("button", { name: "새로 만들기" })
    .click();
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  // AI로 고치고 새로고침해도 새로 만든 페이지다.
  await send("새 페이지 제목");
  await expect(chat.getByText("페이지를 바꿨어요.")).toBeVisible();
  await page.reload();
  await expect(title).toContainText("새 페이지 제목");
  await expect(page.getByRole("link", { name: "사이트 보기" })).toBeVisible();
  await button("공개하기").click();
  await expect(page.getByRole("heading", { name: "새 페이지를 공개할까요?" })).toBeVisible();
  await expect(sheet.getByText("지금 공개 중인 페이지가 이 페이지로 바뀌어요.")).toBeVisible();
  await expect(sheet.getByRole("button", { name: "공개하기", exact: true })).toBeDisabled();
  await expect(sheet.getByRole("button", { name: "공개 내리기" })).toBeVisible();
  // 예시 후기가 남았는지도 한 번 더 묻는다. 막지는 않는다.
  await expect(sheet.getByRole("listitem")).toHaveText([
    "가격과 날짜가 맞나요?",
    "연락처와 장소가 맞나요?",
    "후기가 있다면 실제로 받은 후기인가요?",
    "공개하면 안 되는 개인정보가 없나요?",
  ]);

  // 서버가 실패라고 하면 접수 번호와 함께 알린다.
  await sheet.getByLabel("내용을 모두 확인했어요").check();
  await page.route(HISTORY, (route) =>
    route.request().method() === "POST"
      ? route.fulfill(answer({ requestId: "r-1", status: "failed", errorCode: "PUBLISH_FAILED" }))
      : route.fallback(),
  );
  await sheet.getByRole("button", { name: "공개하기", exact: true }).click();
  await expect(sheet.getByRole("status")).toHaveText(
    "공개하지 못했어요. 방문자에게 보이는 화면은 바뀌지 않았어요. 접수 번호 r-1",
  );
  await page.unroute(HISTORY);
  await sheet.getByRole("button", { name: "공개하기", exact: true }).click();
  await expect(page.getByRole("heading", { name: "사이트를 공개했어요" })).toBeVisible();
  await sheet.getByRole("button", { name: "편집 화면으로 가기" }).click();

  // 공개한 뒤에 고치면 같은 페이지를 고친 것이다.
  await retitle("공개한 뒤 고친 제목");
  await expect(button("다시 공개하기")).toBeEnabled();
});

test("공개 확인 · 공개 응답을 받지 못해도 그 뒤에 고친 내용이 남는다", async ({ page }) => {
  const { held, title, button, retitle } = await drafted(page);
  held.on = false;
  await page.unroute(HISTORY);
  await retitle("응답을 못 받은 공개");
  const sheet = page.getByRole("region", { name: "미리보기" });
  const top = page.getByRole("banner");
  // 서버는 공개했지만 화면은 답을 받지 못한다.
  await page.route(HISTORY, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    await route.fetch();
    await route.abort();
  });
  await button("공개하기").click();
  await sheet.getByLabel("내용을 모두 확인했어요").check();
  await sheet.getByRole("button", { name: "공개하기", exact: true }).click();
  await expect(sheet.getByText(/공개됐는지 확인하지 못했어요/)).toBeVisible();
  await page.unroute(HISTORY);
  await expect
    .poll(async () => (await page.request.get("http://127.0.0.1:8001/sites/founder-a")).text())
    .toContain("응답을 못 받은 공개");
  // 고쳐서 다시 공개하면 번호가 달라 거절되고, 안내대로 새로고침해도 고친 내용이 남는다.
  await sheet.getByRole("button", { name: "더 고치기" }).click();
  await retitle("그 뒤에 고친 제목");
  await top.getByRole("button", { name: "공개하기", exact: true }).click();
  await sheet.getByLabel("내용을 모두 확인했어요").check();
  await sheet.getByRole("button", { name: "공개하기", exact: true }).click();
  await expect(sheet.getByText(/새로고침해도 안 되면/)).toBeVisible();
  await page.reload();
  await expect(title).toContainText("그 뒤에 고친 제목");
  await publish(page, true);
  await page.goto("http://127.0.0.1:3001/?site=founder-a");
  await expect(page.getByText("그 뒤에 고친 제목")).toBeVisible();
});

test("공개 확인 · 새로고침해도 공개한 상태를 이어 간다", async ({ page }) => {
  const { chat, held, title, button, send, retitle } = await drafted(page);
  held.on = false;
  await page.unroute(HISTORY);
  // 서버와 화면이 같은 해시를 내는지 함께 보도록 따옴표, 역슬래시, 이모지를 넣는다.
  await retitle('따옴표 " 역슬래시 \\ 이모지 🎨 é');
  await publish(page);
  const top = page.getByRole("banner");

  // 이력을 한 번 못 읽어도 다시 확인한다.
  let failures = 0;
  await page.route(HISTORY, (route) =>
    route.request().method() === "GET" && !failures++ ? route.abort() : route.fallback(),
  );
  await page.reload();
  await expect(title).toContainText("이모지 🎨 é");
  await expect(button("공개 내리기")).toBeEnabled();
  expect(failures).toBeGreaterThan(1);
  await expect(top.getByRole("link", { name: "사이트 보기" })).toHaveAttribute(
    "href",
    "http://127.0.0.1:3001/?site=founder-a&owner=1",
  );

  // 이어서 고쳤다가 되돌리면 다시 공개한 상태다.
  await retitle("새로고침 뒤 제목");
  await expect(button("다시 공개하기")).toBeEnabled();
  await button("되돌리기").click();
  await expect(button("공개 내리기")).toBeEnabled();

  // AI로 고친 초안은 새로고침해도 공개본과 다르다.
  await send("채팅으로 고친 제목");
  await expect(chat.getByText("페이지를 바꿨어요.")).toBeVisible();
  await page.reload();
  await expect(title).toContainText("채팅으로 고친 제목");
  await publish(page, true);
  await page.reload();
  await expect(title).toContainText("채팅으로 고친 제목");
  await expect(button("공개 내리기")).toBeEnabled();

  // 탭에 초안이 없어도 공개 중인 사이트를 보고 내릴 수 있다.
  await page.evaluate(() => sessionStorage.removeItem("grigo-job"));
  await page.reload();
  await expect(button("공개 내리기")).toBeEnabled();
  await expect(top.getByRole("link", { name: "사이트 보기" })).toBeVisible();
});

test("비교 화면 · 번갈아 보고, 적용에 실패하면 남아 있고, 적용한 뒤에는 다시 적용하지 않는다", async ({
  page,
}) => {
  await signIn(page, "kakao");
  const sent: string[] = [];
  let status = "failed";
  await page.route(HISTORY, (route) => {
    if (route.request().method() === "GET") return route.fulfill(answer([]));
    sent.push(route.request().headers()["idempotency-key"]);
    return route.fulfill(
      answer({ requestId: "req", status, publicUrl: "http://127.0.0.1:3001/?site=b" }),
    );
  });
  await page.goto("http://127.0.0.1:3000/#make");
  await page.getByRole("button", { name: "분석", exact: true }).click();
  const chat = page.getByLabel("채팅"),
    data = page.getByLabel("미리보기", { exact: true });
  await chat.getByRole("button", { name: "개선 시안 보기" }).click();
  await expect(chat.getByText(/번갈아 보면서 비교해 보세요/)).toBeVisible();

  // 처음에는 개선 시안만 보이고, 바꿔도 높이가 그대로다.
  const card = data.locator(".g-compare-card"),
    next = card.getByText(demo.b.candidate.blocks[0].text),
    now = card.getByText(demo.b.current.blocks[0].text);
  await expect(next).toBeVisible();
  await expect(now).toBeHidden();
  const height = (await card.boundingBox())!.height;
  await card.getByRole("button", { name: "지금 화면" }).click();
  await expect(now).toBeVisible();
  await expect(next).toBeHidden();
  expect((await card.boundingBox())!.height).toBe(height);

  // 크게 보기는 고른 화면에서 이어지고, 안에서도 바꿔 볼 수 있다.
  await card.getByRole("button", { name: "크게 보기" }).click();
  const big = page.getByRole("dialog", { name: "크게 보기" });
  await expect(big.getByText(demo.b.current.blocks[0].text)).toBeVisible();
  await big.getByRole("button", { name: "개선 시안" }).click();
  await expect(big.getByText(demo.b.candidate.blocks[0].text)).toBeVisible();
  await big.getByRole("button", { name: "닫기" }).click();
  await expect(big).toBeHidden();
  await expect(next).toBeVisible();

  // 실패하면 적용했다고 하지 않고 다시 누를 수 있다.
  const apply = data.getByRole("button", { name: "V2 적용" }),
    state = data.getByRole("status");
  await apply.click();
  await expect(state).toContainText("공개 실패");
  await expect(state).not.toContainText("V2를 적용했어요");
  await expect(apply).toBeEnabled();
  status = "live";
  await apply.click();
  await expect(state).toContainText("V2를 적용했어요");
  expect(new Set(sent).size).toBe(2);
  await expect(data.getByRole("link", { name: "공개 페이지 보기" })).toHaveAttribute(
    "href",
    "http://127.0.0.1:3001/?site=b&owner=1",
  );
  await expect(card.getByRole("button", { name: "바꾼 뒤" })).toBeVisible();

  // 나갔다 와도 적용한 상태가 남고, 채팅 안내는 한 번만 남긴다.
  await data.getByRole("button", { name: /분석으로 돌아가기/ }).click();
  await data.getByRole("button", { name: "개선 시안 보기" }).click();
  await expect(state).toContainText("V2를 적용했어요");
  await expect(apply).toHaveCount(0);
  await expect(chat.getByText(/번갈아 보면서 비교해 보세요/)).toHaveCount(1);

  // 좁은 화면에서도 토글이 보이고 옆으로 넘치지 않는다.
  await page.setViewportSize({ width: 375, height: 812 });
  await page.evaluate(() => (location.hash = "view"));
  await expect(card.getByRole("button", { name: "바꾸기 전" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375);
});

test("비교 화면 · V1 복원 후 같은 탭에서 V4를 적용한다", async ({ page }) => {
  await signIn(page, "kakao");
  let baseRelease = "v1";
  let activeHash = "";
  await page.route("**/proposal", async (route) => {
    const res = await route.fetch();
    await route.fulfill(answer({ ...(await res.json()), baseRelease }));
  });
  await page.route(HISTORY, async (route) => {
    if (route.request().method() === "GET")
      return route.fulfill(answer(activeHash ? [{ specHash: activeHash }] : []));
    const body = route.request().postDataJSON();
    expect(body.baseRelease).toBe(baseRelease);
    activeHash = body.candidateHash;
    await route.fulfill(
      answer({
        requestId: "apply-" + baseRelease,
        status: "live",
        publicUrl: "http://127.0.0.1:3001/?site=b",
      }),
    );
  });
  await page.goto("http://127.0.0.1:3000/#make");
  await page.getByRole("button", { name: "분석", exact: true }).click();
  const data = page.getByLabel("미리보기", { exact: true });
  for (const version of ["V2", "V4"]) {
    await data.getByRole("button", { name: "개선 시안 보기" }).click();
    await data.getByRole("button", { name: version + " 적용" }).click();
    await expect(data.getByRole("status")).toContainText(version + "를 적용했어요");
    if (version === "V2") {
      baseRelease = "v3";
      activeHash = "";
      await data.getByRole("button", { name: /분석으로 돌아가기/ }).click();
    }
  }
  await page.reload();
  await page.getByRole("button", { name: "분석", exact: true }).click();
  await data.getByRole("button", { name: "개선 시안 보기" }).click();
  await expect(data.getByRole("status")).toContainText("V4를 적용했어요");
  await expect(data.getByRole("button", { name: "V4 적용" })).toHaveCount(0);
});

test("비교 화면 · 다른 창에서 먼저 적용했으면 오류 대신 적용한 상태를 보여준다", async ({ page }) => {
  await signIn(page, "kakao");
  let hash = "",
    applied = false,
    broken = true;
  await page.route("**/proposal", async (route) => {
    const res = await route.fetch();
    hash = (await res.json()).candidateHash;
    await route.fulfill({ response: res });
  });
  await page.route(HISTORY, (route) => {
    if (route.request().method() === "POST") {
      applied = true;
      return route.fulfill(answer({ detail: "stale" }, 409));
    }
    if (broken) return route.abort();
    return route.fulfill(answer(applied ? [{ specHash: hash }] : []));
  });
  await page.goto("http://127.0.0.1:3000/#make");
  await page.getByRole("button", { name: "분석", exact: true }).click();
  const data = page.getByLabel("미리보기", { exact: true }),
    state = data.getByRole("status"),
    apply = data.getByRole("button", { name: "V2 적용" });
  // 이력을 읽지 못해도 비교 화면은 열리고, 확인되지 않으면 적용했다고 하지 않는다.
  await data.getByRole("button", { name: "개선 시안 보기" }).click();
  await apply.click();
  await expect(state).toContainText("이미 적용됐거나");
  await expect(state).not.toContainText("V2를 적용했어요");
  broken = false;
  await apply.click();
  await expect(state).toContainText("V2를 적용했어요");
  await expect(state).not.toContainText("이미 적용됐거나");
});

test("비교 화면 · 다른 사이트의 시안도 받은 내용대로 보여준다", async ({ page }) => {
  await signIn(page, "kakao");
  const block = (id: string, type: string, text: string) => ({ id, type, text });
  const [title, intro, card, form] = [
    block("t", "heading", "성수 도자기 공방"),
    block("i", "text", "흙으로 그릇을 만들어요"),
    block("c", "card", "초보자 환영"),
    block("f", "button", "체험 예약"),
  ];
  const proposal = {
    prepared: true,
    proposalId: "other",
    candidateHash: "h",
    baseRelease: "v4",
    current: { schemaVersion: 1, blocks: [title, intro, card, form] },
    candidate: {
      schemaVersion: 1,
      blocks: [
        title,
        { ...form, text: "이번 주 체험 예약" },
        card,
        block("p", "text", "1인 3만원"),
      ],
    },
  };
  await page.route("**/proposal", (route) => route.fulfill(answer(proposal)));
  // 버튼 숫자가 없는 다른 사이트의 보고. 시연용 예시 숫자를 대신 보여주지 않는다.
  const report: Record<string, unknown> = {
    reportId: "other",
    asOf: "2026-12-29",
    dailyVisitors: [5, 9, 6],
  };
  await page.route("**/report", (route) => route.fulfill(answer(report)));
  await page.goto("http://127.0.0.1:3000/#make");
  await page.getByRole("button", { name: "분석", exact: true }).click();
  const data = page.getByLabel("미리보기", { exact: true });
  const open = () => data.getByRole("button", { name: "개선 시안 보기" }).click();
  await expect(data.getByRole("heading", { level: 1 })).toHaveText("오늘 6명이 왔어요");
  await expect(data.getByText("오늘은 전날보다 33% 더 적게 왔어요")).toBeVisible();
  await expect(data.getByText("−3명", { exact: true })).toBeVisible();
  await expect(data).not.toContainText(/주말|버튼을 누른|감소 인원|어디까지 봤나요|52명|18명/);
  await open();
  const view = data.locator(".g-compare");
  await expect(view).toContainText("지금 화면에서 4곳이 바뀌어요");
  await expect(view.getByRole("listitem")).toHaveText([
    "버튼체험 예약→이번 주 체험 예약",
    "카드 위치‘체험 예약’ 버튼 위→‘체험 예약’ 버튼 아래",
    "안내 문구없음→1인 3만원",
    "안내 문구흙으로 그릇을 만들어요→없음",
  ]);
  await expect(view).toContainText("성수 도자기 공방의 공개 페이지가 바로 바뀌어요");
  await expect(view.getByRole("button", { name: "V5 적용" })).toBeVisible();
  // 창업자 B에게만 맞는 말과 숫자가 섞이지 않는다.
  await expect(view).not.toContainText(/주말|휴대폰에서 보이는|92명|V1|V2/);

  // 서버가 버튼 숫자와 사이트 이름을 주면 받은 값으로 보여준다.
  Object.assign(report, {
    cta: { seen: 4, clicked: 1 },
    reach: [
      { name: "제목", seen: 6 },
      { name: "체험 예약 버튼", seen: 4 },
    ],
    siteName: "성수 도자기 공방",
  });
  await page.reload();
  await page.getByRole("button", { name: "분석", exact: true }).click();
  await expect(data.getByRole("heading", { level: 1 })).toHaveText(
    "오늘 6명이 왔고, 1명이 버튼을 눌렀어요",
  );
  await expect(data).toContainText("성수 도자기 공방2026년 12월 29일 기준");
  // 전날 반응을 받지 않았으면 어제를 고를 수 없다.
  await expect(data.getByRole("button", { name: "어제" })).toBeDisabled();
  // 전날 숫자를 받지 않았으면 비교하지 않는다.
  await expect(data.getByText("제목 다음에 가장 많이 줄었어요")).toBeVisible();
  await expect(data.getByRole("list", { name: "전날과 비교" })).toHaveCount(0);
  await expect(data.getByRole("img", { name: "버튼을 본 4명 중 1명이 눌렀어요" })).toBeVisible();
  await expect(data.getByLabel("버튼을 누른 비율 25%")).toHaveText("25%");
  await expect(data).not.toContainText("합성 데이터");
  await open();

  // 공개 번호를 모르면 번호를 지어내지 않는다.
  proposal.baseRelease = "a-1f2e";
  await data.getByRole("button", { name: /분석으로 돌아가기/ }).click();
  await open();
  await expect(view.getByRole("button", { name: "개선 시안 적용" })).toBeVisible();
  await expect(view).not.toContainText(/V\d/);
});

test("비교 화면 · AI가 시안을 만드는 동안 알리고, 옮긴 버튼 하나만 바뀐 것으로 센다", async ({ page }) => {
  await signIn(page, "kakao");
  const { blocks } = demo.b.current,
    form = blocks.at(-1)!;
  const made = {
    prepared: false,
    proposalId: "ai-1",
    candidateHash: "h",
    baseRelease: "v1",
    title: "신청 버튼을 소개 아래로 옮겨 보세요",
    reason: "방문자 144명 중 92명은 버튼을 보지 못했어요.",
    about: "버튼이 아래에 있어 보기 어려웠을 수 있어요.",
    current: demo.b.current,
    candidate: {
      schemaVersion: 1,
      blocks: [...blocks.slice(0, 2), form, ...blocks.slice(2, -1)],
    },
  };
  let asked = 0,
    finish = () => {};
  const ready = new Promise<void>((resolve) => (finish = resolve));
  await page.route("**/proposal", async (route) => {
    asked++;
    await ready;
    await route.fulfill(answer(made));
  });
  await page.goto("http://127.0.0.1:3000/#make");
  await page.getByRole("button", { name: "분석", exact: true }).click();
  const chat = page.getByLabel("채팅", { exact: true }),
    data = page.getByLabel("미리보기", { exact: true });
  // 시안을 열기 전에는 무엇을 바꾸는지 말하지 않는다.
  await expect(data).not.toContainText("제목을 바꿔보세요");
  await data.getByRole("button", { name: "개선 시안 보기" }).click();
  await expect(data.getByRole("button", { name: "시안을 만드는 중…" })).toBeDisabled();
  await expect(chat.getByRole("button", { name: "개선 시안 보기" })).toBeDisabled();
  finish();
  const view = data.locator(".g-compare");
  await expect(view.getByRole("heading", { level: 1 })).toHaveText(made.title);
  expect(asked).toBe(1);
  await expect(view).toContainText("AI가 만든 개선 시안");
  await expect(view).toContainText(made.reason);
  await expect(view).toContainText(made.about);
  await expect(chat).toContainText(made.about);
  await expect(view.getByRole("listitem")).toHaveText([
    "버튼 위치‘토요일에는 기초를 배우고, 일요일에는…’ 아래→‘코딩 기초부터 차근차근 배우는 수업이…’ 아래",
  ]);
  await expect(view.getByRole("button", { name: "V2 적용" })).toBeEnabled();

  // 버튼과 다른 블록을 함께 옮기면 둘 다 말한다.
  const [first, second, third, ...others] = blocks.slice(0, -1);
  made.candidate.blocks = [first, third, second, form, ...others];
  await data.getByRole("button", { name: /분석으로 돌아가기/ }).click();
  await data.getByRole("button", { name: "개선 시안 보기" }).click();
  await expect(view.getByRole("listitem")).toHaveCount(2);
  await expect(view.getByRole("listitem").filter({ hasText: "버튼 위치" })).toHaveCount(1);
});

test("비교 화면 · 시안이 바뀌면 채팅에 새 설명을 한 번만 남긴다", async ({ page }) => {
  await signIn(page, "kakao");
  const { blocks } = demo.b.current;
  // AI가 제때 답하지 못하면 준비된 시안이 먼저 오고, 다시 열면 AI 시안이 온다.
  const { proposalId, current, candidate } = demo.b,
    prepared = { prepared: true, proposalId, candidateHash: "h", baseRelease: "v1", current, candidate };
  const made = {
    ...prepared,
    prepared: false,
    proposalId: "ai-1",
    title: "신청 버튼을 소개 아래로 옮겨 보세요",
    reason: "방문자 144명 중 92명은 버튼을 보지 못했어요.",
    about: "버튼이 아래에 있어 보기 어려웠을 수 있어요.",
    candidate: {
      schemaVersion: 1,
      blocks: [...blocks.slice(0, 2), blocks.at(-1)!, ...blocks.slice(2, -1)],
    },
  };
  let body: typeof prepared = prepared;
  await page.route("**/proposal", (route) => route.fulfill(answer(body)));
  await page.goto("http://127.0.0.1:3000/#make");
  await page.getByRole("button", { name: "분석", exact: true }).click();
  const chat = page.getByLabel("채팅", { exact: true }),
    data = page.getByLabel("미리보기", { exact: true });
  const open = () => data.getByRole("button", { name: "개선 시안 보기" }).click(),
    back = () => data.getByRole("button", { name: /분석으로 돌아가기/ }).click();
  await open();
  await expect(chat.getByText("휴대폰에서 보이는 제목을 바꾼 시안이에요.")).toHaveCount(1);
  body = made;
  await back();
  await open();
  await expect(chat.getByText(made.about)).toHaveCount(1);
  // 같은 시안을 다시 열면 되풀이하지 않는다.
  await back();
  await open();
  await expect(data.locator(".g-compare").getByRole("heading", { level: 1 })).toHaveText(made.title);
  await expect(chat.getByText(made.about)).toHaveCount(1);
});

test("분석 화면 · 최근 7일 방문자가 10명이 되면 개선 제안을 보여준다", async ({ page }) => {
  await signIn(page, "kakao");
  const visit = async (days: number[]) => {
    await page.route("**/report", (route) =>
      route.fulfill(answer({ reportId: "few", asOf: "2026-12-29", dailyVisitors: days })),
    );
    await page.goto("http://127.0.0.1:3000/#make");
    await page.reload();
    await page.getByRole("button", { name: "분석", exact: true }).click();
  };
  const data = page.getByLabel("미리보기", { exact: true });
  const chat = page.getByLabel("채팅", { exact: true });
  const see = { name: "개선 시안 보기" };

  await visit([0, 0, 0, 0, 2, 4, 3]);
  await expect(data.getByText(/조금 더 모인 뒤에/)).toBeVisible();
  await expect(chat).toContainText("12월 29일 방문자는 3명이에요");
  await expect(chat).not.toContainText("개선 시안도 보시겠어요?");
  await expect(page.getByRole("button", see)).toHaveCount(0);

  await visit([0, 0, 0, 0, 2, 4, 4]);
  await expect(data.getByRole("button", see)).toBeVisible();
  await expect(chat).toContainText("개선 시안도 보시겠어요?");
  await expect(chat.getByRole("button", see)).toBeVisible();
});

// #99 · 받은 보고로 분석 화면을 연다. 좁은 화면에서는 화면 보기로 먼저 넘어간다.
async function analysisOf(page: Page, report: object, width = 1280) {
  await page.setViewportSize({ width, height: 900 });
  await signIn(page, "kakao");
  await page.route("**/report", (route) =>
    route.fulfill(answer({ reportId: "r99", asOf: "2026-12-29", ...report })),
  );
  await page.goto("http://127.0.0.1:3000/#make");
  await page.reload();
  if (width < 768) await page.getByRole("button", { name: "화면 보기" }).click();
  await page.getByRole("button", { name: "분석", exact: true }).click();
  return page.getByLabel("미리보기", { exact: true });
}
const REACH = [
  { name: "제목", seen: 100 },
  { name: "상품", seen: 60 },
  { name: "버튼", seen: 40 },
];

test("분석 화면 · 전날 기록이 없는 어제를 고르면 빈 장 대신 안내한다", async ({ page }) => {
  const data = await analysisOf(page, {
    dailyVisitors: [5, 9, 6, 8, 7, 12, 100],
    reach: REACH,
    cta: { seen: 40, clicked: 10 },
    before: {},
  });
  await data.getByRole("group", { name: "구간 및 버튼 분석 날짜" }).getByRole("button", { name: "어제" }).click();
  // 구간 장과 버튼 장에 하나씩
  await expect(data.getByRole("heading", { name: "이날은 모은 기록이 없어요" })).toHaveCount(2);
  await data.getByRole("button", { name: "오늘" }).click();
  await expect(data.getByRole("heading", { name: "이날은 모은 기록이 없어요" })).toHaveCount(0);
  await expect(data.getByText("제목 다음에 가장 많이 줄었어요")).toBeVisible();
});

test("분석 화면 · 증감의 좋고 나쁨을 색 말고 글로도 알린다", async ({ page }) => {
  const data = await analysisOf(page, {
    dailyVisitors: [5, 9, 6, 8, 7, 90, 100],
    reach: REACH,
    cta: { seen: 40, clicked: 10 },
    before: {
      reach: [
        { name: "제목", seen: 90 },
        { name: "상품", seen: 59 },
        { name: "버튼", seen: 33 },
      ],
      cta: { seen: 33, clicked: 9 },
    },
  });
  const nums = data.getByRole("list", { name: "전날과 비교" });
  await expect(nums.getByRole("img", { name: "전날보다 7명 늘어 좋아졌어요" })).toHaveText("↑ 7명좋아졌어요");
  await expect(nums.getByRole("img", { name: "전날보다 9명 늘어 나빠졌어요" })).toHaveText("↑ 9명나빠졌어요");
  await expect(data.getByLabel("버튼을 누른 비율 25%")).toContainText("↓ 2%나빠졌어요");
});

test("분석 화면 · 모바일에서 큰 숫자 말풍선이 눈금을 가리지 않는다", async ({ page }) => {
  const data = await analysisOf(
    page,
    { dailyVisitors: [98000, 105000, 110000, 99000, 115000, 118000, 123456], reach: REACH },
    375,
  );
  const line = data.locator(".g-line");
  const bubble = line.locator(".g-line-days .on em");
  await expect(bubble).toHaveText("123,456명+5,456명");
  await expect(line.locator(".g-line-ticks")).toHaveText("15만명7.5만명0명");
  await bubble.scrollIntoViewIfNeeded();
  const box = (await bubble.boundingBox())!;
  const area = (await line.boundingBox())!;
  for (const tick of await line.locator(".g-line-ticks span").all()) {
    const t = (await tick.boundingBox())!;
    const apart =
      box.x + box.width <= t.x || t.x + t.width <= box.x || box.y + box.height <= t.y || t.y + t.height <= box.y;
    expect(apart).toBe(true);
  }
  // 말풍선이 그래프 밖으로 잘리지 않는다.
  expect(box.x).toBeGreaterThanOrEqual(area.x);
  expect(box.x + box.width).toBeLessThanOrEqual(area.x + area.width);
});

test("분석 화면 · 누른 사람이 본 사람보다 많은 기록은 보여주지 않는다", async ({ page }) => {
  await signIn(page, "kakao");
  await page.route("**/report", (route) =>
    route.fulfill(
      answer({
        reportId: "broken",
        asOf: "2026-12-29",
        dailyVisitors: [5, 9, 6],
        cta: { seen: 3, clicked: 5 },
      }),
    ),
  );
  await page.goto("http://127.0.0.1:3000/#make");
  await page.getByRole("button", { name: "분석", exact: true }).click();
  const data = page.getByLabel("미리보기", { exact: true });
  await expect(data.getByRole("heading", { level: 1 })).toHaveText("오늘 6명이 왔어요");
  await expect(data).not.toContainText(/눌렀|누르지|167%/);
  await expect(page.getByLabel("채팅", { exact: true })).not.toContainText("5명이 눌렀어요");
});

test("분석 화면 · 공개 전, 수집 중, 첫날을 구분한다", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const { chat, held, button } = await drafted(page);
  held.on = false;
  const data = page.getByLabel("미리보기", { exact: true }),
    title = data.getByRole("heading", { level: 1 }),
    facts = data.getByRole("list", { name: "페이지 반응" }).getByRole("listitem");
  // 앞 시험의 방문이 보이지 않게 한다. 서버에 분석이 없는 사이트는 오류 대신 공개하면 볼 수 있다고 알린다.
  await page.route("**/report", (route) => route.fulfill(answer({ detail: "no public page" }, 404)));
  await button("분석").click();
  await expect(data.getByText("공개하면 방문자를 볼 수 있어요")).toBeVisible();
  await expect(chat.getByText(/지금은 공개하지 않은 사이트예요/)).toBeVisible();
  await expect(page.locator(".notice")).toHaveCount(0);
  await button("사이트 공개하기").click();
  await expect(page.getByRole("heading", { name: "이대로 공개할까요?" })).toBeVisible();
  await button("더 고치기").click();

  await publish(page);
  await button("분석").click();
  await expect(title).toHaveText("방문 기록을 모으고 있어요수집 중");
  await expect(facts).toHaveText([
    "끝까지 본 사람모으고 있어요0명",
    "구간 감소 인원모으고 있어요0명",
  ]);
  await expect(data.getByRole("list", { name: "버튼 반응" }).getByRole("listitem")).toHaveText([
    "버튼을 누른 사람모으고 있어요0명",
  ]);
  await expect(data).toContainText(demo.a.spec.blocks[0].text);
  await expect(data).not.toContainText(/합성 데이터|개선 시안/);
  await expect(chat.getByText(/지금 방문 기록을 모으고 있어요/)).toBeVisible();
  // 할 일인 링크 복사가 맨 위에 오고, 방문자가 없으면 눈금 없이 날짜만 보여준다.
  await expect(data.getByRole("heading", { level: 2 })).toHaveText([
    demo.a.spec.blocks[0].text,
    "먼저 사이트를 알려보세요",
    "몇 명이 왔나요?",
    "아직 방문자가 없어요",
    "어디까지 봤나요?",
    "버튼은 몇 명이 눌렀나요?",
  ]);
  await expect(data.getByRole("list", { name: "최근 7일" }).getByRole("listitem")).toHaveCount(7);
  await expect(data.locator(".g-line")).toHaveCount(0);
  await expect(button("개선 시안 보기")).toHaveCount(0);
  await button("링크 복사").click();
  await expect(data.getByText(/링크를 복사했어요/)).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("site=founder-a");
  expect(await page.evaluate(() => navigator.clipboard.readText())).not.toContain("owner");
  // 예전 태그 스타일이 새어 들어오지 않는다.
  const font = (e: Element) => getComputedStyle(e).fontFamily;
  expect(await facts.first().locator("small").evaluate(font)).toBe(await facts.first().evaluate(font));

  // 첫 방문자가 오면 오늘 숫자만 보여주고 전날 비교와 개선 제안은 하지 않는다. 짧은 페이지라 멈춘 곳이 없다.
  await page.route("**/report", (route) =>
    route.fulfill(
      answer({
        reportId: "first",
        asOf: "2026-12-29",
        dailyVisitors: [0, 0, 0, 0, 0, 0, 6],
        cta: { seen: 6, clicked: 3 },
        reach: [
          { name: "제목", seen: 6 },
          { name: "수업 소개", seen: 6 },
        ],
      }),
    ),
  );
  await button("사이트").click();
  await button("분석").click();
  await expect(title).toHaveText("오늘 6명이 왔고, 3명이 버튼을 눌렀어요수집 중");
  await expect(data.locator(".g-line")).toBeVisible();
  // 짧은 페이지라 "어디까지 봤나요?" 장 없이 버튼 장만 보여준다.
  await expect(facts).toHaveCount(0);
  await expect(data.getByRole("img", { name: "버튼을 본 6명 중 3명이 눌렀어요" })).toBeVisible();
  // 첫날은 비교할 날이 없어 비율만 보여준다.
  await expect(data.getByLabel("버튼을 누른 비율 50%")).toHaveText("50%");
  await expect(data.getByText(/조금 더 모인 뒤에/)).toBeVisible();
  await expect(button("개선 시안 보기")).toHaveCount(0);

  // 글만 있는 페이지는 버튼을 말하지 않는다. 이름이 길어도 옆으로 넘치지 않는다.
  const long = "아주 길어서 한 줄에 다 들어가지 않는 우리 가게 소개 문장";
  await page.route("**/report", (route) =>
    route.fulfill(
      answer({
        reportId: "text",
        asOf: "2026-12-29",
        dailyVisitors: [3, 8, 10],
        reach: [
          { name: long, seen: 10 },
          { name: "끝", seen: 4 },
        ],
      }),
    ),
  );
  await button("사이트").click();
  await button("분석").click();
  await expect(title).toHaveText("오늘 10명이 왔고, 4명이 끝까지 봤어요");
  await expect(data.getByText(long + " 다음에 가장 많이 줄었어요")).toBeVisible();
  const cols = data.getByRole("list", { name: "구간별로 본 사람" }).getByRole("listitem");
  await expect(cols).toHaveText(["다음 −6명10명" + long, "4명끝"]);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.evaluate(() => (location.hash = "view"));
  await expect(cols.last()).toBeVisible();
  for (const card of await cols.all())
    expect(await card.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375);

  // 줄어든 사람이 전날보다 줄면 좋아진 것이라 파랑으로 보여준다.
  // 방문자가 없던 날은 구간이 줄었다고 말하지 않는다.
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.evaluate(() => (location.hash = "make"));
  await page.route("**/report", (route) =>
    route.fulfill(
      answer({
        reportId: "better",
        asOf: "2026-12-29",
        dailyVisitors: [3, 8, 0],
        reach: [
          { name: "제목", seen: 0 },
          { name: "끝", seen: 0 },
        ],
        before: {
          reach: [
            { name: "제목", seen: 8 },
            { name: "끝", seen: 2 },
          ],
        },
      }),
    ),
  );
  await button("사이트").click();
  await button("분석").click();
  await expect(data.getByText("이날은 이 페이지를 본 기록이 없어요")).toBeVisible();
  await expect(data).not.toContainText("다음에 가장 많이 줄었어요");
  await button("어제").click();
  await expect(data.getByText("제목 다음에 가장 많이 줄었어요")).toBeVisible();
  await page.route("**/report", (route) =>
    route.fulfill(
      answer({
        reportId: "better",
        asOf: "2026-12-29",
        dailyVisitors: [3, 8, 10],
        reach: [
          { name: "제목", seen: 10 },
          { name: "끝", seen: 7 },
        ],
        before: {
          reach: [
            { name: "제목", seen: 8 },
            { name: "끝", seen: 2 },
          ],
        },
      }),
    ),
  );
  await button("사이트").click();
  await button("분석").click();
  const numbers = data.getByRole("list", { name: "전날과 비교" }).getByRole("listitem");
  await expect(numbers).toHaveText(["끝까지 본 사람전날 2명7명↑ 5명좋아졌어요", "제목 다음에 줄어든 사람전날 6명3명↓ 3명좋아졌어요"]);
  await expect(numbers.last().locator("em")).toHaveClass("g-good");
});

// 공개 API가 방문 기록을 켠 사이트라고 답한 것처럼 바꾼다.
// 새로고침으로 끊긴 요청의 응답을 읽다 실패하지 않게 실제 답을 미리 한 번 받아 둔다.
const collecting = async (page: Page, collect = true) => {
  const res = await page.request.get("http://127.0.0.1:8001/sites/founder-b");
  const json = { ...(await res.json()), collect };
  await page.route("**/sites/founder-b", (route) =>
    route.fulfill({ json, headers: { "access-control-allow-origin": "*" } }),
  );
};

test("방문 기록 · 공개 API가 켜졌다고 알리지 않으면 보내지 않는다", async ({ page }) => {
  await collecting(page, false);
  const sent: string[] = [];
  page.on("request", (r) => r.url().endsWith("/events") && sent.push(r.url()));
  await page.goto("http://127.0.0.1:3001/?site=founder-b");
  await page.getByRole("button", { name: /수강 신청/ }).click();
  await expect(page.getByText("지금은 온라인 신청을 받지 않고 있어요.")).toBeVisible();
  await expect(page.getByText(/방문 기록/)).toHaveCount(0);
  expect(sent).toEqual([]);
});

test("방문 기록 · 묻지 않고 방문, 본 부분, 누른 버튼만 보낸다", async ({ page }) => {
  await collecting(page);
  type Sent = { eventId: string; visitorId: string; releaseId: string; type: string; blockId?: string };
  let sent: Sent[] = [];
  await page.route("**/sites/founder-b/events", (route) => {
    if (route.request().method() === "POST") sent.push(route.request().postDataJSON());
    // 저장에 실패해도 페이지는 그대로 동작해야 한다.
    return route.abort();
  });
  const names = () => sent.map((e) => [e.type, e.blockId].filter(Boolean).join(":"));
  await page.clock.install({ time: new Date("2026-12-29T10:00:00+09:00") });
  await page.setViewportSize({ width: 375, height: 420 });
  await page.goto("http://127.0.0.1:3001/?site=founder-b");
  const form = page.getByRole("button", { name: /수강 신청/ });

  // 화면에 나타난 부분만 보낸다.
  await expect.poll(names).toContain("visit");
  await expect(page.getByText(/방문 기록/)).toHaveCount(0);
  await page.clock.runFor(500);
  expect(names()).not.toContain("seen:form");
  await form.scrollIntoViewIfNeeded();
  await expect.poll(names).toContain("seen:form");
  // 여러 번 눌러도 한 번만 보낸다.
  await form.click();
  await form.click();
  await expect(page.getByText("지금은 온라인 신청을 받지 않고 있어요.")).toBeVisible();
  await expect.poll(names).toContain("click:form");
  expect(new Set(names()).size).toBe(sent.length);
  expect(new Set(sent.map((e) => e.eventId)).size).toBe(sent.length);
  expect(new Set(sent.map((e) => e.releaseId)).size).toBe(1);
  expect(Object.keys(sent[0]).sort()).toEqual(["eventId", "releaseId", "type", "visitorId"]);

  // 같은 날 다시 오면 같은 방문자, 다음 날에는 새 방문자다.
  const [{ visitorId }] = sent;
  sent = [];
  await page.reload();
  await expect.poll(names).toContain("visit");
  expect(sent[0].visitorId).toBe(visitorId);
  // 자정 전에 끝까지 본 탭에서 자정 뒤에 스크롤만 해도 새 번호로 새날의 방문부터 보낸다. 새로고침해도 그 번호를 쓴다.
  const blocks = page.locator("[data-block]");
  for (const block of await blocks.all()) {
    await block.scrollIntoViewIfNeeded();
    await expect.poll(names).toContain("seen:" + (await block.getAttribute("data-block")));
  }
  // 화면 높이에 따라 새로 절반 이상 보이는 부분이 없을 수도 있다.
  await page.setViewportSize({ width: 375, height: 540 });
  await page.evaluate(() => scrollTo(0, document.body.scrollHeight));
  await page.clock.runFor(500);
  sent = [];
  await page.clock.setFixedTime(new Date("2026-12-30T00:10:00+09:00"));
  await page.evaluate(() => scrollTo(0, 0));
  await expect.poll(names).toContain("visit");
  await form.click();
  await expect.poll(names).toContain("click:form");
  expect(names()[0]).toBe("visit");
  const [{ visitorId: next }] = sent;
  expect(next).not.toBe(visitorId);
  await page.reload();
  await expect.poll(() => names().filter((n) => n === "visit").length).toBe(2);
  expect(new Set(sent.map((e) => e.visitorId))).toEqual(new Set([next]));
});

test("방문 기록 · 사이트 보기로 연 창업자는 세지 않는다", async ({ page }) => {
  await collecting(page);
  const sent: string[] = [];
  page.on("request", (r) => r.url().endsWith("/events") && sent.push(r.url()));
  const form = page.getByRole("button", { name: /수강 신청/ });
  // 표시는 주소에서 바로 지워지고, 그 뒤에 주소로 다시 와도 창업자로 본다.
  await page.goto("http://127.0.0.1:3001/?site=founder-b&owner=1");
  for (let i = 0; i < 2; i++) {
    await form.click();
    await expect(page.getByText("지금은 온라인 신청을 받지 않고 있어요.")).toBeVisible();
    await expect(page).toHaveURL("http://127.0.0.1:3001/?site=founder-b");
    await expect(page.getByText(/방문 기록/)).toHaveCount(0);
    await page.reload();
  }
  expect(sent).toEqual([]);
  // 같은 사이트라도 창업자 브라우저가 아니면 센다.
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await expect.poll(() => sent.length).toBeGreaterThan(0);
});

test("방문 기록 모으기 · 공개할 때 켜고 끄고 분석에서 바꾼다", async ({ page }) => {
  const { chat, held, button } = await drafted(page);
  held.on = false;
  await page.unroute(HISTORY);
  // 앞 시험의 방문이 보이지 않게 한다.
  await page.route("**/report", (route) => route.fulfill(answer({ detail: "no public page" }, 404)));
  const data = page.getByLabel("미리보기", { exact: true }),
    toggle = page.getByRole("switch", { name: "방문 기록 모으기" });
  await button("공개하기").first().click();
  await expect(toggle).toBeChecked();
  // 끈 것이 저장되기 전에는 공개할 수 없다.
  let save = () => {};
  const stored = new Promise<void>((done) => (save = done));
  await page.route("**/collect", (route) => stored.then(() => route.continue()));
  await toggle.uncheck();
  await data.getByLabel("내용을 모두 확인했어요").check();
  await expect(data.getByRole("button", { name: "공개하기", exact: true })).toBeDisabled();
  save();
  await expect(data.getByRole("button", { name: "공개하기", exact: true })).toBeEnabled();
  await page.unroute("**/collect");
  await toggle.check();
  // 기존 체크박스 스타일에 덮이지 않는다.
  expect(await toggle.boundingBox()).toMatchObject({ width: 48, height: 28 });
  await toggle.uncheck();
  await button("더 고치기").click();

  await publish(page);
  await button("분석").click();
  await expect(data.getByText("방문 기록을 모으고 있지 않아요")).toBeVisible();
  await expect(chat.getByText(/지금은 방문 기록을 모으고 있지 않아요/)).toBeVisible();
  // 새로고침해도 꺼 둔 것을 기억한다.
  await page.reload();
  await expect(button("공개 내리기")).toBeEnabled();
  await button("분석").click();
  await button("방문 기록 모으기").click();
  await expect(data.getByRole("heading", { level: 1 })).toContainText("방문 기록을 모으고 있어요");
  // 창업자가 여는 주소에만 표시가 붙는다.
  await expect(page.getByRole("banner").getByRole("link", { name: "사이트 보기" })).toHaveAttribute("href", /[?&]owner=1/);
  // 모은 기록이 없을 때는 그만 모으기를 보여주지 않고, 첫 방문자가 온 뒤부터 보여준다.
  await expect(button("방문 기록 그만 모으기")).toHaveCount(0);
  await page.route("**/report", (route) =>
    route.fulfill(
      answer({ reportId: "first", asOf: "2026-12-29", dailyVisitors: [0, 0, 0, 0, 0, 0, 1] }),
    ),
  );
  await button("사이트").click();
  await button("분석").click();
  await button("방문 기록 그만 모으기").click();
  await expect(data.getByText("방문 기록을 모으고 있지 않아요")).toBeVisible();
  // 저장된 뒤 응답만 끊기면 알리고 서버의 지금 값을 보여준다.
  const changing = "방문 기록 설정을 바꾸는 중에 문제가 생겼어요.\n지금 설정을 확인해 주세요.";
  await page.route("**/collect", async (route) => {
    if (route.request().method() === "GET") return route.continue();
    await route.fetch();
    await route.abort();
  });
  await button("방문 기록 모으기").click();
  await expect(page.locator(".notice")).toHaveText(changing);
  await expect(button("방문 기록 그만 모으기")).toBeVisible();
  await page.unroute("**/collect");
  await button("방문 기록 그만 모으기").click();
  await expect(data.getByText("방문 기록을 모으고 있지 않아요")).toBeVisible();
  // 저장하지 못하면 되돌리고 알린다.
  await page.route("**/collect", (route) => route.abort());
  await button("방문 기록 모으기").click();
  await expect(data.getByText("방문 기록을 모으고 있지 않아요")).toBeVisible();
  await expect(page.locator(".notice")).toHaveText(changing);
  await page.unroute("**/collect");
  // 서버에 저장되므로 다음 시험을 위해 다시 켠다.
  await button("방문 기록 모으기").click();
  await expect(button("방문 기록 그만 모으기")).toBeVisible();
  // 끈 답이 끊기기 전에 다시 켜도 마지막에 고른 값이 남는다.
  let cut = () => {},
    posts = 0;
  const waiting = new Promise<void>((done) => (cut = done));
  await page.route("**/collect", async (route) => {
    if (route.request().method() === "GET" || ++posts > 1) return route.continue();
    await route.fetch();
    await waiting;
    await route.abort();
  });
  await button("방문 기록 그만 모으기").click();
  await button("방문 기록 모으기").click();
  const again = page.waitForResponse(
    (r) => r.url().endsWith("/collect") && r.request().method() === "POST" && r.ok(),
  );
  cut();
  expect(await (await again).json()).toEqual({ collect: true });
  await page.waitForTimeout(300);
  await expect(button("방문 기록 그만 모으기")).toBeVisible();
  // 설정을 불러오지 못하면 영어 오류 대신 할 일을 알려준다.
  await page.unroute("**/collect");
  await page.route("**/collect", (route) => route.abort());
  await page.reload();
  await expect(page.locator(".notice")).toHaveText(
    "방문 기록 설정을 불러오지 못했어요.\n새로고침해 주세요.",
  );
});

test("방문 기록 · 창업자 A의 방문과 클릭이 A의 분석에 사람 수로 나온다", async ({ page, browser }) => {
  const { held, button } = await drafted(page);
  held.on = false;
  await publish(page);
  const visitor = await browser.newPage();
  const count = async () => {
    const res = await page.request.get("http://127.0.0.1:8000/v1/sites/founder-a/report", {
      headers: { Authorization: "Bearer dev-a" },
    });
    const { dailyVisitors, cta } = await res.json();
    return [dailyVisitors.at(-1), cta.clicked];
  };
  // 같은 사람이 새로고침하고 다시 눌러도 한 명이다.
  const before = await count();
  for (let i = 0; i < 2; i++) {
    await visitor.goto("http://127.0.0.1:3001/?site=founder-a");
    await visitor.getByRole("button", { name: demo.a.spec.blocks[1].text }).click();
    await expect.poll(count).toEqual([before[0] + 1, before[1] + 1]);
  }
  await visitor.close();
  await button("분석").click();
  const data = page.getByLabel("미리보기", { exact: true });
  await expect(data.getByRole("heading", { level: 1 })).toContainText(`${before[1] + 1}명이 버튼을 눌렀어요`);
  // 실제 기록에는 아직 시안이 없어 권하지 않는다.
  await expect(data).not.toContainText(/개선 시안|개선 제안/);
});

// 실제 응답과 같은 notes/questions를 넣어 안내 펼치기와 답변 반영 화면을 확인한다.
async function asked(page: Page) {
  let made = "";
  await page.route(POLL, async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    made ||= body.jobId;
    if (body.status !== "succeeded" || body.jobId !== made)
      return route.fulfill({ response: res });
    await route.fulfill({
      response: res,
      json: {
        ...body,
        notes: [
          { id: "n1", title: "사진 2장을 바꿔 주세요", detail: "예비 사진이에요.", required: true },
          { id: "n2", title: "예시로 채운 곳", detail: "후기예요. 바꿔 주세요.", required: false },
        ],
        questions: [
          { id: "q0", label: "사진", text: "사진이 있나요?", type: "photo" },
          { id: "q1", label: "순서", text: "무엇을 배우나요?", example: "변수", type: "text" },
          { id: "q2", label: "후기", text: "후기가 있나요?", type: "text" },
        ],
      },
    });
  });
  await signIn(page);
  const chat = await make(page);
  await expect(chat.getByText("사진 2장을 바꿔 주세요")).toBeVisible();
  return {
    chat,
    button: (name: string) => page.getByRole("button", { name, exact: true }),
    async reply(label: string, text: string) {
      const input = page.getByLabel(label + " 답", { exact: true });
      await input.fill(text);
      await input.press("Enter");
    },
  };
}

test("질문 · 하나씩 답하고 모아서 한 번에 넣는다", async ({ page }) => {
  const { chat, button, reply } = await asked(page);
  // 꼭 바꿀 것만 보이고 나머지는 눌러야 보인다.
  await expect(chat.getByText("예시로 채운 곳")).toHaveCount(0);
  await button("확인할 점 1개 더 보기").click();
  await expect(chat.getByText("예시로 채운 곳")).toBeVisible();

  // 사진을 받는 API가 없어 사진은 묻지 않는다.
  await expect(chat.getByText("1/2")).toBeVisible();
  await expect(chat.getByText("사진이 있나요?")).toHaveCount(0);
  await expect(chat.getByText("후기가 있나요?")).toHaveCount(0);
  const edits: string[] = [];
  page.on("request", (r) => {
    if (EDITS.test(r.url()) && r.method() === "POST") edits.push(r.postDataJSON().request);
  });
  await reply("순서", "변수와 조건문");
  await expect(chat.getByText("2/2")).toBeVisible();
  await button("이전").click();
  await expect(page.getByLabel("순서 답", { exact: true })).toHaveValue("변수와 조건문");
  await button("다음").click();
  // 답이 길어도 고치기 버튼은 카드 안에 있다.
  const review = "이지은, 5점: " + "처음인데도 끝까지 만들 수 있었어요. ".repeat(4).trim();
  await reply("후기", review);
  const card = (await page.locator(".g-ask").boundingBox())!;
  const fix = (await button("후기 답 고치기").boundingBox())!;
  expect(fix.x + fix.width).toBeLessThanOrEqual(card.x + card.width);
  await button("순서 답 고치기").click();
  await reply("순서", "반복문");
  expect(edits).toEqual([]);

  // 실패하면 답을 그대로 두고 다시 보낼 수 있다.
  await page.route(EDITS, (route) => route.fulfill(answer({}, 503)), { times: 1 });
  await button("페이지에 넣기").click();
  await expect(chat.getByText(/고치지 못했어요/)).toBeVisible();
  await button("페이지에 넣기").click();
  await expect(chat.getByText("답한 내용 2개를 넣었어요.")).toBeVisible();
  expect(edits.at(-1)).toBe(
    "아래 답한 내용을 페이지에 넣어줘.\n- 순서: 반복문\n- 후기: " + review,
  );
  await expect(button("페이지에 넣기")).toHaveCount(0);
  await expect(page.getByLabel("바꾸고 싶은 점")).toHaveValue("");
});

test("질문 · 나중에 하기로 하고 고칠 점을 보낸 뒤 이어서 답한다", async ({ page }) => {
  const { chat, button, reply } = await asked(page);
  // 요소를 고르면 답이 아니라 그 요소를 고치는 요청이 된다.
  await page.locator('[data-block="title"]').click();
  await expect(page.getByRole("list", { name: "요청할 부분" })).toHaveText("제목");
  await page.keyboard.press("Escape");
  await reply("순서", "변수");
  await button("나중에 할게요").click();
  await expect(chat.getByText("답하지 않아도 괜찮아요.")).toBeVisible();
  const ask = page.getByLabel("바꾸고 싶은 점");
  const request = page.waitForRequest(EDITS);
  await ask.fill("새 제목");
  await ask.press("Enter");
  expect((await request).postDataJSON().request).toBe("새 제목");
  await expect(chat.getByText("페이지를 바꿨어요.")).toBeVisible();
  await button("질문에 이어서 답하기").click();
  await expect(chat.getByText("2/2")).toBeVisible();
  await button("건너뛰기").click();
  await expect(chat.getByText("답한 내용을 페이지에 넣을까요?")).toBeVisible();
  await expect(chat.getByRole("button", { name: /답 고치기$/ })).toHaveCount(1);
});

test("질문 · 답을 쓰다가 공개 확인 화면을 열어도 답으로 이어진다", async ({ page }) => {
  const { chat, button, reply } = await asked(page);
  const input = page.getByLabel("순서 답", { exact: true });
  await input.fill("변수와 조건문");
  await button("공개하기").click();
  await expect(page.getByRole("heading", { name: "이대로 공개할까요?" })).toBeVisible();
  await expect(input).toHaveValue("변수와 조건문");
  await input.press("Enter");
  await expect(chat.getByText("2/2")).toBeVisible();
  await reply("후기", "아직 없어요");
  await button("페이지에 넣기").click();
  await expect(chat.getByText("답한 내용 2개를 넣었어요.")).toBeVisible();
});

test("질문 · 후기 칩은 바로 보내지 않고 실제 후기를 먼저 묻는다", async ({ page }) => {
  await signIn(page);
  const chat = await make(page);
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  const edits: string[] = [];
  page.on("request", (r) => {
    if (EDITS.test(r.url()) && r.method() === "POST") edits.push(r.postDataJSON().request);
  });
  // 후기 없이 여러 번 눌러도 수정 작업이 생기지 않는다(#84).
  await button("고객 후기를 추가해줘").click();
  await expect(chat.getByText("실제로 받은 후기가 있나요?")).toBeVisible();
  await button("건너뛰기").click();
  await expect(chat.getByText("답하지 않아도 괜찮아요.")).toBeVisible();
  await button("질문에 이어서 답하기").click();
  await expect(chat.getByText("실제로 받은 후기가 있나요?")).toBeVisible();
  expect(edits).toEqual([]);

  const input = page.getByLabel("후기 답", { exact: true });
  await input.fill("이지은, 5점: 처음인데도 쉽게 따라 했어요");
  await input.press("Enter");
  await button("페이지에 넣기").click();
  await expect(chat.getByText("답한 내용 1개를 넣었어요.")).toBeVisible();
  expect(edits).toEqual([
    "아래 답한 내용을 페이지에 넣어줘.\n- 후기: 이지은, 5점: 처음인데도 쉽게 따라 했어요",
  ]);
  // 다른 칩은 지금처럼 바로 보낸다.
  const request = page.waitForRequest(EDITS);
  await button("배너 문구를 바꿔줘").click();
  expect((await request).postDataJSON().request).toBe("배너 문구를 바꿔줘");
});

test("질문 · 요소를 고른 채 후기 칩을 눌러도 후기는 고른 요소가 아니라 답으로 들어간다", async ({ page }) => {
  const { chat, held, title, about, button } = await drafted(page);
  held.on = false;
  const edits: { request: string; selected?: string }[] = [];
  page.on("request", (r) => {
    if (EDITS.test(r.url()) && r.method() === "POST") edits.push(r.postDataJSON());
  });
  await title.click();
  await expect(about).toHaveText("제목");
  // 칩을 누르면 고른 것을 풀고 후기를 묻는다. 입력창에 쓴 글은 후기 답이 된다.
  await button("고객 후기를 추가해줘").click();
  await expect(chat.getByText("실제로 받은 후기가 있나요?")).toBeVisible();
  await expect(about).not.toContainText("제목");
  // 답하는 동안 입력창은 후기 답을 받는다. 고른 요소가 남아 있으면 '바꾸고 싶은 점'으로 남아 수정 요청이 된다.
  const input = page.getByLabel("후기 답", { exact: true });
  await input.fill("이지은, 5점: 처음인데도 쉽게 따라 했어요");
  await input.press("Enter");
  expect(edits).toEqual([]);
  await button("페이지에 넣기").click();
  await expect(chat.getByText("답한 내용 1개를 넣었어요.")).toBeVisible();
  expect(edits).toHaveLength(1);
  expect(edits[0].request).toBe(
    "아래 답한 내용을 페이지에 넣어줘.\n- 후기: 이지은, 5점: 처음인데도 쉽게 따라 했어요",
  );
  // 고른 요소의 수정이 아니라 답으로 보낸다.
  expect(edits[0].selected).toBeUndefined();
});

test("대화 찾기 · 긴 대화에서 예전 요청으로 돌아간다", async ({ page }) => {
  const { chat, held, send } = await drafted(page);
  held.on = false;
  const rail = page.getByRole("button", { name: "대화 찾기" });
  const list = page.getByRole("group", { name: "대화 목록" });
  const now = () => rail.locator("i").evaluateAll((x) => x.findIndex((i) => i.classList.contains("now")));
  async function ask(text: string) {
    const count = await chat.getByText("페이지를 바꿨어요.").count();
    await send(text);
    await expect(chat.getByText("페이지를 바꿨어요.")).toHaveCount(count + 1);
  }
  // 스크롤이 없으면 줄도 없다.
  await page.setViewportSize({ width: 1200, height: 1600 });
  await ask("둘째 제목");
  await expect(rail).toHaveCount(0);
  await page.setViewportSize({ width: 1200, height: 560 });
  await ask("셋째 제목");
  await expect(rail.locator("i")).toHaveCount(3);
  await expect.poll(now).toBe(2);

  // 올리면 열리고 벗어나면 닫힌다.
  await rail.hover();
  await expect(list.getByRole("button")).toHaveCount(3);
  await expect(list.getByRole("button", { name: /^둘째 제목/ })).toContainText("페이지를 바꿨어요.");
  await page.mouse.move(900, 300);
  await expect(list).toHaveCount(0);

  await rail.hover();
  await list.getByRole("button", { name: /^둘째 제목/ }).click();
  await expect(list).toHaveCount(0);
  await expect.poll(now).toBe(1);
  await expect(chat.locator(".g-me").nth(1)).toBeInViewport({ ratio: 1 });

  // 키보드로 열고 고르고 닫는다.
  await page.mouse.move(900, 300);
  await rail.focus();
  await page.keyboard.press("Enter");
  await expect(list.getByRole("button", { name: /^둘째 제목/ })).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("Enter");
  await expect.poll(now).toBe(0);
  await expect(rail).toBeFocused();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Escape");
  await expect(list).toHaveCount(0);
});

// 서버에 초안을 저장해 탭을 닫거나 다른 탭에서 열어도 이어 쓴다(#97).
// 같은 계정의 새 탭은 로그인은 같고 탭에 남는 값은 비어 있다.
async function savedDraft(page: Page) {
  await realDraft(page);
  const here = await drafted(page);
  await page.unroute(POLL);
  const saves: { status: number; body: { version: number } }[] = [];
  page.on("response", async (r) => {
    if (DRAFT.test(r.url()) && r.request().method() === "POST")
      saves.push({ status: r.status(), body: r.request().postDataJSON() });
  });
  // 편집을 마치고 1초 뒤에 저장된 것을 기다린다. 앞선 저장과 헷갈릴 수 있으면 제목까지 본다.
  const saved = (text = "") =>
    page.waitForResponse(
      (r) =>
        DRAFT.test(r.url()) &&
        r.request().method() === "POST" &&
        r.ok() &&
        (r.request().postData() ?? "").includes(text),
    );
  async function open({ legacy = false } = {}) {
    const other = await page.context().newPage();
    if (legacy) {
      await other.route(DRAFT, async (route) => {
        if (route.request().method() !== "GET") return route.continue();
        const response = await route.fetch();
        const draft = await response.json();
        delete draft.baseRelease;
        await route.fulfill({ response, json: draft });
      });
    }
    await other.route(HISTORY, (route) =>
      route.request().method() === "GET" ? route.fulfill(answer([])) : route.fallback(),
    );
    await other.goto("http://127.0.0.1:3000/#make");
    return other;
  }
  return { ...here, saves, saved, open };
}

test("초안 저장 · 편집하고 1초 뒤 저장해 새 탭에서도 이어 쓴다", async ({ page }) => {
  const { retitle, saved, saves, open } = await savedDraft(page);
  const done = saved();
  await retitle("저장한 제목");
  await retitle("저장한 제목 둘");
  await done;
  // 연달아 고쳐도 마지막 내용을 한 번만 보낸다.
  expect(saves).toHaveLength(1);
  const other = await open();
  await expect(other.locator('[data-block="title"]')).toContainText("저장한 제목 둘");
  await expect(other.getByRole("region", { name: "채팅" }).getByText("첫 화면이 완성됐어요")).toBeVisible();
  // 새 탭에서 이어 고친 것도 저장되고 공개할 수 있다.
  const title = other.locator('[data-block="title"]');
  await title.dblclick();
  await other.getByLabel("제목", { exact: true }).fill("새 탭에서 고친 제목");
  await other.keyboard.press("Enter");
  await other.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok());
  await publish(other);
  await other.goto("http://127.0.0.1:3001/?site=founder-a");
  await expect(other.getByText("새 탭에서 고친 제목")).toBeVisible();
});

test("초안 저장 · 탭을 닫은 사이에 끝난 생성 결과를 다시 연다", async ({ page }) => {
  await realDraft(page);
  await signIn(page);
  // 앞 시험의 초안이 열려 있으면 탭에 그 작업 번호가 남아 있다. 새로 보낸 작업의 번호를 응답에서 읽는다.
  const started = page.waitForResponse(
    (r) => /\/generations$/.test(r.url()) && r.request().method() === "POST",
  );
  await make(page);
  const accepted = await started;
  expect(accepted.status()).toBe(202);
  const made = (await accepted.json()).jobId;
  expect(made).toBeTruthy();
  const context = page.context();
  await page.close();
  // 빈 DB에서는 생성 중에 연 탭에 아직 제목이 없다. 닫아 둔 동안 서버가 이 작업을 저장할 때까지 기다린다.
  await expect
    .poll(
      async () => {
        const draft = await context.request.get("http://127.0.0.1:8000/v1/sites/founder-a/draft");
        if (draft.status() === 404) return null;
        expect(draft.status()).toBe(200);
        return (await draft.json()).jobId;
      },
      { timeout: 20_000, intervals: [1000] },
    )
    .toBe(made);
  const other = await context.newPage();
  await other.route(HISTORY, (route) =>
    route.request().method() === "GET" ? route.fulfill(answer([])) : route.fallback(),
  );
  await other.goto("http://127.0.0.1:3000/#make");
  await expect(other.locator('[data-block="title"]')).toBeVisible();
  await expect.poll(() => job(other)).toBe(made);
  await expect(other.locator('[data-block="title"]')).toContainText(demo.a.spec.blocks[0].text);
});

// 사용자가 탭을 닫는 것처럼 닫고, 브라우저의 확인 창을 돌려준다.
async function closeAsked(tab: Page) {
  const dialog = tab.waitForEvent("dialog");
  await tab.close({ runBeforeUnload: true });
  const asked = await dialog;
  expect(asked.type()).toBe("beforeunload");
  return asked;
}
// 탭에서 뜬 확인 창을 모은다. 창이 떠도 시험이 멈추지 않게 받아들인다.
function dialogs(tab: Page) {
  const asked: string[] = [];
  tab.on("dialog", (d) => {
    asked.push(d.type());
    return d.accept();
  });
  return asked;
}

test("초안 저장 · 고친 직후 닫으면 묻고 바로 저장한다", async ({ page }) => {
  const { retitle, saved, open, title } = await savedDraft(page);
  let release = () => {};
  const held = new Promise<void>((done) => (release = done));
  await page.route(DRAFT, async (route) => {
    if (route.request().method() === "POST") await held;
    await route.continue();
  });
  const done = saved("닫기 직전에 고친 제목");
  await retitle("닫기 직전에 고친 제목");
  await (await closeAsked(page)).dismiss();
  await expect(title).toContainText("닫기 직전에 고친 제목");
  release();
  // 저장이 끝난 것을 탭이 안 뒤에는 묻지 않는다.
  const { version } = await (await done).json();
  await expect
    .poll(() => page.evaluate(() => sessionStorage.getItem("grigo-version")))
    .toBe(String(version));
  const asked = dialogs(page);
  const closed = page.waitForEvent("close");
  await page.close({ runBeforeUnload: true });
  await closed;
  expect(asked).toEqual([]);
  const other = await open();
  await expect(other.locator('[data-block="title"]')).toContainText("닫기 직전에 고친 제목");
});

test("초안 저장 · 닫으면서 다른 탭의 저장을 덮어쓰지 않는다", async ({ page }) => {
  const { retitle, saved, open } = await savedDraft(page);
  const done = saved();
  await retitle("이 탭의 제목");
  await done;
  const other = await open();
  const otherTitle = other.locator('[data-block="title"]');
  await otherTitle.dblclick();
  await other.getByLabel("제목", { exact: true }).fill("다른 탭의 제목");
  await other.keyboard.press("Enter");
  await other.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok());

  await retitle("닫으면서 보내는 제목");
  const asked = await closeAsked(page);
  const closed = page.waitForEvent("close");
  await asked.accept();
  await closed;
  // 닫으면서 보낸 저장이 서버에 닿을 시간을 준다.
  await other.waitForTimeout(1000);
  const fresh = await open();
  await expect(fresh.locator('[data-block="title"]')).toContainText("다른 탭의 제목");
});

test("초안 저장 · 저장이 계속 실패하면 닫을 때 묻는다", async ({ page }) => {
  const { retitle, title } = await savedDraft(page);
  await page.route(DRAFT, (route) =>
    route.request().method() === "POST" ? route.fulfill(answer({ detail: "down" }, 503)) : route.fallback(),
  );
  await retitle("저장하지 못한 제목");
  await expect(page.getByRole("status").filter({ hasText: "저장하지 못했어요." })).toBeVisible({ timeout: 10_000 });
  await (await closeAsked(page)).dismiss();
  await expect(title).toContainText("저장하지 못한 제목");
});

// 응답 헤더만 보고 새로고침하면 응답 본문을 수집하던 signIn이 작업 번호를 놓칠 수 있다.
// Studio가 이어서 고칠 번호를 기록한 뒤 새로고침하고, 실제 작업은 afterEach에서 끝까지 기다린다.
async function startEditBeforeReload(page: Page, send: (text: string) => Promise<void>) {
  const sent = page.waitForResponse((r) => EDITS.test(r.url()) && r.request().method() === "POST");
  await send("더 짧은 제목");
  const response = await sent;
  expect(response.status()).toBe(202);
  const { jobId } = await response.json();
  expect(jobId).toBeTruthy();
  started.push(Promise.resolve(jobId));
  await expect.poll(() => page.evaluate(() =>
    JSON.parse(sessionStorage.getItem("grigo-edit") || "null")?.job,
  )).toBe(jobId);
}

test("초안 저장 · 새로고침한 뒤에도 저장이 다시 실패하면 닫을 때 묻는다", async ({ page }) => {
  const { retitle, send, ask, title } = await savedDraft(page);
  await page.route(DRAFT, (route) =>
    route.request().method() === "POST" ? route.fulfill(answer({ detail: "down" }, 503)) : route.fallback(),
  );
  let status = "running";
  await page.route(POLL, (route) =>
    route.fulfill(answer({ jobId: "held", status, errorCode: "GENERATION_FAILED" })),
  );
  await retitle("저장하지 못한 제목");
  await startEditBeforeReload(page, send);
  // 고치는 중에 새로고침하면 고치기 전 초안을 되살린다. 수정이 실패하면 그 초안을 그대로 다시 저장한다.
  await page.reload();
  await expect(page.getByRole("button", { name: "고치기 멈추기" })).toBeVisible();
  status = "failed";
  await expect(page.getByRole("status").filter({ hasText: "저장하지 못했어요." })).toBeVisible({ timeout: 10_000 });
  // 브라우저는 누른 적이 있는 페이지에서만 확인 창을 띄운다.
  await ask.click();
  await (await closeAsked(page)).dismiss();
  await expect(title).toContainText("저장하지 못한 제목");
});

test("초안 저장 · AI가 고치는 중에 새로고침하면 묻지 않는다", async ({ page }) => {
  const { retitle, saved, send, ask } = await savedDraft(page);
  await page.route(POLL, (route) => route.fulfill(answer({ jobId: "held", status: "running" })));
  const done = saved();
  await retitle("고치기 전 제목");
  await done;
  await startEditBeforeReload(page, send);
  const asked = dialogs(page);
  await page.reload();
  await expect(page.getByRole("button", { name: "고치기 멈추기" })).toBeVisible();
  // 브라우저는 누른 적이 있는 페이지에서만 확인 창을 띄운다.
  await ask.click();
  const closed = page.waitForEvent("close");
  await page.close({ runBeforeUnload: true });
  await closed;
  expect(asked).toEqual([]);
});

test("초안 저장 · 글을 쓰던 중에 닫아도 묻는다", async ({ page }) => {
  const { saved, title } = await savedDraft(page);
  const done = saved("쓰던 제목");
  await title.dblclick();
  await page.getByLabel("제목", { exact: true }).fill("쓰던 제목");
  await (await closeAsked(page)).dismiss();
  await expect(title).toContainText("쓰던 제목");
  await done;
});

// 휴대폰에서 다른 앱으로 넘어간 것처럼 화면만 가린다. 입력칸의 포커스는 그대로 남는다.
// 가려진 뒤에는 타이머가 멈출 수 있어, 1초 뒤의 자동 저장에 기대지 않는지 본다.
const hideScreen = (page: Page) =>
  page.evaluate(() => {
    const later = window.setTimeout;
    window.setTimeout = ((run: TimerHandler, ms?: number, ...rest: unknown[]) =>
      ms === 1000 ? 0 : later(run, ms, ...rest)) as typeof window.setTimeout;
    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });

test("초안 저장 · 글을 쓰던 중에 화면이 가려지면 쓰던 글까지 저장한다", async ({ page }) => {
  const { saved, title, open } = await savedDraft(page);
  await title.dblclick();
  const field = page.getByLabel("제목", { exact: true });
  await field.fill("쓰던 제목");
  await expect(field).toBeFocused();
  const done = saved("쓰던 제목");
  await hideScreen(page);
  await done;
  await expect(title).toContainText("쓰던 제목");
  const other = await open();
  await expect(other.locator('[data-block="title"]')).toContainText("쓰던 제목");
});

test("초안 저장 · 섹션 글을 쓰던 중에 화면이 가려지면 쓰던 글까지 저장한다", async ({ page }) => {
  await signIn(page);
  // 섹션 화면 코드는 비공개라 시험에 없다. 글을 마치는 방식만 같은 작은 화면으로 대신한다.
  await page.route(/\/sections\/site\.css$/, (route) =>
    route.fulfill({ contentType: "text/css", body: "" }),
  );
  await page.route(/\/sections\/page\.js$/, (route) =>
    route.fulfill({
      contentType: "text/javascript",
      body: `window.show = (spec, view, on) => {
        const b = spec.blocks[0];
        document.body.innerHTML = '<h1 contenteditable="plaintext-only"></h1>';
        const e = document.querySelector("h1");
        e.textContent = b.props.title;
        e.onblur = () => on.text(b.id, e.textContent, ["title"]);
      };
      window.frameElement.dispatchEvent(new Event("ready"));`,
    }),
  );
  const draft = {
    jobId: "sections",
    revision: 1,
    version: 1,
    spec: {
      schemaVersion: 2,
      siteName: "공방",
      blocks: [{ id: "intro", type: "TextSection", props: { title: "처음 제목" } }],
    },
  };
  const sent: string[] = [];
  await page.route(DRAFT, (route) => {
    if (route.request().method() === "GET") return route.fulfill(answer(draft));
    if (route.request().method() !== "POST") return route.fallback();
    const body = route.request().postDataJSON();
    sent.push(body.spec.blocks[0].props.title);
    return route.fulfill(answer({ ...body, version: body.version + 1 }));
  });
  await page.route(POLL, (route) => route.fulfill(answer({ ...draft, status: "succeeded" })));
  await page.goto("http://127.0.0.1:3000/#make");
  await page.reload();
  const words = page.frameLocator("iframe.section-page").locator("h1");
  await words.fill("쓰던 섹션 제목");
  await expect(words).toBeFocused();
  expect(sent).toEqual([]);
  await hideScreen(page);
  await expect.poll(() => sent).toEqual(["쓰던 섹션 제목"]);
});

test("초안 저장 · 이름을 바꾼 직후 닫으면 묻고 앞서 고친 내용까지 저장한다", async ({ page }) => {
  const { retitle, saved } = await savedDraft(page);
  let release = () => {};
  const held = new Promise<void>((done) => (release = done));
  // 서버 초안 조회와 저장이 늦어도 닫을 때 묻는다.
  await page.route(DRAFT, async (route) => {
    await held;
    await route.continue();
  });
  const done = saved("새 공방 이름");
  await retitle("이름보다 먼저 고친 제목");
  await page.getByRole("button", { name: "사이트 이름 변경" }).click();
  const rename = page.getByRole("dialog", { name: "사이트 이름 변경" });
  await rename.getByRole("textbox").fill("새 공방 이름");
  await rename.getByRole("button", { name: "저장" }).click();
  await expect(rename).toBeHidden();
  await (await closeAsked(page)).dismiss();
  release();
  const { spec } = (await done).request().postDataJSON();
  expect(spec.siteName).toBe("새 공방 이름");
  expect(spec.blocks[0].text).toBe("이름보다 먼저 고친 제목");
  // 이름 변경도 직접 고친 것처럼 되돌리고 저장한다.
  const undone = page.waitForRequest(
    (r) => DRAFT.test(r.url()) && r.method() === "POST" && r.postDataJSON().spec.siteName !== "새 공방 이름",
  );
  await page.getByRole("button", { name: "되돌리기" }).click();
  await undone;
});

test("초안 저장 · 저장에 실패하는 중 새로고침하면 서버를 확인하기 전에 닫아도 묻는다", async ({ page }) => {
  const { retitle, title, ask } = await savedDraft(page);
  let release = () => {};
  const held = new Promise<void>((done) => (release = done));
  await page.route(DRAFT, async (route) => {
    if (route.request().method() === "POST") return route.fulfill(answer({ detail: "down" }, 503));
    await held;
    await route.continue();
  });
  const failed = page.waitForResponse((r) => DRAFT.test(r.url()) && r.status() === 503);
  await retitle("저장하지 못한 제목");
  await failed;
  page.once("dialog", (d) => d.accept());
  await page.reload();
  await expect(title).toContainText("저장하지 못한 제목");
  // 브라우저는 누른 적이 있는 페이지에서만 확인 창을 띄운다.
  await ask.click();
  await (await closeAsked(page)).dismiss();
  await expect(title).toContainText("저장하지 못한 제목");
  release();
});

test("초안 저장 · 저장한 뒤 새로고침하면 서버를 확인하기 전에 닫아도 묻지 않는다", async ({ page }) => {
  const { retitle, saved, title, ask } = await savedDraft(page);
  const done = saved("저장을 마친 제목");
  await retitle("저장을 마친 제목");
  const { version } = await (await done).json();
  await expect
    .poll(() => page.evaluate(() => sessionStorage.getItem("grigo-version")))
    .toBe(String(version));
  await page.route(DRAFT, () => new Promise<void>(() => {}));
  const asked = dialogs(page);
  await page.reload();
  await expect(title).toContainText("저장을 마친 제목");
  await ask.click();
  const closed = page.waitForEvent("close");
  await page.close({ runBeforeUnload: true });
  await closed;
  expect(asked).toEqual([]);
});

// 새로고침한 뒤 초안이 아직 열리지 않은 때. 로그인이나 작업의 확인에 답하지 않는다.
for (const [when, held] of [
  ["작업을 확인하기 전", POLL],
  ["로그인을 확인하기 전", "**/v1/auth/me"],
] as const) {
  for (const fails of [true, false]) {
    test(`초안 저장 · 새로고침 뒤 ${when}에 닫으면 ${fails ? "저장하지 못한 편집이 있어 묻는다" : "저장을 마쳤으면 묻지 않는다"}`, async ({ page }) => {
      const { retitle, saved } = await savedDraft(page);
      if (fails)
        await page.route(DRAFT, (route) =>
          route.request().method() === "POST" ? route.fulfill(answer({ detail: "down" }, 503)) : route.fallback(),
        );
      const done = fails
        ? page.waitForResponse((r) => DRAFT.test(r.url()) && r.status() === 503)
        : saved("새로고침 전 제목");
      await retitle("새로고침 전 제목");
      const response = await done;
      if (!fails) {
        const { version } = await response.json();
        await expect
          .poll(() => page.evaluate(() => sessionStorage.getItem("grigo-version")))
          .toBe(String(version));
      }
      await page.route(held, () => new Promise<void>(() => {}));
      const asked = dialogs(page);
      await page.reload();
      // 브라우저는 누른 적이 있는 페이지에서만 확인 창을 띄운다.
      await page.locator("body").click({ position: { x: 5, y: 300 } });
      const before = asked.length;
      const closed = page.waitForEvent("close");
      await page.close({ runBeforeUnload: true });
      // dialogs가 확인 창을 받아들여 닫힌다.
      await closed;
      expect(asked.slice(before)).toEqual(fails ? ["beforeunload"] : []);
    });
  }
}

// 저장을 보냈지만 답을 받기 전에 새로고침하고, 서버는 새 화면이 초안을 확인한 뒤에 그 저장을 받는다.
async function lateSave(page: Page) {
  const here = await savedDraft(page);
  let late: Request | undefined,
    lost = true;
  await page.route(DRAFT, (route) => {
    if (route.request().method() !== "POST" || !lost) return route.fallback();
    late ??= route.request();
    return route.abort();
  });
  dialogs(page);
  await here.retitle("늦게 저장되는 제목");
  await expect.poll(() => !!late).toBe(true);
  const checked = page.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "GET");
  await page.reload();
  await checked;
  await expect(here.title).toContainText("늦게 저장되는 제목");
  expect((await page.request.fetch(late!)).ok()).toBe(true);
  return {
    ...here,
    deliver: () => (lost = false),
  };
}

test("초안 저장 · 새로고침 전에 보낸 내 저장이 늦게 닿으면 묻지 않고 이어 저장한다", async ({ page }) => {
  const { retitle, saved, saves, open, deliver } = await lateSave(page);
  const done = saved("이어서 고친 제목");
  // 고치면 기다리던 재시도는 지워진다. 그 뒤에 저장이 다시 닿게 한다.
  await retitle("이어서 고친 제목");
  deliver();
  await done;
  // 옛 번호로 한 번 거절되고, 서버의 초안이 내가 보낸 것이라 다시 저장한다.
  expect(saves.map((s) => s.status)).toContain(409);
  await expect(page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })).toBeHidden();
  const fresh = await open();
  await expect(fresh.locator('[data-block="title"]')).toContainText("이어서 고친 제목");
});

test("초안 저장 · 늦게 닿은 내 저장 뒤에 다른 탭이 저장했으면 묻는다", async ({ page }) => {
  const { retitle, saves, open, deliver } = await lateSave(page);
  const other = await open();
  const otherTitle = other.locator('[data-block="title"]');
  await expect(otherTitle).toContainText("늦게 저장되는 제목");
  await otherTitle.dblclick();
  await other.getByLabel("제목", { exact: true }).fill("다른 탭의 제목");
  await other.keyboard.press("Enter");
  await other.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok());

  await retitle("이어서 고친 제목");
  deliver();
  await expect(page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })).toBeVisible({
    timeout: 10_000,
  });
  expect(saves.filter((s) => s.status !== 409)).toEqual([]);
  const fresh = await open();
  await expect(fresh.locator('[data-block="title"]')).toContainText("다른 탭의 제목");
});

// 서버에 저장된 초안의 제목
const serverTitle = async (page: Page): Promise<string> => {
  const url = "http://127.0.0.1:8000/v1/sites/founder-a/draft";
  const response = await page.request.get(url, { headers: { Authorization: "Bearer dev-a" } });
  return (await response.json()).spec.blocks[0].text;
};
// 화면이 저장의 답을 받았으면 저장하지 못한 편집의 표시가 없다. 같은 내용이면 번호가 오르지 않아 이것을 본다.
// 실패를 처리하기 전에 되돌리면 다음 저장이 재시도(5초)로 밀릴 수 있어 넉넉히 기다린다.
const settled = (page: Page) =>
  expect
    .poll(() => page.evaluate(() => sessionStorage.getItem("grigo-unsaved")), { timeout: 15_000 })
    .toBeNull();
async function savedTitle(here: Awaited<ReturnType<typeof savedDraft>>, page: Page, text: string) {
  const done = here.saved(text);
  await here.retitle(text);
  await done;
  await settled(page);
}
async function retitleTab(tab: Page, text: string) {
  const done = tab.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok());
  await tab.locator('[data-block="title"]').dblclick();
  await tab.getByLabel("제목", { exact: true }).fill(text);
  await tab.keyboard.press("Enter");
  await done;
}
// 새로고침하고 새 화면이 서버의 초안을 확인할 때까지 기다린다.
async function reloaded(page: Page, title: string) {
  const checked = page.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "GET");
  await page.reload();
  await checked;
  await expect(page.locator('[data-block="title"]')).toContainText(title);
}
// 저장이 서버에 늦게 닿거나("도착"), 서버에는 닿았는데 답만 늦는("응답") 상황을 만든다.
// deliver()를 부른 뒤의 저장은 그대로 보낸다. 도착이 늦은 것은 deliver()가 보낸 순서대로 서버에 전한다.
// drop이면 늦게 도착할 요청을 붙잡지 않고 바로 끊어, 화면이 다음 편집을 이어 보내게 한다.
async function lateSaves(page: Page, late: "도착" | "응답", drop = false) {
  const sent: Request[] = [];
  let delivering: Promise<void> | undefined;
  await page.route(DRAFT, async (route) => {
    const request = route.request();
    if (request.method() !== "POST") return route.fallback();
    if (delivering) {
      await delivering;
      // 그사이 새로고침한 화면의 요청은 이어 보낼 수 없다.
      return route.fallback().catch(() => {});
    }
    if (late === "응답") await route.fetch();
    sent.push(request);
    if (drop && late === "도착") return route.abort();
  });
  return {
    sent,
    deliver: () =>
      (delivering ??= (async () => {
        if (late === "응답") return;
        // 먼저 보낸 것은 서버가 받는다. 같은 번호로 뒤에 보낸 다른 내용은 거절된다.
        for (const [i, request] of sent.entries()) {
          const response = await page.request.fetch(request);
          if (i === 0) expect(response.ok()).toBe(true);
        }
      })()),
  };
}
const CONFLICT = "다른 창에서 고친 내용이 있어요";

for (const [late, titles] of [
  ["도착", ["제목 하나", "제목 둘", "제목 셋"]],
  ["응답", ["제목 하나", "제목 둘", "제목 셋"]],
  ["도착", ["제목 하나", "제목 둘", "제목 셋", "제목 넷"]],
] as const) {
  test(`초안 저장 · 저장의 ${late}이 늦은 채 ${titles.length - 1}번 새로고침해도 묻지 않고 마지막 내용을 저장한다`, async ({ page }) => {
    const here = await savedDraft(page);
    const posts: number[] = [];
    page.on("request", (r) => {
      if (DRAFT.test(r.url()) && r.method() === "POST") posts.push(r.postDataJSON().version);
    });
    dialogs(page);
    const slow = await lateSaves(page, late, true);
    for (const text of titles.slice(0, -1)) {
      await here.retitle(text);
      await expect.poll(() => slow.sent.some((r) => r.postData()!.includes(text))).toBe(true);
      await reloaded(page, text);
    }
    const last = titles[titles.length - 1];
    const done = here.saved(last);
    // 고치면 기다리던 재시도는 지워진다. 그 뒤에 늦은 저장이 닿게 한다.
    await here.retitle(last);
    await slow.deliver();
    const { version } = await (await done).json();
    await page.waitForTimeout(1500);
    await expect(page.getByRole("alertdialog", { name: CONFLICT })).toBeHidden();
    expect(await serverTitle(page)).toBe(last);
    // 번호를 받은 뒤에는 한 번만 보낸다.
    expect(posts.filter((v) => v >= version - 1)).toHaveLength(1);
  });
}

for (const late of ["도착", "응답"] as const) {
  test(`초안 저장 · 저장의 ${late}이 늦는 중에 또 고치고 새로고침해도 묻지 않고 저장한다`, async ({ page }) => {
    const here = await savedDraft(page);
    dialogs(page);
    const slow = await lateSaves(page, late);
    await here.retitle("제목 하나");
    await expect.poll(() => slow.sent.length).toBe(1);
    await here.retitle("제목 둘");
    await reloaded(page, "제목 둘");
    await slow.deliver();
    await expect.poll(() => serverTitle(page), { timeout: 10_000 }).toBe("제목 둘");
    await page.waitForTimeout(1500);
    await expect(page.getByRole("alertdialog", { name: CONFLICT })).toBeHidden();
  });

  test(`초안 저장 · 저장의 ${late}이 늦는 중에 되돌리고 닫으면 묻고 되돌린 내용을 저장한다`, async ({ page }) => {
    const here = await savedDraft(page);
    await savedTitle(here, page, "원래 제목");
    let release = () => {},
      reached = false;
    const held = new Promise<void>((done) => (release = done));
    await page.route(DRAFT, async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      const response = late === "응답" ? await route.fetch() : undefined;
      reached = true;
      await held;
      return response ? route.fulfill({ response }) : route.continue();
    });
    await here.retitle("되돌릴 제목");
    await expect.poll(() => reached).toBe(true);
    await page.getByRole("button", { name: "되돌리기" }).click();
    await expect(here.title).toContainText("원래 제목");
    await (await closeAsked(page)).dismiss();
    const done = here.saved("원래 제목");
    release();
    await done;
    await settled(page);
    const asked = dialogs(page);
    const closed = page.waitForEvent("close");
    await page.close({ runBeforeUnload: true });
    await closed;
    expect(asked).toEqual([]);
    const other = await here.open();
    await expect(other.locator('[data-block="title"]')).toContainText("원래 제목");
  });

  for (const slowDraft of [0, 1500]) {
    test(`초안 저장 · 저장의 ${late}이 늦는 중에 되돌리고 새로고침하면 되돌린 내용이 남는다${slowDraft ? " (초안 조회도 늦음)" : ""}`, async ({ page }) => {
      const here = await savedDraft(page);
      const asked = dialogs(page);
      await savedTitle(here, page, "원래 제목");
      const slow = await lateSaves(page, late);
      await here.retitle("되돌릴 제목");
      await expect.poll(() => slow.sent.length).toBe(1);
      await page.getByRole("button", { name: "되돌리기" }).click();
      await expect(here.title).toContainText("원래 제목");
      // 새 화면이 초안을 확인한 뒤, 확인 저장을 보내기 전에 늦은 저장이 닿는다. 받아 둔 답을 그 뒤에 준다.
      let checked = false;
      await page.route(DRAFT, async (route) => {
        if (route.request().method() !== "GET" || checked) return route.fallback();
        checked = true;
        const response = await route.fetch();
        await new Promise((done) => setTimeout(done, slowDraft));
        await slow.deliver();
        await route.fulfill({ response });
      });
      await reloaded(page, "원래 제목");
      await expect.poll(() => serverTitle(page), { timeout: 10_000 }).toBe("원래 제목");
      await settled(page);
      // 브라우저는 누른 적이 있는 페이지에서만 확인 창을 띄운다.
      await here.ask.click();
      const before = asked.length;
      const closed = page.waitForEvent("close");
      await page.close({ runBeforeUnload: true });
      await closed;
      expect(asked.slice(before)).toEqual([]);
    });
  }
}

test("초안 저장 · 응답을 두 번 잃은 뒤 또 고쳐도 묻지 않고 저장한다", async ({ page }) => {
  const here = await savedDraft(page);
  let lost = 0;
  await page.route(DRAFT, async (route) => {
    if (route.request().method() !== "POST" || lost >= 2) return route.fallback();
    await route.fetch();
    lost++;
    return route.abort();
  });
  await here.retitle("제목 하나");
  await expect.poll(() => lost).toBe(1);
  await here.retitle("제목 둘");
  await expect.poll(() => lost).toBe(2);
  await here.retitle("제목 셋");
  await expect.poll(() => serverTitle(page), { timeout: 10_000 }).toBe("제목 셋");
  await settled(page);
  await expect(page.getByRole("alertdialog", { name: CONFLICT })).toBeHidden();
});

test("초안 저장 · 내 저장 뒤에 다른 탭이 고쳤다가 같은 내용으로 되돌려도 묻는다", async ({ page }) => {
  const here = await savedDraft(page);
  // 첫 저장은 서버에 늦게 닿고, 화면은 그 답을 받지 못한다.
  let first: Request | undefined,
    lose = () => {};
  const lost = new Promise<void>((done) => (lose = done));
  await page.route(DRAFT, async (route) => {
    if (route.request().method() !== "POST" || first) return route.fallback();
    first = route.request();
    await lost;
    return route.abort();
  });
  await here.retitle("제목 하나");
  await expect.poll(() => !!first).toBe(true);
  expect((await page.request.fetch(first!)).ok()).toBe(true);
  const other = await here.open();
  await expect(other.locator('[data-block="title"]')).toContainText("제목 하나");
  await retitleTab(other, "다른 탭의 제목");
  await retitleTab(other, "제목 하나");
  lose();
  await here.retitle("제목 둘");
  await expect(page.getByRole("alertdialog", { name: CONFLICT })).toBeVisible({ timeout: 10_000 });
  expect(await serverTitle(page)).toBe("제목 하나");
});

test("초안 저장 · 복제한 탭이 저장한 뒤 원래 탭에서 고치면 묻는다", async ({ page }) => {
  const here = await savedDraft(page);
  await savedTitle(here, page, "원래 제목");
  const values = await page.evaluate(() => ({ ...sessionStorage }));
  const copy = await page.context().newPage();
  await copy.route(HISTORY, (route) =>
    route.request().method() === "GET" ? route.fulfill(answer([])) : route.fallback(),
  );
  // 탭 복제처럼 이 탭에 남은 값을 그대로 가지고 연다. 새 탭이 비어 있을 때 한 번만 넣는다.
  await copy.addInitScript((kept) => {
    if (window !== window.top || location.port !== "3000" || sessionStorage.length) return;
    for (const [key, value] of Object.entries(kept)) sessionStorage.setItem(key, value);
  }, values);
  const checked = copy.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "GET");
  await copy.goto("http://127.0.0.1:3000/#make");
  await checked;
  await expect(copy.locator('[data-block="title"]')).toContainText("원래 제목");
  await retitleTab(copy, "복제한 탭의 제목");
  await here.retitle("원래 탭의 제목");
  await expect(page.getByRole("alertdialog", { name: CONFLICT })).toBeVisible({ timeout: 10_000 });
  expect(await serverTitle(page)).toBe("복제한 탭의 제목");
});

test("초안 저장 · 거절된 편집을 되돌리면 다시 보내지 않고 묻지 않는다", async ({ page }) => {
  const here = await savedDraft(page);
  await savedTitle(here, page, "원래 제목");
  let posts = 0;
  await page.route(DRAFT, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    posts++;
    return route.fulfill(answer({ detail: "unexpected edit" }, 422));
  });
  const rejected = page.waitForResponse((r) => DRAFT.test(r.url()) && r.status() === 422);
  await here.retitle("거절할 제목");
  await rejected;
  await page.getByRole("button", { name: "되돌리기" }).click();
  await expect(here.title).toContainText("원래 제목");
  await page.waitForTimeout(1500);
  expect(posts).toBe(1);
  const asked = dialogs(page);
  const closed = page.waitForEvent("close");
  await page.close({ runBeforeUnload: true });
  await closed;
  expect(asked).toEqual([]);
});

test("초안 저장 · 저장에 실패한 편집을 되돌리면 되돌린 내용을 보내고 그 뒤에는 묻지 않는다", async ({ page }) => {
  const here = await savedDraft(page);
  await savedTitle(here, page, "원래 제목");
  let failed = false;
  await page.route(DRAFT, (route) => {
    if (route.request().method() !== "POST" || failed) return route.fallback();
    failed = true;
    return route.fulfill(answer({ detail: "down" }, 503));
  });
  const down = page.waitForResponse((r) => DRAFT.test(r.url()) && r.status() === 503);
  await here.retitle("실패할 제목");
  await down;
  const done = here.saved("원래 제목");
  await page.getByRole("button", { name: "되돌리기" }).click();
  await done;
  await settled(page);
  const asked = dialogs(page);
  await reloaded(page, "원래 제목");
  // 브라우저는 누른 적이 있는 페이지에서만 확인 창을 띄운다.
  await here.ask.click();
  const closed = page.waitForEvent("close");
  await page.close({ runBeforeUnload: true });
  await closed;
  expect(asked).toEqual([]);
});

// 서버에 저장된 초안의 블록
const serverBlocks = async (page: Page): Promise<string[]> => {
  const url = "http://127.0.0.1:8000/v1/sites/founder-a/draft";
  const response = await page.request.get(url, { headers: { Authorization: "Bearer dev-a" } });
  return (await response.json()).spec.blocks.map((b: { id: string }) => b.id);
};
// 버튼을 지우고 저장에 실패한 뒤, 되돌린 내용이 저장되고 다른 탭이 같은 버튼을 지워 저장한다.
async function removedElsewhere(page: Page, fails: "503" | "끊김") {
  const here = await savedDraft(page);
  await savedTitle(here, page, "원래 제목");
  let failed = false;
  await page.route(DRAFT, (route) => {
    if (route.request().method() !== "POST" || failed) return route.fallback();
    failed = true;
    return fails === "503" ? route.fulfill(answer({ detail: "down" }, 503)) : route.abort();
  });
  const remove = async (tab: Page) => {
    await tab.locator('[data-block="details"]').click();
    await tab.getByRole("button", { name: "지우기", exact: true }).click();
    await expect(tab.locator('[data-block="details"]')).toBeHidden();
  };
  await remove(page);
  await expect.poll(() => failed).toBe(true);
  await page.getByRole("button", { name: "되돌리기" }).click();
  await settled(page);
  const other = await here.open();
  await expect(other.locator('[data-block="title"]')).toContainText("원래 제목");
  const done = other.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok());
  await remove(other);
  await done;
  return here;
}

for (const fails of ["503", "끊김"] as const) {
  test(`초안 저장 · 저장이 ${fails}으로 실패한 편집을 다른 탭이 똑같이 저장했으면 묻는다`, async ({ page }) => {
    const here = await removedElsewhere(page, fails);
    await here.retitle("제목만 고침");
    await expect(page.getByRole("alertdialog", { name: CONFLICT })).toBeVisible({ timeout: 10_000 });
    expect(await serverBlocks(page)).not.toContain("details");
  });
}

test("초안 저장 · 저장에 실패한 편집을 다른 탭이 똑같이 저장한 뒤 새로고침해 고쳐도 묻는다", async ({ page }) => {
  const here = await removedElsewhere(page, "503");
  dialogs(page);
  // 새 화면이 되살린 내용을 먼저 저장해 묻는 창이 뜨면 제목을 고칠 수 없다. 고친 뒤에 보내게 붙잡는다.
  let release = () => {};
  const edited = new Promise<void>((done) => (release = done));
  await page.route(DRAFT, async (route) => {
    if (route.request().method() === "POST") await edited;
    return route.fallback();
  });
  await reloaded(page, "원래 제목");
  await here.retitle("제목만 고침");
  release();
  await expect(page.getByRole("alertdialog", { name: CONFLICT })).toBeVisible({ timeout: 10_000 });
  expect(await serverBlocks(page)).not.toContain("details");
});

// 저장이 403이나 404로 거절된 화면. 그 뒤의 저장은 서버에 그대로 보낸다.
async function refused(page: Page, status: 403 | 404) {
  const here = await savedDraft(page);
  await savedTitle(here, page, "원래 제목");
  let failed = false;
  await page.route(DRAFT, (route) => {
    if (route.request().method() !== "POST" || failed) return route.fallback();
    failed = true;
    return route.fulfill(answer({ detail: "no" }, status));
  });
  const rejected = page.waitForResponse((r) => DRAFT.test(r.url()) && r.status() === status);
  await here.retitle("거절할 제목");
  await rejected;
  return here;
}
// 새로고침하고, 초안 조회에 답이 오기 전에 눌러 본 뒤 닫는다. 새로고침과 닫기에서 뜬 확인 창을 돌려준다.
async function closedWhileChecking(
  page: Page,
  here: Awaited<ReturnType<typeof savedDraft>>,
  title: string,
) {
  await page.route(DRAFT, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    await new Promise((done) => setTimeout(done, 3000));
    // 그사이 화면이 닫혔으면 이어 보낼 수 없다.
    await route.fallback().catch(() => {});
  });
  const asked = dialogs(page);
  await page.reload();
  await expect(here.title).toContainText(title);
  const reload = asked.length;
  // 브라우저는 누른 적이 있는 페이지에서만 확인 창을 띄운다.
  await here.ask.click();
  const closed = page.waitForEvent("close");
  await page.close({ runBeforeUnload: true });
  await closed;
  return { reload: asked.slice(0, reload), close: asked.slice(reload) };
}

for (const status of [403, 404] as const) {
  test(`초안 저장 · ${status}으로 거절된 편집을 되돌리고 새로고침하면 확인 중에 닫아도 묻지 않는다`, async ({ page }) => {
    const here = await refused(page, status);
    await page.getByRole("button", { name: "되돌리기" }).click();
    await expect(here.title).toContainText("원래 제목");
    expect(await closedWhileChecking(page, here, "원래 제목")).toEqual({ reload: [], close: [] });
  });
}

test("초안 저장 · 거절된 편집을 두고 새로고침하면 확인 중에 닫아도 묻는다", async ({ page }) => {
  const here = await refused(page, 403);
  const { close } = await closedWhileChecking(page, here, "거절할 제목");
  expect(close).toEqual(["beforeunload"]);
});

for (const status of [403, 422] as const) {
  test(`초안 저장 · 보내는 중에 되돌린 뒤 ${status}이 오면 새로고침해 확인 중에 닫아도 묻지 않는다`, async ({ page }) => {
    const here = await savedDraft(page);
    await savedTitle(here, page, "원래 제목");
    let release = () => {},
      reached = false;
    const held = new Promise<void>((done) => (release = done));
    await page.route(DRAFT, async (route) => {
      if (route.request().method() !== "POST" || reached) return route.fallback();
      reached = true;
      await held;
      return route.fulfill(answer({ detail: "no" }, status));
    });
    await here.retitle("거절할 제목");
    await expect.poll(() => reached).toBe(true);
    await page.getByRole("button", { name: "되돌리기" }).click();
    await expect(here.title).toContainText("원래 제목");
    release();
    // 화면이 거절을 처리하면 보낸 저장 목록에서 뺀다.
    await expect.poll(() => page.evaluate(() => sessionStorage.getItem("grigo-saving"))).toBe("[]");
    expect(await closedWhileChecking(page, here, "원래 제목")).toEqual({ reload: [], close: [] });
  });
}

// 확인 저장보다 늦게 닿은 내 저장은 가릴 수 없다. 덮어쓰지 않고 묻는다.
test("초안 저장 · 되돌린 내용이 저장된 뒤 옛 저장이 늦게 닿으면 묻는다", async ({ page }) => {
  const here = await savedDraft(page);
  await savedTitle(here, page, "원래 제목");
  let first: Request | undefined;
  await page.route(DRAFT, (route) => {
    if (route.request().method() !== "POST" || first) return route.fallback();
    first = route.request();
    return route.abort();
  });
  await here.retitle("늦게 닿는 제목");
  await expect.poll(() => !!first).toBe(true);
  await page.getByRole("button", { name: "되돌리기" }).click();
  await settled(page);
  expect((await page.request.fetch(first!)).ok()).toBe(true);
  await here.retitle("새 제목");
  await expect(page.getByRole("alertdialog", { name: CONFLICT })).toBeVisible({ timeout: 10_000 });
  expect(await serverTitle(page)).toBe("늦게 닿는 제목");
});

test("초안 저장 · 두 탭에서 고쳐도 말없이 덮어쓰지 않는다", async ({ page }) => {
  const { retitle, saved, saves, open, title } = await savedDraft(page);
  let done = saved();
  await retitle("이 탭의 제목");
  await done;
  const other = await open();
  const otherTitle = other.locator('[data-block="title"]');
  await expect(otherTitle).toContainText("이 탭의 제목");
  await otherTitle.dblclick();
  await other.getByLabel("제목", { exact: true }).fill("다른 탭의 제목");
  await other.keyboard.press("Enter");
  await other.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok());

  // 다른 탭이 먼저 저장했으면 덮어쓰지 않고 묻는다.
  await retitle("이 탭에서 또 고친 제목");
  const pop = page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" });
  await expect(pop).toBeVisible();
  expect(saves.at(-1)?.status).toBe(409);
  // 새로 불러오면 다른 탭의 내용이 열린다. 묻는 동안에는 더 저장하지 않는다.
  const count = saves.length;
  await pop.getByRole("button", { name: "새로 불러오기" }).click();
  await expect(pop).toBeHidden();
  await expect(title).toContainText("다른 탭의 제목");
  await page.waitForTimeout(1500);
  expect(saves).toHaveLength(count);

  // 이 탭의 내용을 고르면 다른 탭의 저장 위에 덮어쓴다. 이번에는 다른 탭이 409를 받는다.
  done = saved();
  await retitle("이 탭으로 덮을 제목");
  await done;
  await otherTitle.dblclick();
  await other.getByLabel("제목", { exact: true }).fill("다른 탭에서 또 고친 제목");
  await other.keyboard.press("Enter");
  const otherPop = other.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" });
  await expect(otherPop).toBeVisible();
  done = other.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok());
  await otherPop.getByRole("button", { name: "이 창 내용 쓰기" }).click();
  await done;
  await expect(otherTitle).toContainText("다른 탭에서 또 고친 제목");
  const fresh = await open();
  await expect(fresh.locator('[data-block="title"]')).toContainText("다른 탭에서 또 고친 제목");
});

test("초안 저장 · 서버가 거절한 내용은 알리고 되돌리거나 다시 고쳐 저장하면 지운다", async ({ page }) => {
  const { retitle, title, saved, saves, button } = await savedDraft(page);
  await page.route(DRAFT, (route) =>
    route.request().method() === "POST" && route.request().postData()?.includes("거절될 제목")
      ? route.fulfill(answer({ detail: "unexpected edit" }, 422))
      : route.fallback(),
  );
  let done = saved("저장한 제목");
  await retitle("저장한 제목");
  await done;
  const notice = page.locator(".notice");
  const rejected = ["방금 고친 내용은 저장하지 못했어요.", "되돌리거나 다시 고치면 저장할 수 있어요."];
  const shown = async () => (await notice.innerText()).split("\n");
  await retitle("거절될 제목");
  await expect(notice).toBeVisible();
  expect(await shown()).toEqual(rejected);
  await expect(title).toContainText("거절될 제목");
  // 저장된 내용으로 되돌리면 지우고, 거절된 내용으로 다시 오면 보내지 않고 알린다.
  await button("되돌리기").click();
  await expect(notice).toHaveCount(0);
  await button("다시 하기").click();
  await expect(notice).toBeVisible();
  expect(await shown()).toEqual(rejected);
  await page.waitForTimeout(1500);
  expect(saves.filter((s) => s.status === 422)).toHaveLength(1);
  done = saved("다시 고친 제목");
  await retitle("다시 고친 제목");
  await done;
  await expect(notice).toHaveCount(0);
  // 같은 자리의 다른 안내도 문장마다 줄을 나눈다.
  await page.locator('[data-block="course"]').click();
  await button("지우기").click();
  await expect(notice).toBeVisible();
  expect(await shown()).toEqual(["이 부분으로 이동하는 버튼이 있어요.", "버튼을 먼저 지워주세요."]);
  // 거절된 채로도 공개할 수 있다.
  await retitle("또 거절될 제목");
  await expect(notice).toBeVisible();
  await expect.poll(shown).toEqual(rejected);
  await publish(page);
  await page.goto("http://127.0.0.1:3001/?site=founder-a");
  await expect(page.getByText("또 거절될 제목")).toBeVisible();
});

test("초안 저장 · 충돌을 묻는 동안 거절된 내용으로 되돌아가 이 창 내용을 골라도 알린다", async ({ page }) => {
  const { retitle, title, saved, saves, open } = await savedDraft(page);
  await page.route(DRAFT, (route) =>
    route.request().method() === "POST" && route.request().postData()?.includes("거절될 제목")
      ? route.fulfill(answer({ detail: "unexpected edit" }, 422))
      : route.fallback(),
  );
  let done = saved("저장한 제목");
  await retitle("저장한 제목");
  await done;
  const notice = page.locator(".notice");
  await retitle("거절될 제목");
  await expect(notice).toBeVisible();
  const other = await open();
  const otherTitle = other.locator('[data-block="title"]');
  await otherTitle.dblclick();
  await other.getByLabel("제목", { exact: true }).fill("다른 탭의 제목");
  done = other.waitForResponse(
    (r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok(),
  );
  await other.keyboard.press("Enter");
  await done;

  await page.bringToFront();
  await retitle("이 창의 새 제목");
  const pop = page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" });
  await expect(pop).toBeVisible();
  // 팝업이 뜬 채로도 단축키로 되돌릴 수 있다.
  await page.keyboard.press("ControlOrMeta+z");
  await expect(title).toContainText("거절될 제목");
  await pop.getByRole("button", { name: "이 창 내용 쓰기" }).click();
  // 팝업이 뜬 동안에도 앞선 안내가 남아 있어, 팝업이 닫힌 뒤에 확인한다.
  await expect(pop).toBeHidden();
  await expect(notice).toBeVisible();
  expect((await notice.innerText()).split("\n")).toEqual([
    "방금 고친 내용은 저장하지 못했어요.",
    "되돌리거나 다시 고치면 저장할 수 있어요.",
  ]);
  await page.waitForTimeout(1500);
  expect(saves.filter((s) => s.status === 422)).toHaveLength(1);
});

test("초안 저장 · 저장 응답만 끊긴 뒤 되돌리면 되돌린 내용을 다시 보낸다", async ({ page }) => {
  const { retitle, title, saved, button } = await savedDraft(page);
  let done = saved("저장한 제목");
  await retitle("저장한 제목");
  await done;
  let release = () => {};
  const held = new Promise<void>((done) => (release = done));
  let lost = 0;
  await page.route(DRAFT, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    // 서버에는 저장하고 응답만 끊는다.
    if (route.request().postData()?.includes("응답이 끊긴 제목")) {
      await route.fetch();
      lost++;
      return route.abort();
    }
    await held;
    await route.continue();
  });
  await retitle("응답이 끊긴 제목");
  const notice = page.getByRole("status").filter({ hasText: "잠시 뒤 다시 저장해요." });
  await expect(notice).toBeVisible({ timeout: 10_000 });
  expect(lost).toBeGreaterThanOrEqual(2);
  const again = page.waitForRequest(
    (r) =>
      DRAFT.test(r.url()) && r.method() === "POST" && (r.postData() ?? "").includes("저장한 제목"),
  );
  await button("되돌리기").click();
  await expect(title).toContainText("저장한 제목");
  const request = await again;
  // 되돌린 내용의 저장이 끝나기 전에는 서버에 무엇이 있는지 몰라 안내를 남긴다.
  await expect(notice).toBeVisible();
  release();
  // 붙잡았던 저장이 끝난 뒤에 시험을 마친다.
  await request.response();
});

test("초안 저장 · 저장에 실패한 뒤 되돌리면 되돌린 내용을 저장하고 안내를 지운다", async ({ page }) => {
  const { retitle, title, saved, saves, button } = await savedDraft(page);
  let done = saved("저장한 제목");
  await retitle("저장한 제목");
  await done;
  await page.route(DRAFT, (route) =>
    route.request().method() === "POST" && route.request().postData()?.includes("실패할 제목")
      ? route.fulfill(answer({ detail: "down" }, 503))
      : route.fallback(),
  );
  await retitle("실패할 제목");
  const notice = page.getByRole("status").filter({ hasText: "잠시 뒤 다시 저장해요." });
  await expect(notice).toBeVisible({ timeout: 10_000 });
  expect(saves.filter((s) => s.status === 503).length).toBeGreaterThanOrEqual(2);
  done = saved("저장한 제목");
  await button("되돌리기").click();
  await expect(title).toContainText("저장한 제목");
  await done;
  await expect(notice).toHaveCount(0);
});

test("초안 저장 · 저장에 실패해도 편집 내용이 남고 공개할 수 있다", async ({ page }) => {
  const { retitle, title, saves } = await savedDraft(page);
  await page.route(DRAFT, (route) =>
    route.request().method() === "POST" ? route.fulfill(answer({ detail: "down" }, 503)) : route.fallback(),
  );
  await retitle("저장하지 못한 제목");
  // 한 번 실패하면 조용히 다시 저장하고, 또 실패하면 안내 줄에 알린다.
  const notice = page.getByRole("status").filter({ hasText: "저장하지 못했어요." });
  await expect(notice).toBeVisible({ timeout: 10_000 });
  expect(saves.filter((s) => s.status === 503).length).toBeGreaterThanOrEqual(2);
  await expect(title).toContainText("저장하지 못한 제목");
  // 새로고침해도 탭에 남은 내용으로 이어 간다.
  await page.reload();
  await expect(title).toContainText("저장하지 못한 제목");
  await publish(page);
  await page.goto("http://127.0.0.1:3001/?site=founder-a");
  await expect(page.getByText("저장하지 못한 제목")).toBeVisible();
});

test("초안 저장 · 다른 창에서 공개한 뒤 이 창의 내용을 고르면 다시 묻지 않고 저장한다", async ({ page }) => {
  const { retitle, saved, saves, open, title } = await savedDraft(page);
  let done = saved();
  await retitle("이 창에서 고친 제목");
  await done;
  const other = await open();
  const otherTitle = other.locator('[data-block="title"]');
  await otherTitle.dblclick();
  await other.getByLabel("제목", { exact: true }).fill("다른 창에서 공개한 제목");
  await other.keyboard.press("Enter");
  await other.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok());
  await publish(other);

  // 새로고침하면 어떤 내용으로 이어 쓸지 묻고, 이 창의 내용을 고르면 그대로 저장한다.
  await page.reload();
  await page
    .getByRole("alertdialog", { name: "다른 창에서 공개한 내용이 있어요" })
    .getByRole("button", { name: "이 창에서 고친 내용 쓰기" })
    .click();
  await expect(title).toContainText("이 창에서 고친 제목");
  done = saved("고른 뒤에 고친 제목");
  await retitle("고른 뒤에 고친 제목");
  await done;
  await expect(page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })).toBeHidden();
  expect(saves.filter((s) => s.status === 409)).toHaveLength(0);
  const fresh = await open();
  await expect(fresh.locator('[data-block="title"]')).toContainText("고른 뒤에 고친 제목");
});

test("초안 저장 · 다른 창에서 AI로 고쳐 공개한 뒤 이 창의 내용을 골라도 저장이 이어진다", async ({ page }) => {
  const { retitle, saved, saves, open, title } = await savedDraft(page);
  let done = saved();
  await retitle("이 창에서 고친 제목");
  await done;
  const other = await open();
  const theirs = other.getByLabel("바꾸고 싶은 점");
  await expect(other.locator('[data-block="title"]')).toContainText("이 창에서 고친 제목");
  await theirs.fill("다른 창의 AI 제목");
  await theirs.press("Enter");
  await expect(other.locator('[data-block="title"]')).toContainText("다른 창의 AI 제목");
  await publish(other);

  // 이 창의 내용을 고르면 확인한 공개본 번호를 함께 보내 저장한다.
  await page.reload();
  const mine = { name: "이 창에서 고친 내용 쓰기" };
  await page
    .getByRole("alertdialog", { name: "다른 창에서 공개한 내용이 있어요" })
    .getByRole("button", mine)
    .click();
  done = saved("고른 뒤에 고친 제목");
  await retitle("고른 뒤에 고친 제목");
  await done;
  await expect(title).toContainText("고른 뒤에 고친 제목");
  expect(saves.filter((s) => s.status === 409)).toHaveLength(0);

  // 기준 공개본이 없는 이전 초안은 사용자가 직접 고른 뒤 저장한다.
  const fresh = await open({ legacy: true });
  const choice = fresh.getByRole("alertdialog", { name: "다른 창에서 공개한 내용이 있어요" });
  await expect(choice).toBeVisible();
  // 고르는 사이 다른 창이 또 저장하면, 고른 내용으로 말없이 덮어쓰지 않고 다시 묻는다.
  const third = other.locator('[data-block="title"]');
  await other.getByRole("button", { name: "사이트", exact: true }).click();
  await third.dblclick();
  await other.getByLabel("제목", { exact: true }).fill("고르는 사이 저장한 제목");
  await other.keyboard.press("Enter");
  const stored = other.waitForResponse(
    (r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok(),
  );
  const changed = { name: "다른 창에서 고친 내용이 있어요" };
  await other
    .getByRole("alertdialog", changed)
    .getByRole("button", { name: "이 창 내용 쓰기" })
    .click();
  await stored;
  await choice.getByRole("button", mine).click();
  const heading = fresh.locator('[data-block="title"]');
  await expect(heading).toContainText("고른 뒤에 고친 제목");
  const kept = fresh.waitForResponse(
    (r) =>
      DRAFT.test(r.url()) && r.ok() && (r.request().postData() ?? "").includes("새 탭에서 고친 제목"),
  );
  await heading.dblclick();
  await fresh.getByLabel("제목", { exact: true }).fill("새 탭에서 고친 제목");
  await fresh.keyboard.press("Enter");
  await fresh
    .getByRole("alertdialog", changed)
    .getByRole("button", { name: "이 창 내용 쓰기" })
    .click();
  await kept;
});

test("초안 저장 · 다른 탭에서 새로 불러온 초안을 저장하고 AI로 고쳐 공개한다 (#143)", async ({ page }) => {
  const { retitle, saved, open } = await savedDraft(page);
  const first = saved("탭 A에서 저장");
  await retitle("탭 A에서 저장");
  await first;
  const other = await open();
  const title = other.locator('[data-block="title"]');
  await expect(title).toContainText("탭 A에서 저장");
  const ask = other.getByLabel("바꾸고 싶은 점");
  await ask.fill("탭 B에서 공개");
  await ask.press("Enter");
  await expect(title).toContainText("탭 B에서 공개");
  await publish(other);

  await page.reload();
  const chosen = saved("탭 A에서 저장");
  await page.getByRole("alertdialog", { name: "다른 창에서 공개한 내용이 있어요" })
    .getByRole("button", { name: "이 창에서 고친 내용 쓰기" }).click();
  // 본문을 바꾸지 않아도 선택한 기준 공개본이 저장된다.
  const choice = await (await chosen).json();
  const base = choice.baseRelease;
  expect(base).toBeTruthy();
  const fresh = await open();
  await expect(fresh.locator('[data-block="title"]')).toContainText("탭 A에서 저장");
  await expect(fresh.getByRole("alertdialog")).toBeHidden();
  await fresh.close();
  await other.getByRole("button", { name: "사이트", exact: true }).click();
  async function change(text: string) {
    await title.dblclick();
    await other.getByLabel("제목", { exact: true }).fill(text);
    await other.keyboard.press("Enter");
  }
  await change("탭 B의 오래된 편집");
  await other.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })
    .getByRole("button", { name: "새로 불러오기" }).click();
  await expect(title).toContainText("탭 A에서 저장");
  const autosave = other.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "POST");
  await change("불러온 뒤 저장");
  const response = await autosave;
  expect(response.status()).toBe(200);
  expect(response.request().postDataJSON().baseRelease).toBe(base);
  await ask.fill("불러온 뒤 AI 수정");
  await ask.press("Enter");
  await expect(title).toContainText("불러온 뒤 AI 수정");
  await publish(other, true);
  expect(await (await page.request.get(live)).text()).toContain("불러온 뒤 AI 수정");
});

test("초안 저장 · AI로 고치기 전 저장을 기다리는 동안 편집하거나 또 보낼 수 없다", async ({ page }) => {
  const { chat, ask, retitle, send, title } = await savedDraft(page);
  let release = () => {};
  const held = new Promise<void>((done) => (release = done));
  await page.route(DRAFT, async (route) => {
    if (route.request().method() === "POST") await held;
    await route.continue();
  });
  const edits: string[] = [];
  page.on("request", (r) => {
    if (EDITS.test(r.url()) && r.method() === "POST") edits.push(r.postDataJSON().spec.blocks[0].text);
  });
  await retitle("보내기 직전에 고친 제목");
  await send("더 짧은 제목");
  // 저장이 끝나기 전에도 보낸 글이 보이고 화면은 고치는 중이다.
  await expect(chat.getByText("더 짧은 제목")).toBeVisible();
  await expect(page.getByRole("button", { name: "고치기 멈추기" })).toBeVisible();
  await ask.fill("또 보내는 글");
  await ask.press("Enter");
  await title.dblclick({ force: true });
  await expect(page.getByLabel("제목", { exact: true })).toHaveCount(0);
  expect(edits).toHaveLength(0);
  release();
  await expect(title).toContainText("더 짧은 제목");
  expect(edits).toEqual(["보내기 직전에 고친 제목"]);
});

test("초안 저장 · AI로 고치기 전에 다른 탭이 저장했으면 보내지 않고 먼저 묻는다", async ({ page }) => {
  const { retitle, saved, open, send, ask, title } = await savedDraft(page);
  const done = saved();
  await retitle("이 탭의 제목");
  await done;
  const other = await open();
  const otherTitle = other.locator('[data-block="title"]');
  await otherTitle.dblclick();
  await other.getByLabel("제목", { exact: true }).fill("다른 탭의 제목");
  await other.keyboard.press("Enter");
  await other.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok());

  const edits: string[] = [];
  page.on("request", (r) => {
    if (EDITS.test(r.url())) edits.push(r.url());
  });
  // 저장을 기다리지 않고 바로 고쳐 달라고 보낸다. 남은 저장이 거절되면 요청을 보내지 않는다.
  await retitle("이 탭에서 또 고친 제목");
  await send("더 짧은 제목");
  const pop = page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" });
  await expect(pop).toBeVisible();
  expect(edits).toHaveLength(0);
  await expect(ask).toHaveValue("더 짧은 제목");
  await expect(page.getByText("다른 창에서 고친 내용이 있어서 아직 보내지 않았어요.")).toBeVisible();
  // 이 탭의 내용을 고르면 덮어쓴 뒤 다시 보낼 수 있다.
  const overwrite = saved();
  await pop.getByRole("button", { name: "이 창 내용 쓰기" }).click();
  await overwrite;
  await expect(title).toContainText("이 탭에서 또 고친 제목");
});

for (const kind of ["edit", "generation"]) {
  test(`초안 버전 · 변경 없는 AI 수정 뒤에도 ${kind} 요청을 이어 보낸다`, async ({ page, request }) => {
    const { send, title } = await savedDraft(page);
    const before = await title.innerText();
    const draftUrl = "http://127.0.0.1:8000/v1/sites/founder-a/draft";
    const initial = await (await request.get(draftUrl, { headers: { Authorization: "Bearer dev-a" } })).json();
    // The API mock writes the requested text; requesting the existing title leaves it unchanged.
    await title.click();
    await send(initial.spec.blocks[0].text);
    await expect(page.getByText("페이지는 그대로 두었어요.", { exact: true })).toBeVisible();
    await expect(title).toHaveText(before, { useInnerText: true });
    const server = await (await request.get(draftUrl, { headers: { Authorization: "Bearer dev-a" } })).json();
    const pattern = kind === "edit" ? EDITS : /\/generations$/;
    const posted = page.waitForResponse((r) => pattern.test(r.url()) && r.request().method() === "POST");
    await send(kind === "edit" ? "제목을 짧게 고쳐줘" : "꽃집 사이트로 새로 만들어줘");
    if (kind === "generation") {
      await page.getByRole("alertdialog", { name: "새로 만들까요?" }).getByRole("button", { name: "새로 만들기" }).click();
    }
    const response = await posted;
    expect(response.status()).toBe(202);
    expect(response.request().postDataJSON().version).toBe(server.version);
    if (kind === "edit") expect(response.request().url()).toContain(server.jobId);
    await expect(page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })).toBeHidden();
  });

  test(`초안 버전 · 저장할 변경이 없는 오래된 탭의 ${kind} 요청도 서버에서 막는다`, async ({ page, request }) => {
    const { open, send } = await savedDraft(page);
    const url = "http://127.0.0.1:8000/v1/sites/founder-a/draft";
    const headers = { Authorization: "Bearer dev-a" };
    const before = await (await request.get(url, { headers })).json();
    const other = await open();
    const otherTitle = other.locator('[data-block="title"]');
    await otherTitle.dblclick();
    await other.getByLabel("제목", { exact: true }).fill("다른 탭이 보존할 제목");
    const saved = other.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "POST" && r.ok());
    await other.keyboard.press("Enter");
    await saved;
    const stored = await (await request.get(url, { headers })).json();
    const rejected = page.waitForResponse((r) => r.request().method() === "POST" &&
      (kind === "edit" ? EDITS.test(r.url()) : /\/generations$/.test(r.url())));
    await send(kind === "edit" ? "제목을 짧게 고쳐줘" : "꽃집 사이트로 새로 만들어줘");
    if (kind === "generation") {
      await page.getByRole("alertdialog", { name: "새로 만들까요?" }).getByRole("button", { name: "새로 만들기" }).click();
    }
    const response = await rejected;
    expect(response.status()).toBe(409);
    expect(response.request().postDataJSON().version).toBe(before.version);
    const pop = page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" });
    await expect(pop).toBeVisible();
    expect(await (await request.get(url, { headers })).json()).toEqual(stored);
    await pop.getByRole("button", { name: "새로 불러오기" }).click();
    await expect(page.locator('[data-block="title"]')).toContainText("다른 탭이 보존할 제목");
    await other.close();
  });

  test(`초안 버전 · 접수 응답이 유실된 ${kind} 재시도는 최초 본문과 키로 같은 작업을 받는다`, async ({ page, request }) => {
    const { send, ask } = await savedDraft(page);
    const posted: { body: unknown; key: string | undefined }[] = [];
    let accepted = "";
    const pattern = kind === "edit" ? EDITS : /\/generations$/;
    await page.route(pattern, async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      posted.push({ body: route.request().postDataJSON(), key: route.request().headers()["idempotency-key"] });
      if (posted.length === 1) {
        const response = await route.fetch();
        expect(response.status()).toBe(202);
        accepted = (await response.json()).jobId;
        started.push(Promise.resolve(accepted));
        return route.abort("failed");
      }
      return route.continue();
    });
    const text = kind === "edit" ? "제목을 짧게 고쳐줘" : "꽃집 사이트로 새로 만들어줘";
    const attempt = async () => {
      await send(text);
      if (kind === "generation") {
        await page.getByRole("alertdialog", { name: "새로 만들까요?" }).getByRole("button", { name: "새로 만들기" }).click();
      }
    };
    await attempt();
    await expect(ask).toHaveValue(text);
    await expect(ask).toBeEnabled();
    expect(posted).toHaveLength(1);
    const url = "http://127.0.0.1:8000/v1/sites/founder-a/generations/";
    await expect.poll(async () => (await (await request.get(url + accepted, {
      headers: { Authorization: "Bearer dev-a" },
    })).json()).status).toBe("succeeded");
    const response = page.waitForResponse((r) => pattern.test(r.url()) && r.request().method() === "POST");
    await attempt();
    const retried = await response;
    expect(retried.status()).toBe(202);
    expect((await retried.json()).jobId).toBe(accepted);
    expect(posted).toHaveLength(2);
    expect(posted[1]).toEqual(posted[0]);
    await expect(page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })).toBeHidden();
  });
}

test("초안 버전 · 저장 응답만 끊겨도 첫 AI 요청이 내 저장을 확인하고 한 번만 다시 시도한다", async ({ page }) => {
  const { send, retitle } = await savedDraft(page);
  let allow = false;
  let storedVersion = -1;
  const posted: { version: number; key?: string }[] = [];
  await page.route(DRAFT, async (route) => {
    if (route.request().method() !== "POST" || allow) return route.fallback();
    // Store the body once. Withhold every acknowledgement until the first edit.
    const saved = await route.fetch();
    expect(saved.ok()).toBeTruthy();
    storedVersion = (await saved.json()).version;
    await route.abort("failed");
  });
  await page.route(EDITS, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    allow = true;
    posted.push({ version: route.request().postDataJSON().version, key: route.request().headers()["idempotency-key"] });
    return route.continue();
  });
  await retitle("저장만 된 수정");
  const accepted = page.waitForResponse((r) => EDITS.test(r.url()) && r.status() === 202);
  await send("제목을 더 짧게 고쳐줘");
  await accepted;
  expect(posted).toHaveLength(2);
  expect(posted[0].version).toBeLessThan(storedVersion);
  expect(posted[1].version).toBe(storedVersion);
  expect(posted[1].key).not.toBe(posted[0].key);
  await expect(page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })).toBeHidden();
});

for (const kind of ["edit", "generation"])
test(`초안 버전 · 접수되지 않은 ${kind} 요청은 이 탭의 저장 뒤 현재 버전으로 한 번 새로 보낸다`, async ({ page }) => {
  const { send, ask, retitle, saved } = await savedDraft(page);
  const posted: { version: number; key: string | undefined }[] = [];
  const pattern = kind === "edit" ? EDITS : /\/generations$/;
  let allowSave = kind !== "edit";
  if (kind === "edit") {
    await page.route(DRAFT, (route) => route.request().method() === "POST" && !allowSave
      ? route.fulfill(answer({ detail: "temporarily unavailable" }, 503)) : route.fallback());
    await retitle("이 탭의 새 저장");
  }
  await page.route(pattern, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    posted.push({ version: route.request().postDataJSON().version, key: route.request().headers()["idempotency-key"] });
    return posted.length === 1 ? route.fulfill(answer({ detail: "temporarily unavailable" }, 503)) : route.continue();
  });
  const text = kind === "edit" ? "제목을 짧게 고쳐줘" : "꽃집 사이트로 새로 만들어줘";
  const attempt = async () => {
    await send(text);
    if (kind === "generation") {
      await page.getByRole("alertdialog", { name: "새로 만들까요?" }).getByRole("button", { name: "새로 만들기" }).click();
    }
  };
  await attempt();
  await expect(ask).toHaveValue(text);
  await expect(ask).toBeEnabled();
  const stored = saved("이 탭의 새 저장");
  allowSave = true;
  if (kind === "generation") await retitle("이 탭의 새 저장");
  await stored;
  if (kind === "generation") await page.keyboard.press("Escape");
  const accepted = page.waitForResponse((r) => pattern.test(r.url()) && r.status() === 202);
  await attempt();
  await accepted;
  expect(posted).toHaveLength(3);
  expect(posted[1]).toEqual(posted[0]);
  expect(posted[2].version).toBeGreaterThan(posted[0].version);
  expect(posted[2].key).not.toBe(posted[0].key);
  await expect(page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })).toBeHidden();
});


test("로그인 콜백 실패 시 창업자와 수강생에게 다시 로그인 안내", async ({ page }) => {
  await page.goto("http://127.0.0.1:8000/v1/auth/google/callback?state=expired");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("다시 로그인");
  await expect(page.getByRole("button", { name: /Google로 로그인/ })).toBeVisible();
  await page.goto("http://127.0.0.1:8001/auth/google/callback?state=expired");
  await expect(page.getByRole("status")).toContainText("다시 로그인");
  await expect(page.getByRole("button", { name: "로그인", exact: true })).toBeVisible();
});

test("만들기 · 권한이 없으면 다시 보내라고 하지 않는다", async ({ page }) => {
  await signIn(page);
  let status = 403;
  await page.route("**/generations", (route) => route.fulfill(answer({}, status)));
  const chat = await make(page);
  const ask = page.getByLabel("바꾸고 싶은 점");
  await expect(chat).toContainText(
    "이 계정으로는 사이트를 만들 수 없어요.\n로그인한 계정을 확인해주세요.",
  );
  await expect(chat).not.toContainText("내용을 확인하고 다시 보내주세요");
  await expect(ask).toHaveValue(demo.a.prompt);
  // 이유를 모르는 실패는 그대로 다시 보내라고 안내한다.
  status = 500;
  await ask.press("Enter");
  await expect(chat).toContainText("내용을 확인하고 다시 보내주세요");
});

test("만들기 · 응답만 끊긴 요청을 다시 보내면 같은 작업을 이어 받는다", async ({ page }) => {
  await signIn(page);
  const sent: { key: string; job: string }[] = [];
  let release = () => {};
  const late = new Promise<void>((done) => (release = done));
  await page.route("**/generations", async (route) => {
    const response = await route.fetch({ postData: legacyAIBody(route) });
    sent.push({
      key: route.request().headers()["idempotency-key"],
      job: (await response.json()).jobId,
    });
    // 서버는 접수했지만 첫 응답은 화면에 닿지 않는다. 세 번째는 늦게 돌려준다.
    if (sent.length === 1) return route.abort();
    if (sent.length === 3) await late;
    await route.fulfill({ response });
  });
  const chat = await make(page);
  const ask = page.getByLabel("바꾸고 싶은 점");
  await expect(chat).toContainText("사이트를 만들지 못했어요");
  await ask.press("Enter");
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  expect(sent[1]).toEqual(sent[0]);
  expect(await job(page)).toBe(sent[0].job);
  // 접수된 뒤에 같은 문장으로 새로 만드는 것은 새 요청이다. 접수 전에 멈춰도 그렇다.
  await page.getByRole("link", { name: "GRIGO 첫 화면" }).click();
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  await page.getByRole("button", { name: "새로 만들기" }).click();
  await expect.poll(() => sent.length).toBe(3);
  await page.getByRole("button", { name: "만들기 멈추기" }).click();
  await ask.press("Enter");
  const again = page.getByRole("alertdialog", { name: "새로 만들까요?" });
  await again.getByRole("button", { name: "새로 만들기" }).click();
  await expect.poll(() => sent.length).toBe(4);
  release();
  await expect.poll(() => job(page)).toBe(sent[3].job);
  expect(new Set(sent.map((x) => x.key)).size).toBe(3);
});

test("편집 · 제자리에 놓으면 고친 것으로 보지 않는다", async ({ page }) => {
  await drafted(page);
  const undo = page.getByRole("button", { name: "되돌리기" });
  const order = () =>
    page.locator("[data-block]").evaluateAll((all) => all.map((x) => (x as HTMLElement).dataset.block));
  const before = await order();
  const drag = (from: number, to: number) =>
    page.locator("[data-block]").evaluateAll(
      (all, [a, b]) => {
        const fire = (el: Element, type: string) =>
          el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true }));
        fire(all[a], "dragstart");
        fire(all[b], "dragover");
        fire(all[b], "drop");
        fire(all[a], "dragend");
      },
      [from, to],
    );
  await drag(0, 0);
  expect(await order()).toEqual(before);
  await expect(undo).toBeDisabled();
  await drag(0, 1);
  await expect.poll(order).toEqual([before[1], before[0], ...before.slice(2)]);
});

test("편집 · 이동 버튼을 연달아 눌러도 글 고치기가 열리지 않는다", async ({ page }) => {
  await drafted(page);
  await page.locator(".handle").first().dblclick();
  await expect(page.getByRole("button", { name: "되돌리기" })).toBeEnabled();
  await expect(page.locator(".edit-area")).toHaveCount(0);
});

test("분석 · 불러오지 못하면 영어 오류 대신 할 일을 알려준다", async ({ page }) => {
  await signIn(page, "kakao");
  await page.goto("http://127.0.0.1:3000/#make");
  const data = page.getByLabel("미리보기", { exact: true }),
    tab = page.getByRole("button", { name: "분석", exact: true });
  await page.route("**/report", (route) => route.abort());
  await tab.click();
  await expect(data.getByRole("status")).toHaveText(
    "분석을 불러오지 못했어요.\n잠시 후 ‘분석’을 다시 눌러 주세요.",
  );
  await expect(data).not.toContainText(/Error|fetch/);
  await page.unroute("**/report");
  await tab.click();
  const open = data.getByRole("button", { name: "개선 시안 보기" });
  await expect(open).toBeVisible();
  await expect(data.getByText("분석을 불러오지 못했어요")).toHaveCount(0);
  await page.route("**/proposal", (route) => route.fulfill(answer({}, 500)));
  await open.click();
  await expect(data).toContainText("개선 시안을 불러오지 못했어요.");
  await expect(data).not.toContainText(/Error|500/);
  // 다른 화면으로 옮긴 뒤에 온 실패는 알리지 않는다.
  let fail = () => {};
  const late = new Promise<void>((done) => (fail = done));
  await page.route("**/report", async (route) => {
    await late;
    await route.abort();
  });
  await tab.click();
  await page.getByRole("button", { name: "사이트", exact: true }).click();
  const failed = page.waitForEvent("requestfailed");
  fail();
  await failed;
  await expect(page.getByText("분석을 불러오지 못했어요")).toHaveCount(0);
  await page.unroute("**/report");
  await page.unroute("**/proposal");
  await tab.click();
  await open.click();
  await page.route(HISTORY, (route) =>
    route.request().method() === "POST" ? route.abort() : route.fulfill(answer([])),
  );
  await data.getByRole("button", { name: "V2 적용" }).click();
  await expect(data.getByRole("status")).toContainText("개선 시안을 적용하지 못했어요.");
});

test("방문자 화면 · 로그아웃에 실패하면 로그인 상태를 유지하고 알린다", async ({ page }) => {
  await page.goto("http://127.0.0.1:3001/?site=founder-b");
  await page.getByRole("button", { name: "로그인", exact: true }).click();
  await page.getByRole("button", { name: "카카오 로그인" }).click();
  const out = page.getByRole("button", { name: "로그아웃" });
  const status = page.getByText("로그아웃하지 못했어요.");
  for (const down of ["error", "offline"]) {
    await page.route("**/auth/logout?*", (route) =>
      down === "error" ? route.fulfill({ status: 500 }) : route.abort(),
    );
    await out.click();
    await expect(status).toBeVisible();
    await expect(out).toBeVisible();
    await page.unroute("**/auth/logout?*");
  }
  await out.click();
  await expect(page.getByRole("button", { name: "로그인", exact: true })).toBeVisible();
  await expect(status).toHaveCount(0);
});

test("방문자 화면 · 불러오는 동안과 불러온 뒤에 내부용 글이 보이지 않는다", async ({ page }) => {
  let open!: () => void;
  const held = new Promise<void>((resolve) => (open = resolve));
  await page.route("**/sites/founder-b", async (route) => {
    await held;
    await route.fulfill({
      json: { siteId: "founder-b", releaseId: "r-7f3a21", spec: demo.b.current },
      headers: { "access-control-allow-origin": "*" },
    });
  });
  await page.goto("http://127.0.0.1:3001/?site=founder-b");
  const wait = page.getByText("사이트를 불러오고 있어요");
  const internal = /LOCAL MOCK|FE MOCK|founder-b|r-7f3a21/;
  const body = page.locator("body");
  // 시간을 기다리지 않고 움직임의 시각을 옮겨 0.5초 앞뒤를 본다.
  const at = (time: number) =>
    wait.evaluate((e, time) => {
      const [animation] = e.getAnimations();
      animation.pause();
      animation.currentTime = time;
    }, time);
  await at(499);
  await expect(wait).toBeHidden();
  await at(500);
  await expect(wait).toBeVisible();
  await expect(body).not.toContainText(internal, { useInnerText: true });
  open();
  await expect(page.getByRole("heading", { name: "주말 코딩 클래스" })).toBeVisible();
  await expect(wait).toHaveCount(0);
  await expect(body).not.toContainText(internal, { useInnerText: true });
  await expect(page.locator(".poster span")).toHaveCount(0);
});

test("방문자 화면 · 섹션 페이지의 신청 버튼도 받지 않는다고 안내한다", async ({ page }) => {
  // 받은 화면 코드는 비공개라 packages/renderer/sections.tsx와 주고받는 것만 흉내 낸다.
  await page.route("**/sections/page.js", (route) =>
    route.fulfill({
      contentType: "text/javascript",
      body: `window.show = (spec, view, on) => {
        document.body.innerHTML = '<button type="button">수강 신청</button>';
        document.querySelector("button").onclick = () => on.apply();
      };
      frameElement.dispatchEvent(new Event("ready"));`,
    }),
  );
  await page.route("**/sections/site.css", (route) => route.fulfill({ contentType: "text/css", body: "" }));
  await page.route("**/sites/founder-b", (route) =>
    route.fulfill({
      json: {
        siteId: "founder-b",
        releaseId: "r-7f3a21",
        spec: { schemaVersion: 2, siteName: "주말 공방", theme: "light", blocks: [] },
      },
      headers: { "access-control-allow-origin": "*" },
    }),
  );
  await page.goto("http://127.0.0.1:3001/?site=founder-b");
  await page.frameLocator("iframe.section-page").getByRole("button", { name: "수강 신청" }).click();
  await expect(page.getByRole("status")).toHaveText("지금은 온라인 신청을 받지 않고 있어요.");
  await expect(page.locator("body")).not.toContainText(/LOCAL MOCK|FE MOCK|founder-b|r-7f3a21/, { useInnerText: true });
});

test("방문자 화면 · 로그인을 켠 섹션 페이지에서 로그인하고, 다른 사이트는 로그아웃 상태다", async ({ page, request }) => {
  const headers = { Authorization: "Bearer dev-a" };
  const turn = (open: boolean) =>
    request.post("http://127.0.0.1:8000/v1/sites/founder-a/customers", { headers, data: { open } });
  await fakeSections(page);
  const show = (login?: boolean) =>
    page.route("**/sites/founder-a", (route) =>
      route.fulfill({
        json: { siteId: "founder-a", releaseId: "v1", spec: socialSpec, login },
        headers: { "access-control-allow-origin": "*" },
      }),
    );
  const open = page.getByRole("button", { name: "로그인", exact: true });
  const frame = page.frameLocator("iframe.section-page");
  const url = "http://127.0.0.1:3001/?site=founder-a";
  await show();
  await page.goto(url);
  await expect(frame.getByRole("heading", { name: "소셜 공방" })).toBeVisible();
  await expect(page.locator(".login-bar")).toHaveCount(0);

  // 로그인 줄이 페이지의 맨 위를 가리지 않는다.
  await page.setViewportSize({ width: 320, height: 640 });
  await page.unroute("**/sites/founder-a");
  await show(true);
  // 로그인 시작은 공개본이 있어야 하므로 제공자에게 다녀온 것처럼 답한다.
  const starts: string[] = [];
  let member = {};
  await page.route("**/auth/**", (route) => {
    const at = new URL(route.request().url());
    starts.push(at.pathname + at.search);
    if (at.pathname.endsWith("/start")) {
      member = { memberId: "m", provider: "google", siteId: "founder-a" };
      return route.fulfill({ status: 307, headers: { location: url } });
    }
    return route.fulfill({
      json: at.searchParams.get("site") === "founder-a" ? member : {},
      headers: {
        "access-control-allow-origin": "http://127.0.0.1:3001",
        "access-control-allow-credentials": "true",
      },
    });
  });
  await page.goto(url);
  await open.click();
  const pop = page.getByRole("dialog", { name: "로그인" });
  await expect(pop.getByRole("button", { name: "카카오 로그인" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(pop).toBeHidden();
  const bar = (await page.locator(".login-bar").boundingBox())!;
  const view = (await page.locator("iframe.section-page").boundingBox())!;
  expect(view.y).toBe(bar.y + bar.height);
  expect(view.y + view.height).toBe(640);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  await open.click();
  await pop.getByRole("button", { name: "Google 로그인" }).click();
  await expect(page.getByText("Google 계정으로 로그인했어요")).toBeVisible();
  expect(starts).toContain("/auth/google/start?site=founder-a");
  await page.goto("http://127.0.0.1:3001/?site=founder-b");
  await expect(open).toBeVisible();

  // 로그인을 끈 뒤에 열려 있던 화면에서 누르면 사이트로 돌아와 알린다.
  await page.unroute("**/auth/**");
  await turn(false);
  await page.unroute("**/sites/founder-a");
  await show();
  await page.goto("http://127.0.0.1:8001/auth/google/start?site=founder-a");
  await expect(page).toHaveURL(/site=founder-a&loginError=1$/);
  await expect(page.getByRole("status")).toHaveText("지금은 로그인을 받지 않아요.");
});

test("첫 화면 · 로그아웃에 실패하면 알린다", async ({ page }) => {
  await signIn(page);
  await page.route("**/v1/auth/logout", (route) => route.abort());
  const menu = page.getByRole("button", { name: /계정 메뉴$/ });
  const leave = async () => {
    await menu.click();
    await page.getByRole("button", { name: "로그아웃" }).click();
  };
  const input = page.locator(".g-prompt");
  const before = await input.boundingBox();
  await leave();
  await expect(page.locator(".g-home-error")).toHaveText("로그아웃하지 못했어요.\n잠시 후 다시 눌러 주세요.");
  await expect(menu).toBeVisible();
  expect(await input.boundingBox()).toEqual(before);
  await page.unroute("**/v1/auth/logout");
  await leave();
  await expect(page.getByRole("button", { name: "로그인", exact: true })).toBeVisible();
  await expect(page.locator(".g-home-error")).toHaveCount(0);
});

test("첫 화면 · 로그인 상태를 모르면 비로그인으로 보지 않는다", async ({ page }) => {
  await signIn(page);
  let answerLogin = () => {};
  const late = new Promise<void>((done) => (answerLogin = done));
  await page.route("**/v1/auth/me", async (route) => {
    await late;
    await route.fulfill({ status: 500 });
  });
  await page.reload();
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?"),
    login = page.getByRole("button", { name: "로그인", exact: true }),
    send = page.getByRole("button", { name: "보내기" });
  // 확인하는 동안에도 쓸 수 있고 로그인 화면으로 보내지 않는다.
  await prompt.fill("카페 사이트");
  await prompt.press("Enter");
  await expect(send).toBeDisabled();
  await expect(login).toHaveCount(0);
  answerLogin();
  await expect(page.locator(".g-home-error")).toHaveText(
    "로그인 상태를 확인하지 못했어요.\n잠시 후 다시 시도해 주세요.",
  );
  await expect(login).toHaveCount(0);
  await expect(page).toHaveURL("http://127.0.0.1:3000/");
  await expect(page.getByRole("button", { name: "파일 첨부" })).toBeDisabled();
  await page.unroute("**/v1/auth/me");
  await page.getByRole("button", { name: "다시 시도" }).click();
  await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  await expect(page.locator(".g-home-error")).toHaveCount(0);
  await expect(prompt).toHaveValue("카페 사이트");
  await expect(send).toBeEnabled();
});

// 모의 모드의 서버는 만들기 전에 묻지 않는다. AI의 질문을 끼워 넣어 화면만 확인한다.
const ASK_FIRST = /\/questions$/;
async function askedFirst(page: Page, reply: object = {}) {
  const asks: string[] = [];
  const starts: { prompt: string; asked?: boolean }[] = [];
  await page.route(ASK_FIRST, (route) => {
    asks.push(route.request().postDataJSON().prompt);
    return route.fulfill(
      answer({
        questions: [
          { id: "q1", label: "강의", text: "어떤 강의인가요?", options: ["파이썬 교육", "영어 회화"], type: "text" },
          { id: "q2", label: "대상", text: "누구에게 강의하나요?", options: ["직장인", "대학생"], type: "text" },
          { id: "q3", label: "가격", text: "가격은 얼마인가요?", options: ["무료"], type: "text" },
        ],
        ...reply,
      }),
    );
  });
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/generations")) starts.push(r.postDataJSON());
  });
  await signIn(page);
  const chat = await make(page);
  return { chat, asks, starts, button: (name: string) => chat.getByRole("button", { name, exact: true }) };
}

test("먼저 묻기 · 고르고 직접 쓰고 건너뛴 답을 붙여 한 번에 만든다", async ({ page }) => {
  const { chat, asks, starts, button } = await askedFirst(page);
  await expect(chat.getByText("1/3")).toBeVisible();
  await expect(chat.getByText("누구에게 강의하나요?")).toHaveCount(0);
  await button("파이썬 교육").click();
  // 앞의 대화가 남고, 돌아가서 고칠 수 있다.
  await expect(chat.getByText("2/3")).toBeVisible();
  await expect(chat.locator(".g-me", { hasText: "파이썬 교육" })).toBeVisible();
  await button("이전").click();
  await button("영어 회화").click();
  const input = chat.getByLabel("대상 답", { exact: true });
  await input.fill("퇴근한 직장인");
  await input.press("Enter");
  expect(starts).toEqual([]);
  await button("건너뛰기").click();
  await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  expect(asks).toEqual([demo.a.prompt]);
  expect(starts).toEqual([
    { prompt: demo.a.prompt + "\n\n- 강의: 영어 회화\n- 대상: 퇴근한 직장인", asked: true, version: 0 },
  ]);
  await expect(chat.locator(".g-me", { hasText: "영어 회화" })).toHaveCount(1);
});

test("먼저 묻기 · 바로 만들기는 남은 질문을 모두 건너뛴다", async ({ page }) => {
  const { chat, starts, button } = await askedFirst(page);
  await button("바로 만들기").click();
  await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  expect(starts).toEqual([{ prompt: demo.a.prompt, asked: true, version: 0 }]);
});

test("먼저 묻기 · 바로 만들기는 합친 요청이 2,000자를 넘으면 보내지 않는다", async ({ page }) => {
  const { chat, starts, button } = await askedFirst(page);
  const input = chat.getByLabel("강의 답", { exact: true });
  const prefix = demo.a.prompt + "\n\n- 강의: ";
  const fits = "가".repeat(2_000 - prefix.length);
  const tooLong = fits + "가";

  await input.fill(tooLong);
  await button("바로 만들기").click();
  await expect(chat.getByText(/글이 너무 길어요/)).toBeVisible();
  await expect(chat.getByText("1/3")).toBeVisible();
  await expect(input).toHaveValue(tooLong);
  expect(starts).toEqual([]);

  await input.fill(fits);
  await button("바로 만들기").click();
  await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  expect(starts).toEqual([{ prompt: prefix + fits, asked: true, version: 0 }]);
});

test("먼저 묻기 · 묻는 중에 멈추면 처음 요청을 돌려놓고, 만들지 못해 다시 보낼 때는 또 묻지 않는다", async ({ page }) => {
  const { chat, asks, starts, button } = await askedFirst(page);
  await button("파이썬 교육").click();
  await chat.getByRole("button", { name: /대상 답하기/ }).click();
  const input = chat.getByLabel("바꾸고 싶은 점");
  await expect(input).toHaveValue(demo.a.prompt);
  await expect(chat.getByText("2/3")).toHaveCount(0);
  await page.route("**/generations", (route) => route.fulfill(answer({}, 503)), { times: 1 });
  await input.press("Enter");
  await button("직장인").or(button("파이썬 교육")).click();
  await button("바로 만들기").click();
  await expect(chat.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
  const both = demo.a.prompt + "\n\n- 강의: 파이썬 교육";
  await expect(input).toHaveValue(both);
  await input.press("Enter");
  await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  expect(asks).toHaveLength(2);
  expect(starts.map((s) => s.prompt)).toEqual([both, both]);
});

test("먼저 묻기 · 인사만 보내면 만들지 않고 안내하고, 묻지 못하면 바로 만든다", async ({ page }) => {
  const { chat, starts } = await askedFirst(page, { questions: [], errorCode: "NOT_PAGE_REQUEST" });
  await expect(chat.getByText(/저는 페이지를 만드는 일을 도와드려요/)).toBeVisible();
  expect(starts).toEqual([]);
  await page.unroute(ASK_FIRST);
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({}, 502)));
  await chat.getByLabel("바꾸고 싶은 점").press("Enter");
  await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  expect(starts).toEqual([{ prompt: demo.a.prompt, version: 0 }]);
});

const FINDING = "만들던 사이트가 있는지 확인하고 있어요";
const NOT_FOUND_OUT = "만들던 사이트가 있는지 확인하지 못했어요.\n다시 시도한 뒤 만들어 주세요.";
const NOT_OPENED = "만들던 사이트를 불러오지 못했어요";
// 서버의 초안 조회만 바꾼다. 저장 요청은 앞의 가짜 응답으로 넘긴다.
const draftReply = (page: Page, reply: (route: Route) => Promise<void>) =>
  page.route(DRAFT, (route) => (route.request().method() === "GET" ? reply(route) : route.fallback()));
// 서버에 저장한 초안이 있는 것처럼 답한다. 그 작업의 조회도 함께 답한다.
async function savedReply(page: Page) {
  await page.route(/\/generations\/saved-job$/, (route) =>
    route.fulfill(answer({ jobId: "saved-job", status: "succeeded", spec: demo.a.spec, revision: 1 })),
  );
  return answer({ jobId: "saved-job", spec: demo.a.spec, revision: 1, version: 1 });
}
// 만들기로 이어지는 요청
function creations(page: Page) {
  const sent: string[] = [];
  page.on("request", (r) => {
    const path = r.url().match(/\/(questions|generations)$/)?.[1];
    if (r.method() === "POST" && path) sent.push(path);
  });
  return sent;
}
// 30초 동안 다시 확인한 뒤에야 알린다.
async function giveUp(page: Page, notice: Locator) {
  // 가짜 시계는 요청의 제한 시간도 앞당긴다. 로그인 확인이 끝나기 전에 돌리면 그 요청이 끊긴다.
  await expect(page.getByText(FINDING)).toBeVisible();
  await page.clock.runFor(20_000);
  await expect(notice).toHaveCount(0);
  await expect(async () => {
    await page.clock.runFor(2_000);
    await expect(notice).toBeVisible({ timeout: 200 });
  }).toPass();
}
async function clear(button: Locator) {
  await expect(button).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  await button.hover();
  await expect(button).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
}

test("초안 확인 · 확인하지 못하면 새로 만들지 않고 다시 시도하게 한다", async ({ page }) => {
  await page.clock.install();
  await signIn(page);
  const sent = creations(page);
  const found = await savedReply(page);
  let down = true,
    gate = Promise.resolve();
  await draftReply(page, async (route) => {
    await gate;
    await route.fulfill(down ? answer({}, 503) : found);
  });
  await page.reload();
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?"),
    send = page.getByRole("button", { name: "보내기" }),
    checking = page.getByText(FINDING),
    failed = page.locator(".g-home-error"),
    retry = page.getByRole("button", { name: "다시 시도" });
  await expect(checking).toBeVisible();
  await prompt.fill("카페 사이트를 새로 만들어줘");
  await prompt.press("Enter");
  await expect(send).toBeDisabled();
  await giveUp(page, failed);
  await expect(failed).toHaveText(NOT_FOUND_OUT);
  await expect(checking).toHaveCount(0);
  await expect(send).toBeDisabled();
  await prompt.press("Enter");
  await clear(retry);
  // 다시 눌러도 실패하면 30초를 기다리지 않고 바로 알린다.
  let release = () => {};
  gate = new Promise<void>((done) => (release = done));
  await retry.click();
  const busy = page.getByRole("button", { name: "확인하는 중" });
  await expect(busy).toBeDisabled();
  await clear(busy);
  release();
  await page.clock.runFor(1_000);
  await expect(retry).toBeEnabled();
  await expect(failed).toHaveText(NOT_FOUND_OUT);
  down = false;
  await retry.click();
  await expect(async () => {
    await page.clock.runFor(1_000);
    await expect(failed).toHaveCount(0, { timeout: 200 });
  }).toPass();
  await expect(prompt).toHaveValue("카페 사이트를 새로 만들어줘");
  await expect(send).toBeEnabled();
  await prompt.press("Enter");
  await expect(page.getByRole("alertdialog", { name: "새로 만들까요?" })).toBeVisible();
  expect(sent).toEqual([]);
});

test("초안 확인 · 초안이 없다고 확인되면 바로 만든다", async ({ page }) => {
  await page.clock.install();
  await signIn(page);
  const sent = creations(page);
  let down = true;
  await draftReply(page, (route) => (down ? route.abort() : route.fulfill(answer({ detail: "Not Found" }, 404))));
  await page.reload();
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?"),
    failed = page.locator(".g-home-error");
  await giveUp(page, failed);
  down = false;
  await page.getByRole("button", { name: "다시 시도" }).click();
  await expect(async () => {
    await page.clock.runFor(1_000);
    await expect(failed).toHaveCount(0, { timeout: 200 });
  }).toPass();
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  await expect(page).toHaveURL(/#make$/);
  await expect(page.getByRole("region", { name: "채팅" }).getByText("첫 화면이 완성됐어요")).toBeVisible();
  expect(sent.filter((path) => path === "generations")).toHaveLength(1);
});

test("초안 확인 · 제작 화면은 확인하기 전에 열지 않는다", async ({ page }) => {
  await page.clock.install();
  await signIn(page);
  const found = await savedReply(page);
  let down = true;
  await draftReply(page, (route) => (down ? route.fulfill(answer({}, 503)) : route.fulfill(found)));
  await page.goto("http://127.0.0.1:3000/#make");
  await page.reload();
  const chat = page.getByRole("region", { name: "채팅" }),
    failed = page.getByRole("heading", { name: NOT_OPENED }),
    retry = page.getByRole("button", { name: "다시 시도" });
  await expect(page.getByText(FINDING)).toBeVisible();
  await expect(chat).toHaveCount(0);
  await giveUp(page, failed);
  await expect(chat).toHaveCount(0);
  await clear(retry);
  await page.evaluate(() => (location.hash = "view"));
  await expect(failed).toBeVisible();
  down = false;
  await retry.click();
  await expect(async () => {
    await page.clock.runFor(1_000);
    await expect(page.locator('[data-block="title"]')).toContainText(demo.a.spec.blocks[0].text, { timeout: 200 });
  }).toPass();
  await expect(failed).toHaveCount(0);
});

for (const status of [200, 401])
  test("초안 확인 · 로그아웃한 뒤 늦게 온 " + status + " 응답은 버린다", async ({ page }) => {
    await signIn(page);
    const found = await savedReply(page);
    let release = () => {};
    const late = new Promise<void>((done) => (release = done));
    await draftReply(page, async (route) => {
      await late;
      await route.fulfill(status === 200 ? found : answer({}, 401));
    });
    let checks = 0;
    page.on("request", (r) => {
      if (r.url().endsWith("/auth/me")) checks++;
    });
    const asked = page.waitForRequest((r) => DRAFT.test(r.url()) && r.method() === "GET");
    await page.reload();
    await asked;
    await page.getByRole("button", { name: /계정 메뉴$/ }).click();
    await page.getByRole("button", { name: "로그아웃" }).click();
    await expect(page.getByRole("button", { name: "로그인", exact: true })).toBeVisible();
    const before = checks;
    const answered = page.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "GET");
    release();
    await (await answered).finished();
    // 화면이 응답을 처리할 틈을 둔다.
    await page.waitForTimeout(500);
    expect(await page.evaluate(() => ["grigo-draft", "grigo-version"].map((k) => sessionStorage.getItem(k)))).toEqual([
      null,
      null,
    ]);
    expect(checks).toBe(before);
  });

test("초안 확인 · 요청이 많다는 응답은 초안이 없는 것으로 보지 않는다", async ({ page }) => {
  await page.clock.install();
  await signIn(page);
  const sent = creations(page);
  await draftReply(page, (route) => route.fulfill(answer({}, 429)));
  await page.reload();
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await giveUp(page, page.locator(".g-home-error"));
  await prompt.fill(demo.a.prompt);
  await prompt.press("Enter");
  await expect(page.getByRole("button", { name: "보내기" })).toBeDisabled();
  expect(sent).toEqual([]);
});

test("초안 확인 · 탭에 작업이 있으면 조회에 실패해도 그대로 연다", async ({ page }) => {
  const { held, title } = await drafted(page);
  held.on = false;
  await draftReply(page, (route) => route.fulfill(answer({}, 503)));
  await page.reload();
  await expect(title).toContainText(demo.a.spec.blocks[0].text);
  await expect(page.getByText(FINDING)).toHaveCount(0);
  await expect(page.getByRole("heading", { name: NOT_OPENED })).toHaveCount(0);
});

test("초안 확인 · 로그인이 풀렸으면 로그인 화면으로 보낸다", async ({ page }) => {
  await signIn(page);
  await draftReply(page, async (route) => {
    await page.context().clearCookies();
    await route.fulfill(answer({}, 401));
  });
  await page.goto("http://127.0.0.1:3000/#make");
  await page.reload();
  await expect(page).toHaveURL(/#login$/);
});

test("먼저 묻기 · 접수됐는지 모르면 다시 보낼 때 묻지 않고 같은 본문과 키를 보낸다", async ({ page }) => {
  const sent: { body: object; key: string }[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/generations"))
      sent.push({ body: r.postDataJSON(), key: r.headers()["idempotency-key"] });
  });
  // 서버는 접수했지만 응답만 끊긴다.
  const jobs: string[] = [];
  await page.route("**/generations", async (route) => {
    const response = await route.fetch({ postData: legacyAIBody(route) });
    jobs.push((await response.json()).jobId);
    return jobs.length === 1 ? route.abort() : route.fulfill({ response });
  });
  // 처음에는 묻지 못하고, 다시 물으면 물을 것이 없다고 답한다.
  let asks = 0;
  const other = "꽃집 소개 페이지";
  await page.route(ASK_FIRST, (route) => {
    if (route.request().postDataJSON().prompt === other)
      return route.fulfill(answer({ questions: [{ id: "q", label: "위치", text: "어디에 있나요?", type: "text" }] }));
    return route.fulfill(asks++ ? answer({ questions: [] }) : answer({}, 502));
  });
  await signIn(page);
  const chat = await make(page);
  await expect(chat.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
  // 다른 요청을 묻는 중에 멈춰도 처음 요청의 키는 남는다.
  const input = chat.getByLabel("바꾸고 싶은 점");
  await input.fill(other);
  await input.press("Enter");
  await expect(chat.getByText("어디에 있나요?")).toBeVisible();
  await chat.getByRole("button", { name: /위치 답하기/ }).click();
  await expect(chat.getByText(/만들기를 멈췄어요/)).toBeVisible();
  await input.fill(demo.a.prompt);
  await input.press("Enter");
  await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  expect(asks).toBe(1);
  expect(sent).toHaveLength(2);
  expect(sent[1]).toEqual(sent[0]);
  expect(jobs[1]).toBe(jobs[0]);
});

for (const last of ["다음", "바로 만들기"])
  test("먼저 묻기 · 이전으로 저장한 긴 답도 " + last + "에서 2,000자를 넘으면 보내지 않는다", async ({ page }) => {
    const { chat, starts, button } = await askedFirst(page, {
      questions: [
        { id: "q1", label: "강의", text: "어떤 강의인가요?", type: "text" },
        { id: "q2", label: "대상", text: "누구에게 강의하나요?", type: "text" },
      ],
    });
    await button("건너뛰기").click();
    const input = chat.getByLabel("대상 답", { exact: true });
    await input.fill("가".repeat(2_000));
    await button("이전").click();
    if (last === "다음") await button("건너뛰기").click();
    await button(last).click();
    await expect(chat.getByText(/글이 너무 길어요/)).toBeVisible();
    expect(starts).toEqual([]);
    // 답은 남아 있어 줄여서 이어 갈 수 있다.
    if (last === "바로 만들기") await button("건너뛰기").click();
    await expect(input).toHaveValue("가".repeat(2_000));
    await input.fill("직장인");
    await input.press("Enter");
    await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
    expect(starts).toEqual([{ prompt: demo.a.prompt + "\n\n- 대상: 직장인", asked: true, version: 0 }]);
  });

const askKept = (page: Page) => page.evaluate(() => sessionStorage.getItem("grigo-ask"));
// 만들기 전 질문 카드 위의 말
const BEFORE = "만들기 전에 몇 가지만 알려 주세요.";
const QUESTIONS = [
  { id: "q1", label: "강의", text: "어떤 강의인가요?", options: ["파이썬 교육"], type: "text" },
  { id: "q2", label: "대상", text: "누구에게 강의하나요?", options: ["직장인"], type: "text" },
];
const POTTERY = "도자기 공방 사이트를 만들어줘";
// 첫 화면에서 새로 만든다. 이전 초안이 있으면 팝업에서 새로 만들기를 고른다.
async function renewFromHome(page: Page, text: string) {
  await page.evaluate(() => (location.hash = ""));
  const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
  await prompt.fill(text);
  await prompt.press("Enter");
  await page
    .getByRole("alertdialog", { name: "새로 만들까요?" })
    .getByRole("button", { name: "새로 만들기" })
    .click();
}

test("먼저 묻기 · 답하다 새로고침해도 이어서 만든다", async ({ page }) => {
  const { chat, asks, starts, button } = await askedFirst(page);
  const input = chat.getByLabel("대상 답", { exact: true });
  const mine = (text: string) => chat.locator(".g-me", { hasText: text });
  await button("파이썬 교육").click();
  await input.fill("퇴근한");
  for (let i = 0; i < 2; i++) {
    await page.reload();
    await expect(chat.getByText("2/3")).toBeVisible();
    await expect(mine(demo.a.prompt)).toBeVisible();
    await expect(mine("파이썬 교육")).toBeVisible();
    await expect(input).toHaveValue("퇴근한");
  }
  await button("이전").click();
  await button("영어 회화").click();
  await expect(chat.getByText("2/3")).toBeVisible();
  await page.reload();
  await expect(chat.getByText("2/3")).toBeVisible();
  await expect(mine("영어 회화")).toBeVisible();
  await expect(input).toHaveValue("퇴근한");
  await input.fill("퇴근한 직장인");
  await input.press("Enter");
  await button("건너뛰기").click();
  await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  expect(asks).toEqual([demo.a.prompt]);
  expect(starts).toEqual([
    { prompt: demo.a.prompt + "\n\n- 강의: 영어 회화\n- 대상: 퇴근한 직장인", asked: true, version: 0 },
  ]);
  expect(await askKept(page)).toBeNull();
});

test("먼저 묻기 · 질문을 찾는 중 새로고침하면 요청을 돌려놓는다", async ({ page }) => {
  let asks = 0;
  const starts: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/generations")) starts.push(r.url());
  });
  await signIn(page);
  // 답하지 않는다.
  await page.route(ASK_FIRST, () => {
    asks++;
  });
  const chat = await make(page);
  const input = chat.getByLabel("바꾸고 싶은 점");
  await expect.poll(() => asks).toBe(1);
  for (let i = 0; i < 2; i++) {
    await page.reload();
    await expect(input).toHaveValue(demo.a.prompt);
    await expect(chat.getByText(/만들기를 멈췄어요/)).toBeVisible();
  }
  // 끊긴 요청이 뒤늦게 생성으로 이어지지 않는다.
  await page.waitForTimeout(1000);
  expect(asks).toBe(1);
  expect(starts).toEqual([]);
  await page.unroute(ASK_FIRST);
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: QUESTIONS })));
  await input.press("Enter");
  await expect(chat.getByText("1/2")).toBeVisible();
});

test("먼저 묻기 · 새로고침해도 이전 초안이 그대로 있고 잠긴다", async ({ page }) => {
  const { chat, held, ask, title, retitle, button } = await drafted(page);
  held.on = false;
  // 실제 서버처럼 같은 내용을 다시 저장하면 version을 올리지 않는다.
  let last = "";
  await page.route(DRAFT, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const body = route.request().postDataJSON();
    const next = JSON.stringify([body.jobId, body.spec]);
    const version = body.version + (next === last ? 0 : 1);
    last = next;
    return route.fulfill(answer({ ...body, version, savedAt: new Date().toISOString() }));
  });
  const stored = () =>
    page.evaluate(() => ["grigo-draft", "grigo-version"].map((k) => sessionStorage.getItem(k)));
  // 만든 직후의 저장이 아니라 고친 제목의 저장을 기다린다.
  const save = page.waitForResponse(
    (r) => DRAFT.test(r.url()) && !!r.request().postData()?.includes("이전 초안"),
  );
  await retitle("이전 초안");
  const { version } = await (await save).json();
  await expect(title).toContainText("이전 초안");
  await expect.poll(async () => (await stored())[1]).toBe(String(version));
  const before = await stored();
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: QUESTIONS })));
  await renewFromHome(page, POTTERY);
  await button("파이썬 교육").click();
  await expect(chat.getByText("2/2")).toBeVisible();
  await page.reload();
  await expect(chat.getByText("2/2")).toBeVisible();
  await expect(title).toContainText("이전 초안");
  await expect(button("공개하기")).toBeDisabled();
  await expect(button("사이트 이름 변경")).toBeDisabled();
  await expect(button("되돌리기")).toBeHidden();
  await page.waitForTimeout(1500);
  expect(await stored()).toEqual(before);
  // 멈추면 요청을 돌려놓고, 그 뒤에는 질문을 되살리지 않는다.
  await chat.getByRole("button", { name: /대상 답하기/ }).click();
  await expect(ask).toHaveValue(POTTERY);
  await expect(title).toContainText("이전 초안");
  await expect(button("공개하기")).toBeEnabled();
  await page.reload();
  await expect(title).toContainText("이전 초안");
  await expect(button("공개하기")).toBeEnabled();
  await expect(chat.getByText(BEFORE)).toHaveCount(0);
  // 질문을 찾는 중에 새로고침해도 이전 초안은 남는다.
  let asks = 0;
  await page.unroute(ASK_FIRST);
  await page.route(ASK_FIRST, () => {
    asks++;
  });
  await renewFromHome(page, POTTERY);
  await expect.poll(() => asks).toBe(1);
  await page.reload();
  await expect(ask).toHaveValue(POTTERY);
  await expect(title).toContainText("이전 초안");
  await ask.press("Enter");
  await expect(page.getByRole("alertdialog", { name: "새로 만들까요?" })).toBeVisible();
});

test("먼저 묻기 · 접수 응답을 받기 전에 새로고침하면 돌려놓고, 그대로 보내면 하나만 만든다", async ({ page }) => {
  const sent: { key: string; body: string | null; job: string }[] = [];
  await signIn(page);
  await page.route("**/generations", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const first = !sent.length;
    const response = await route.fetch({ postData: legacyAIBody(route) });
    sent.push({
      key: route.request().headers()["idempotency-key"],
      body: route.request().postData(),
      job: (await response.json()).jobId,
    });
    // 첫 요청은 서버에 닿지만 화면은 접수 응답을 받지 못한다.
    if (!first) await route.fulfill({ response });
  });
  const chat = await make(page);
  await expect.poll(() => sent.length).toBe(1);
  await page.reload();
  const input = chat.getByLabel("바꾸고 싶은 점");
  await expect(input).toHaveValue(demo.a.prompt);
  await expect(chat.getByText(/만들기를 멈췄어요/)).toBeVisible();
  // 스스로 다시 보내지 않는다.
  await page.waitForTimeout(1000);
  expect(sent).toHaveLength(1);
  await input.press("Enter");
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  expect(sent).toHaveLength(2);
  expect(sent[1]).toEqual(sent[0]);
  expect(await job(page)).toBe(sent[0].job);
  expect(await askKept(page)).toBeNull();
});

test("먼저 묻기 · 로그인이 풀렸다가 같은 계정이면 이어 가고 다른 계정이면 지운다", async ({ page }) => {
  const { chat, button } = await askedFirst(page);
  await button("파이썬 교육").click();
  await expect(chat.getByText("2/3")).toBeVisible();
  await page.route("**/v1/auth/me", (route) => route.fulfill({ status: 500 }));
  await page.reload();
  await expect(page.getByRole("heading", { name: "로그인 상태를 확인하지 못했어요" })).toBeVisible();
  await page.unroute("**/v1/auth/me");
  await page.getByRole("button", { name: "다시 시도" }).click();
  await expect(chat.getByText("2/3")).toBeVisible();
  await page.context().clearCookies();
  await page.reload();
  await expect(page).toHaveURL(/#login$/);
  await expect(page.getByText(demo.a.prompt)).toHaveCount(0);
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  await expect(chat.getByText("2/3")).toBeVisible();
  expect(await askKept(page)).not.toBeNull();
  await signIn(page, "kakao");
  expect(await askKept(page)).toBeNull();
  await expect(page.getByText(demo.a.prompt)).toHaveCount(0);
});

test("먼저 묻기 · 끝난 요청은 되살리지 않는다", async ({ page }) => {
  const reply: { questions?: object[]; errorCode?: string } = {};
  const { chat, button } = await askedFirst(page, reply);
  const input = chat.getByLabel("바꾸고 싶은 점");
  const publishable = page.getByRole("banner").getByRole("button", { name: "공개하기", exact: true });
  const gone = async () => {
    expect(await askKept(page)).toBeNull();
    await page.reload();
    await expect(input).toBeVisible();
    await expect(chat.getByText(BEFORE)).toHaveCount(0);
  };
  // 멈춤
  await button("파이썬 교육").click();
  await chat.getByRole("button", { name: /대상 답하기/ }).click();
  await expect(input).toHaveValue(demo.a.prompt);
  await gone();
  // 접수
  await input.fill(demo.a.prompt);
  await input.press("Enter");
  await button("바로 만들기").click();
  await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  await gone();
  await expect(publishable).toBeEnabled();
  // 페이지 요청이 아님
  Object.assign(reply, { questions: [], errorCode: "NOT_PAGE_REQUEST" });
  await renewFromHome(page, "현재 모델은?");
  await expect(chat.getByText(/저는 페이지를 만드는 일을 도와드려요/)).toBeVisible();
  await gone();
  await expect(publishable).toBeEnabled();
  // 로그아웃
  delete reply.questions;
  delete reply.errorCode;
  await renewFromHome(page, POTTERY);
  await expect(chat.getByText("1/3")).toBeVisible();
  await page.getByRole("button", { name: "Demo Founder" }).click();
  await page.getByRole("button", { name: "로그아웃" }).click();
  await expect(page.getByRole("button", { name: "로그인", exact: true })).toBeVisible();
  expect(await askKept(page)).toBeNull();
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  await expect(chat).toBeVisible();
  await expect(chat.getByText(BEFORE)).toHaveCount(0);
});

test("먼저 묻기 · 깨진 값은 버리고, 질문만 깨졌으면 요청을 돌려놓는다", async ({ page }) => {
  await signIn(page);
  const keep = async (value: string) => {
    await page.evaluate((value) => sessionStorage.setItem("grigo-ask", value), value);
    await page.reload();
    await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  };
  await keep("{깨진");
  await expect(page.getByLabel("어떤 홈페이지를 만들고 싶으세요?")).toHaveValue("");
  await keep(JSON.stringify({ text: "카페", list: [] }));
  await page.goto("http://127.0.0.1:3000/#make");
  await expect(page.getByLabel("바꾸고 싶은 점")).toHaveValue("카페");
});

// 작업공간이 없는 새 계정으로 첫 화면을 연다. 작업공간 열기는 site가 답한다.
async function newAccount(page: Page, site: (route: Route) => unknown) {
  await signIn(page);
  await page.route("**/v1/auth/me", (route) =>
    route.fulfill(answer({ userId: "none", provider: "google", name: "새 계정", profileImageUrl: null, siteId: null })),
  );
  await page.route("**/v1/auth/site", site);
  await page.reload();
  await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
}

test("먼저 묻기 · 새 계정의 작업공간을 여는 중 새로고침하면 요청을 돌려놓는다", async ({ page }) => {
  let opened = 0;
  const starts: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/generations")) starts.push(r.url());
  });
  // 답하지 않는다.
  await newAccount(page, () => {
    opened++;
  });
  const chat = await make(page);
  await expect.poll(() => opened).toBe(1);
  await page.reload();
  await expect(chat.getByLabel("바꾸고 싶은 점")).toHaveValue(demo.a.prompt);
  await expect(chat.getByText(/만들기를 멈췄어요/)).toBeVisible();
  await page.waitForTimeout(1000);
  expect(opened).toBe(1);
  expect(starts).toEqual([]);
});

test("먼저 묻기 · 남은 저장을 기다리는 중 새로고침하면 합친 요청을 돌려놓는다", async ({ page }) => {
  const { chat, held, ask, title, retitle, button } = await drafted(page);
  held.on = false;
  const starts: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/generations")) starts.push(r.url());
  });
  // 첫 저장은 실패해 다시 저장을 기다린다. 만들기 직전의 저장에는 답하지 않는다.
  let saves = 0;
  await page.route(DRAFT, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    if (++saves === 1) return route.fulfill(answer({}, 500));
  });
  await retitle("저장 전 제목");
  await expect.poll(() => saves).toBe(1);
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: QUESTIONS })));
  await renewFromHome(page, POTTERY);
  await button("파이썬 교육").click();
  await button("바로 만들기").click();
  await expect.poll(() => saves).toBe(2);
  await page.reload();
  await expect(ask).toHaveValue(POTTERY + "\n\n- 강의: 파이썬 교육");
  await expect(title).toContainText("저장 전 제목");
  await page.waitForTimeout(1000);
  expect(starts).toEqual([]);
});

test("먼저 묻기 · 연결이 안 되면 요청을 돌려놓는다", async ({ page }) => {
  let starts = 0;
  await signIn(page);
  await page.route(ASK_FIRST, (route) => route.abort());
  await page.route("**/generations", (route) => {
    starts++;
    return route.abort();
  });
  const chat = await make(page);
  const input = chat.getByLabel("바꾸고 싶은 점");
  // 묻지 못하면 바로 만들고, 만들지 못하면 요청을 돌려놓는다.
  await expect(chat.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
  await expect(input).toHaveValue(demo.a.prompt);
  expect(starts).toBe(1);
  expect(await askKept(page)).toBeNull();
  // 새 계정의 작업공간을 열지 못해도 같다.
  await newAccount(page, (route) => route.abort());
  await make(page);
  await expect(chat.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
  await expect(input).toHaveValue(demo.a.prompt);
  expect(starts).toBe(1);
  expect(await askKept(page)).toBeNull();
});

test("먼저 묻기 · 첨부를 올리는 중 새로고침하면 요청을 돌려놓고, 그대로 보내면 묻는다", async ({ page }) => {
  await signIn(page);
  const sent = creations(page);
  let uploads = 0;
  // 답하지 않는다.
  await page.route(/\/files\?/, () => {
    uploads++;
  });
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: QUESTIONS })));
  await page.locator('input[type="file"]').setInputFiles({
    name: "소개.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("수요일 도자기 수업"),
  });
  const chat = await make(page);
  const input = chat.getByLabel("바꾸고 싶은 점");
  await expect.poll(() => uploads).toBe(1);
  for (let i = 0; i < 2; i++) {
    await page.reload();
    await expect(input).toHaveValue(demo.a.prompt);
    await expect(chat.getByText(/만들기를 멈췄어요/)).toBeVisible();
  }
  await page.waitForTimeout(1000);
  expect(uploads).toBe(1);
  expect(sent).toEqual([]);
  await input.press("Enter");
  await expect(chat.getByText("1/2")).toBeVisible();
  expect(sent).toEqual(["questions"]);
});

// 서버에만 이전 초안이 있는 상태. 실제 서버에 초안을 저장한 뒤 탭을 비우고, 조회가 실패하는 동안 새로 만든다.
// 탭을 연 뒤 다른 기기에서 만든 초안이다. 처음 확인할 때는 없고(404), check.status를 0으로 바꾸면 서버의 초안이 보인다.
async function onServer(page: Page) {
  const here = await savedDraft(page);
  const done = here.saved("이전 초안");
  await here.retitle("이전 초안");
  await done;
  const check = { status: 404 };
  await page.route(DRAFT, (route) =>
    route.request().method() === "GET" && check.status
      ? route.fulfill(answer({}, check.status))
      : route.fallback(),
  );
  await page.evaluate(() => {
    sessionStorage.clear();
    location.hash = "";
  });
  await page.reload();
  await expect(page.getByRole("button", { name: /계정 메뉴$/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "보내기" })).toBeEnabled();
  const starts: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/generations")) starts.push(r.url());
  });
  // 초안이 탭에 없어 묻지 않고 새로 만들기 시작한다.
  async function start() {
    const prompt = page.getByLabel("어떤 홈페이지를 만들고 싶으세요?");
    await prompt.fill(POTTERY);
    await prompt.press("Enter");
  }
  const button = (name: string) => here.chat.getByRole("button", { name, exact: true });
  return { ...here, check, starts, start, button };
}

test("먼저 묻기 · 서버에만 이전 초안이 있으면 질문을 찾는 중 새로고침해도 연다", async ({ page }) => {
  const { check, starts, start, ask, title } = await onServer(page);
  let asks = 0;
  // 답하지 않는다.
  await page.route(ASK_FIRST, () => {
    asks++;
  });
  await start();
  await expect.poll(() => asks).toBe(1);
  check.status = 0;
  await page.reload();
  await expect(ask).toHaveValue(POTTERY);
  await expect(title).toContainText("이전 초안");
  await page.unroute(ASK_FIRST);
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: QUESTIONS })));
  await ask.press("Enter");
  await expect(page.getByRole("alertdialog", { name: "새로 만들까요?" })).toBeVisible();
  expect(starts).toEqual([]);
});

test("먼저 묻기 · 서버에만 이전 초안이 있으면 답하다 새로고침해도 연다", async ({ page }) => {
  const { chat, check, start, ask, title, button } = await onServer(page);
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: QUESTIONS })));
  await start();
  await button("파이썬 교육").click();
  await expect(chat.getByText("2/2")).toBeVisible();
  check.status = 0;
  await page.reload();
  await expect(chat.getByText("2/2")).toBeVisible();
  await expect(chat.locator(".g-me", { hasText: "파이썬 교육" })).toBeVisible();
  await expect(title).toContainText("이전 초안");
  await chat.getByRole("button", { name: /대상 답하기/ }).click();
  await expect(ask).toHaveValue(POTTERY);
  await expect(title).toContainText("이전 초안");
});

test("먼저 묻기 · 새로고침 뒤 초안 조회가 실패해도 요청을 지우지 않고, 되면 초안과 함께 돌려놓는다", async ({ page }) => {
  const { chat, check, starts, start, ask, title } = await onServer(page);
  let asks = 0;
  await page.route(ASK_FIRST, () => {
    asks++;
  });
  await start();
  await expect.poll(() => asks).toBe(1);
  check.status = 500;
  await page.reload();
  // 초안이 있는지 모르는 동안에는 새로 만들 수 없게 화면을 열지 않는다.
  await expect(page.getByText(FINDING)).toBeVisible();
  await expect(chat).toHaveCount(0);
  expect(JSON.parse((await askKept(page))!)).toEqual({ text: POTTERY });
  check.status = 0;
  await expect(ask).toHaveValue(POTTERY);
  await expect(title).toContainText("이전 초안");
  expect(asks).toBe(1);
  expect(starts).toEqual([]);
});

test("먼저 묻기 · 이전 초안 조회가 늦으면 기다렸다가 이어서 만들고, 만든 결과를 덮지 않는다", async ({ page }) => {
  const { chat, check, starts, start, title, retitle, saved, button } = await onServer(page);
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: QUESTIONS })));
  await start();
  await expect(chat.getByText("1/2")).toBeVisible();
  check.status = 0;
  // 새로고침 뒤 첫 조회는 이전 초안을 받아 둔 채 붙잡는다.
  let release = () => {},
    held = false;
  const gate = new Promise<void>((done) => (release = done));
  await page.route(DRAFT, async (route) => {
    if (route.request().method() !== "GET" || held) return route.fallback();
    held = true;
    const response = await route.fetch();
    await gate;
    await route.fulfill({ response });
  });
  await page.reload();
  await expect.poll(() => held).toBe(true);
  // 초안이 있는지 알기 전에는 답을 마쳐 만들 수 없다.
  await expect(page.getByText(FINDING)).toBeVisible();
  await expect(chat).toHaveCount(0);
  expect(await askKept(page)).not.toBeNull();
  expect(starts).toEqual([]);
  release();
  await expect(chat.getByText("1/2")).toBeVisible();
  await expect(title).toContainText("이전 초안");
  // 만든 결과와 version을 맞추는 조회
  const synced = page.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "GET");
  await button("파이썬 교육").click();
  await button("직장인").click();
  await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  const { version } = await (await synced).json();
  // 모의 생성은 요청 문장을 제목으로 쓴다.
  await expect(title).toContainText(POTTERY);
  await page.waitForTimeout(1000);
  await expect(title).toContainText(POTTERY);
  await expect(title).not.toContainText("이전 초안");
  const done = saved("새로 고친 제목");
  const sent = page.waitForRequest((r) => DRAFT.test(r.url()) && r.method() === "POST");
  await retitle("새로 고친 제목");
  expect((await sent).postDataJSON().version).toBe(version);
  await done;
  await expect(page.getByRole("button", { name: "이 창 내용 쓰기" })).toHaveCount(0);
});

test("먼저 묻기 · 답하다 새로고침했는데 초안을 확인하지 못하면 만들지 않고, 다시 시도하면 이어 간다", async ({ page }) => {
  const { chat, check, start, ask, title, button } = await onServer(page);
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: QUESTIONS })));
  await start();
  await button("파이썬 교육").click();
  await expect(chat.getByText("2/2")).toBeVisible();
  await chat.getByLabel("대상 답", { exact: true }).fill("퇴근한");
  await expect.poll(async () => JSON.parse((await askKept(page))!).input).toBe("퇴근한");
  const before = await askKept(page);
  const sent = creations(page);
  check.status = 503;
  await page.clock.install();
  await page.reload();
  const failed = page.getByRole("heading", { name: NOT_OPENED });
  await giveUp(page, failed);
  await expect(chat).toHaveCount(0);
  expect(await askKept(page)).toBe(before);
  // 첫 화면에서도 새로 만들 수 없다.
  await page.evaluate(() => (location.hash = ""));
  await expect(page.locator(".g-home-error")).toHaveText(NOT_FOUND_OUT);
  await expect(page.getByRole("button", { name: "보내기" })).toBeDisabled();
  await page.evaluate(() => (location.hash = "make"));
  check.status = 0;
  await page.getByRole("button", { name: "다시 시도" }).click();
  await expect(async () => {
    await page.clock.runFor(1_000);
    await expect(chat.getByText("2/2")).toBeVisible({ timeout: 200 });
  }).toPass();
  await expect(chat.locator(".g-me", { hasText: "파이썬 교육" })).toBeVisible();
  await expect(chat.getByLabel("대상 답", { exact: true })).toHaveValue("퇴근한");
  await expect(title).toContainText("이전 초안");
  expect(sent).toEqual([]);
  await button("바로 만들기").click();
  await expect(chat.getByText(/첫 화면이 완성됐어요/)).toBeVisible();
  expect(sent).toEqual(["generations"]);
  await expect(ask).toHaveValue("");
  expect(await askKept(page)).toBeNull();
});

test("먼저 묻기 · 초안을 확인하는 중 로그아웃하면 늦은 응답이 와도 되살리지 않는다", async ({ page }) => {
  const { chat, check, start } = await onServer(page);
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: QUESTIONS })));
  await start();
  await expect(chat.getByText("1/2")).toBeVisible();
  check.status = 0;
  let release = () => {},
    held = false;
  const gate = new Promise<void>((done) => (release = done));
  await draftReply(page, async (route) => {
    held = true;
    const response = await route.fetch();
    await gate;
    await route.fulfill({ response });
  });
  await page.reload();
  await expect.poll(() => held).toBe(true);
  await page.evaluate(() => (location.hash = ""));
  await page.getByRole("button", { name: /계정 메뉴$/ }).click();
  await page.getByRole("button", { name: "로그아웃" }).click();
  await expect(page.getByRole("button", { name: "로그인", exact: true })).toBeVisible();
  const late = page.waitForResponse((r) => DRAFT.test(r.url()) && r.request().method() === "GET");
  release();
  await (await late).finished();
  await page.waitForTimeout(500);
  expect(
    await page.evaluate(() => ["grigo-ask", "grigo-draft", "grigo-version"].map((k) => sessionStorage.getItem(k))),
  ).toEqual([null, null, null]);
  await expect(page.getByText(POTTERY)).toHaveCount(0);
});

// 서버에만 있는 이전 초안이 질문을 찾는 중 새로고침한 뒤에 늦게 열린 상태
async function openedLate(page: Page) {
  const here = await onServer(page);
  let asks = 0;
  // 답하지 않는다.
  await page.route(ASK_FIRST, () => {
    asks++;
  });
  await here.start();
  await expect.poll(() => asks).toBe(1);
  here.check.status = 500;
  await page.reload();
  await expect(page.getByText(FINDING)).toBeVisible();
  expect(await askKept(page)).not.toBeNull();
  here.check.status = 0;
  await expect(here.ask).toHaveValue(POTTERY);
  await expect(here.title).toContainText("이전 초안");
  await expect.poll(() => askKept(page)).toBeNull();
  return here;
}

test("먼저 묻기 · 늦게 열린 이전 초안을 채팅으로 고치다 새로고침하면 고치기가 이어진다", async ({ page }) => {
  const { chat, ask, title, retitle, saved } = await openedLate(page);
  const pending = () => page.evaluate(() => sessionStorage.getItem("grigo-edit"));
  await page.route(POLL, (route) => route.fulfill(answer({ jobId: "held", status: "running" })));
  // 만들지 못한 화면에서는 고른 부분이 있어야 새로 만들지 않고 고친다.
  await title.click();
  await ask.fill("새 제목");
  await ask.press("Enter");
  await expect.poll(pending).not.toBeNull();
  await page.reload();
  await expect(title.locator(".g-frame")).toBeVisible();
  await page.unroute(POLL);
  await expect(chat.getByText("제목을 바꿨어요.")).toBeVisible();
  await expect(title).toContainText("새 제목");
  await expect(ask).toHaveValue("");
  await expect(chat.getByText(POTTERY)).toHaveCount(0);
  await expect(chat.getByText(/만들기를 멈췄어요/)).toHaveCount(0);
  const done = saved("이어서 고친 제목");
  await retitle("이어서 고친 제목");
  await done;
  await expect(page.getByRole("alertdialog", { name: CONFLICT })).toHaveCount(0);
});

test("먼저 묻기 · 늦게 열린 이전 초안을 고치거나 공개한 뒤 새로고침해도 그대로다", async ({ page }) => {
  const { chat, ask, title, retitle, saved } = await openedLate(page);
  async function restored() {
    await page.reload();
    await expect(title).toContainText("직접 고친 제목");
    await expect(ask).toHaveValue("");
    await expect(chat.getByText(POTTERY)).toHaveCount(0);
    await expect(chat.getByText(/만들기를 멈췄어요/)).toHaveCount(0);
  }
  const done = saved("직접 고친 제목");
  await retitle("직접 고친 제목");
  await done;
  await restored();
  await publish(page);
  // 새로고침한 뒤의 공개 상태는 실제 이력에서 되살린다.
  await page.unroute(HISTORY);
  await restored();
  await expect(page.getByRole("banner").getByRole("button", { name: "공개 내리기", exact: true })).toBeEnabled();
});

for (const status of [429, 503])
  test(`먼저 묻기 · 접수를 기다리다 새로고침해 다시 보낸 요청이 ${status}이어도 이전 초안이 남는다`, async ({ page }) => {
    const { chat, check, starts, start, ask, title, open } = await onServer(page);
    const requests = generations(page);
    let sent = 0;
    await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: [] })));
    await page.route("**/generations", (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      // 첫 요청은 서버에 보내지 않고 답도 하지 않는다.
      if (sent++) return route.fulfill(answer({}, status));
    });
    await start();
    await expect.poll(() => sent).toBe(1);
    check.status = 0;
    await page.reload();
    await expect(ask).toHaveValue(POTTERY);
    await expect(title).toContainText("이전 초안");
    await expect.poll(() => askKept(page)).toBeNull();
    await page.waitForTimeout(1000);
    expect(starts).toHaveLength(1);
    const refused = chat.getByText(status === 429 ? /작업이 많아요/ : /사이트를 만들지 못했어요/);
    await resend(page, ask);
    await expect(refused).toHaveCount(1);
    await expect(ask).toHaveValue(POTTERY);
    await expect(title).toContainText("이전 초안");
    await resend(page, ask);
    await expect(refused).toHaveCount(2);
    expect(starts).toHaveLength(3);
    // 결과를 모르던 첫 요청은 같은 키로 간다. 429로 거절된 키는 버리고 503은 남긴다.
    expect(requests[1]).toEqual(requests[0]);
    if (status === 429) {
      // 거절된 뒤의 새 요청은 지금 초안의 version으로 간다.
      const { version } = requests[2].body;
      expect(requests[2].body).toEqual({ ...requests[0].body, version });
      expect(requests[2].key).not.toBe(requests[1].key);
    } else expect(requests[2]).toEqual(requests[1]);
    const other = await open();
    await expect(other.locator('[data-block="title"]')).toContainText("이전 초안");
  });

test("먼저 묻기 · 답하다 새로고침한 뒤 늦은 첫 조회를 기다려 멈추고 고치면 덮지 않는다", async ({ page }) => {
  const { chat, check, start, title, retitle, saved, button } = await onServer(page);
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: QUESTIONS })));
  await start();
  await button("파이썬 교육").click();
  await expect(chat.getByText("2/2")).toBeVisible();
  check.status = 0;
  // 새로고침 뒤 첫 조회는 이전 초안을 받아 둔 채 붙잡는다.
  let release = () => {},
    held = false;
  const gate = new Promise<void>((done) => (release = done));
  await page.route(DRAFT, async (route) => {
    if (route.request().method() !== "GET" || held) return route.fallback();
    held = true;
    const response = await route.fetch();
    await gate;
    await route.fulfill({ response });
  });
  await page.reload();
  await expect.poll(() => held).toBe(true);
  await expect(page.getByText(FINDING)).toBeVisible();
  await expect(chat).toHaveCount(0);
  release();
  await expect(chat.getByText("2/2")).toBeVisible();
  await chat.getByRole("button", { name: /대상 답하기/ }).click();
  await expect(title).toContainText("이전 초안");
  const done = saved("멈춘 뒤 고친 제목");
  await retitle("멈춘 뒤 고친 제목");
  const { version } = await (await done).json();
  await page.waitForTimeout(1000);
  await expect(title).toContainText("멈춘 뒤 고친 제목");
  const next = saved("한 번 더 고친 제목");
  const sent = page.waitForRequest((r) => DRAFT.test(r.url()) && r.method() === "POST");
  await retitle("한 번 더 고친 제목");
  expect((await sent).postDataJSON().version).toBe(version);
  await next;
  await expect(page.getByRole("alertdialog", { name: CONFLICT })).toHaveCount(0);
});

test("먼저 묻기 · 접수됐는지 모르는 요청을 다시 보내다 새로고침해도 그대로 보내면 묻지 않고 같은 본문과 키로 간다", async ({ page }) => {
  const sent: { body: object; key: string }[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/generations"))
      sent.push({ body: r.postDataJSON(), key: r.headers()["idempotency-key"] });
  });
  const jobs: string[] = [];
  await page.route("**/generations", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const response = await route.fetch({ postData: legacyAIBody(route) });
    jobs.push((await response.json()).jobId);
    // 서버는 접수하지만 첫 응답은 끊기고, 다시 보낸 것의 응답은 오지 않는다.
    if (jobs.length === 1) return route.abort();
    if (jobs.length > 2) return route.fulfill({ response });
  });
  let asks = 0;
  await page.route(ASK_FIRST, (route) => {
    asks++;
    return route.fulfill(answer({ questions: [] }));
  });
  await signIn(page);
  const chat = await make(page);
  await expect(chat.getByText(/사이트를 만들지 못했어요/)).toBeVisible();
  await chat.getByLabel("바꾸고 싶은 점").press("Enter");
  await expect.poll(() => jobs.length).toBe(2);
  await page.reload();
  const input = chat.getByLabel("바꾸고 싶은 점");
  await expect(input).toHaveValue(demo.a.prompt);
  await page.waitForTimeout(1000);
  expect(sent).toHaveLength(2);
  await input.press("Enter");
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  expect(asks).toBe(1);
  expect(sent).toHaveLength(3);
  expect(sent[1]).toEqual(sent[0]);
  expect(sent[2]).toEqual(sent[0]);
  expect(new Set(jobs).size).toBe(1);
  expect(await job(page)).toBe(jobs[0]);
  expect(await askKept(page)).toBeNull();
});

// 보낸 생성 요청의 본문과 키
function generations(page: Page) {
  const sent: { body: { prompt: string; asked?: boolean; version?: number }; key: string }[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/generations"))
      sent.push({ body: r.postDataJSON(), key: r.headers()["idempotency-key"] });
  });
  return sent;
}
// 돌려놓은 요청을 그대로 보낸다. 이전 초안이 있으면 새로 만들기 전에 묻는다.
async function resend(page: Page, ask: Locator) {
  await ask.press("Enter");
  await page
    .getByRole("alertdialog", { name: "새로 만들까요?" })
    .getByRole("button", { name: "새로 만들기" })
    .click();
}
const SERVER_DRAFT = "http://127.0.0.1:8000/v1/sites/founder-a/draft";
const AS_A = { Authorization: "Bearer dev-a" };
const draftNow = async (request: APIRequestContext) =>
  (await request.get(SERVER_DRAFT, { headers: AS_A })).json();
const titleNow = async (request: APIRequestContext): Promise<string> =>
  (await draftNow(request)).spec.blocks[0].text;
// 다른 창이 서버의 초안 제목을 고쳐 저장한다.
async function editElsewhere(request: APIRequestContext, text: string) {
  const { savedAt, ...draft } = await draftNow(request);
  draft.spec.blocks[0].text = text;
  const response = await request.post(SERVER_DRAFT, { headers: AS_A, data: draft });
  expect(response.ok()).toBe(true);
}
// 이 뒤의 초안 저장은 풀어 줄 때까지 붙잡는다. 되살린 화면의 자동 저장이 보내기보다 먼저 묻지 않게 한다.
async function holdSaves(page: Page) {
  let release = () => {};
  const gate = new Promise<void>((done) => (release = done));
  await page.route(DRAFT, async (route) => {
    if (route.request().method() === "POST") await gate;
    await route.fallback();
  });
  return release;
}
// 이 탭과 서버에 "이전 초안"이 있는 상태
async function withPrevious(page: Page) {
  const here = await savedDraft(page);
  const done = here.saved("이전 초안");
  await here.retitle("이전 초안");
  await done;
  await page.route(ASK_FIRST, (route) => route.fulfill(answer({ questions: [] })));
  // 서버가 접수한 만들기
  const accepted: string[] = [];
  page.on("response", (r) => {
    if (r.request().method() === "POST" && r.url().endsWith("/generations") && r.status() === 202)
      accepted.push(r.url());
  });
  return { ...here, sent: generations(page), accepted };
}
const ELSEWHERE = "다른 창에서 고침";
// 되살린 화면은 스스로 보내지 않고, 그대로 보내면 서버가 접수하지 않아 충돌을 묻는다.
async function asksBeforeResend(
  page: Page,
  request: APIRequestContext,
  { ask, sent, accepted, release }: { ask: Locator; sent: object[]; accepted: string[]; release: () => void },
) {
  const before = sent.length;
  await expect(ask).toHaveValue(POTTERY);
  await page.waitForTimeout(1000);
  expect(sent).toHaveLength(before);
  await resend(page, ask);
  release();
  await expect(page.getByRole("alertdialog", { name: CONFLICT })).toBeVisible();
  await expect(ask).toHaveValue(POTTERY);
  await page.waitForTimeout(1000);
  // 결과를 모르는 요청은 처음과 같은 키와 본문으로 한 번만 확인한다.
  expect(sent.length).toBeLessThanOrEqual(before + 1);
  if (sent.length > before) expect(sent[before]).toEqual(sent[0]);
  expect(accepted).toEqual([]);
  expect(await titleNow(request)).toBe(ELSEWHERE);
}

test("다시 보내기 · 접수를 기다리다 새로고침한 뒤 그대로 보내면 다른 창의 저장을 먼저 묻는다", async ({ page, request }) => {
  const { ask, sent, accepted } = await withPrevious(page);
  // 서버에 닿지 않고 답도 없다.
  let held = false;
  await page.route("**/generations", (route) => {
    if (held) return route.fallback();
    held = true;
  });
  await renewFromHome(page, POTTERY);
  await expect.poll(() => sent.length).toBe(1);
  await editElsewhere(request, ELSEWHERE);
  const release = await holdSaves(page);
  await page.reload();
  await asksBeforeResend(page, request, { ask, sent, accepted, release });
});

test("다시 보내기 · 저장을 기다리는 중 새로고침해도 다른 창의 저장을 먼저 묻는다", async ({ page, request }) => {
  const { ask, sent, accepted, retitle } = await withPrevious(page);
  await page.route("**/generations", (route) => route.fulfill(answer({}, 503)), { times: 1 });
  await renewFromHome(page, POTTERY);
  await expect(ask).toHaveValue(POTTERY);
  await editElsewhere(request, ELSEWHERE);
  // 이 창에서 고친 것의 저장은 서버에 닿지 않는다.
  let saving = 0,
    stuck = true;
  await page.route(DRAFT, (route) => {
    if (route.request().method() !== "POST" || !stuck) return route.fallback();
    saving++;
  });
  await retitle("이 창에서 고침");
  await expect.poll(() => saving).toBe(1);
  // 고친 제목이 골라져 있어 채팅에서 보내면 고치기가 된다. 첫 화면에서 새로 만든다.
  await renewFromHome(page, POTTERY);
  await expect.poll(async () => JSON.parse((await askKept(page)) ?? "{}").key).toBe(sent[0].key);
  // 다시 보낸 것은 초안 번호가 달라 거절되고, 확인하려던 저장이 붙잡혀 있다.
  await expect.poll(() => sent.length).toBe(2);
  expect(sent[1]).toEqual(sent[0]);
  stuck = false;
  const release = await holdSaves(page);
  await page.reload();
  await asksBeforeResend(page, request, { ask, sent, accepted, release });
});

test("다시 보내기 · 접수가 401이면 같은 계정으로 다시 로그인해도 보내지 않는다", async ({ page, request }) => {
  const { ask, sent, accepted } = await withPrevious(page);
  await page.route(
    "**/generations",
    async (route) => {
      await page.context().clearCookies();
      await route.fulfill(answer({}, 401));
    },
    { times: 1 },
  );
  await renewFromHome(page, POTTERY);
  await expect(page).toHaveURL(/#login$/);
  expect(JSON.parse((await askKept(page))!)).toEqual({ text: POTTERY, asked: true });
  await editElsewhere(request, ELSEWHERE);
  const release = await holdSaves(page);
  await signIn(page);
  await page.goto("http://127.0.0.1:3000/#make");
  await asksBeforeResend(page, request, { ask, sent, accepted, release });
  // 거절된 것을 아는 요청은 저장부터 확인해 보내지 않는다.
  expect(sent).toHaveLength(1);
});

test("다시 보내기 · 생성만 401이고 로그인이 살아 있으면 되풀이해 보내지 않는다", async ({ page }) => {
  const { chat, starts, button } = await askedFirst(page);
  await page.route("**/generations", (route) => route.fulfill(answer({}, 401)));
  await button("바로 만들기").click();
  await expect(chat.getByText(/만들기를 멈췄어요/)).toBeVisible();
  await page.waitForTimeout(1500);
  expect(starts).toHaveLength(1);
  await expect(chat.getByLabel("바꾸고 싶은 점")).toHaveValue(demo.a.prompt);
  expect(JSON.parse((await askKept(page))!)).toEqual({ text: demo.a.prompt, asked: true });
});

test("다시 보내기 · 이전 초안이 없으면 두 번 새로고침해도 요청이 남고 같은 본문과 키로 하나만 만든다", async ({ page }) => {
  const sent = generations(page);
  let asks = 0;
  await page.route(ASK_FIRST, (route) => {
    asks++;
    return route.fulfill(answer({ questions: [] }));
  });
  const jobs: string[] = [];
  let reached = false;
  await page.route("**/generations", async (route) => {
    // 첫 요청은 서버에 닿지 않고 답도 없다.
    if (!reached) {
      reached = true;
      return;
    }
    const response = await route.fetch({ postData: legacyAIBody(route) });
    jobs.push((await response.json()).jobId);
    await route.fulfill({ response });
  });
  await signIn(page);
  const chat = await make(page);
  const input = chat.getByLabel("바꾸고 싶은 점");
  await expect.poll(() => sent.length).toBe(1);
  for (let i = 0; i < 2; i++) {
    await page.reload();
    await expect(input).toHaveValue(demo.a.prompt);
    await expect(chat.getByText(/만들기를 멈췄어요/)).toBeVisible();
    await page.waitForTimeout(1000);
    expect(sent).toHaveLength(1);
  }
  await input.press("Enter");
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  expect(asks).toBe(1);
  expect(sent).toHaveLength(2);
  expect(sent[1]).toEqual(sent[0]);
  expect(jobs).toHaveLength(1);
  expect(await job(page)).toBe(jobs[0]);
  expect(await askKept(page)).toBeNull();
});

for (const choice of ["새로 불러오기", "이 창 내용 쓰기"])
  test(`다시 보내기 · 끝난 작업의 응답을 잃고 새로고침하면 "${choice}"를 고른 뒤에도 작업은 하나다`, async ({ page, request }) => {
    const { chat, ask, title, sent } = await withPrevious(page);
    const jobs: string[] = [];
    await page.route("**/generations", async (route) => {
      const response = await route.fetch();
      jobs.push((await response.json()).jobId);
      // 서버는 접수하지만 첫 응답은 오지 않는다.
      if (jobs.length > 1) await route.fulfill({ response });
    });
    await renewFromHome(page, POTTERY);
    await expect.poll(() => jobs.length).toBe(1);
    // 작업이 끝나 서버의 초안이 새 결과로 바뀐 뒤에 새로고침한다.
    await expect.poll(async () => (await draftNow(request)).jobId).toBe(jobs[0]);
    await page.reload();
    await expect(ask).toHaveValue(POTTERY);
    // 이전 초안의 자동 저장이 서버의 새 결과와 부딪힌다.
    const conflict = page.getByRole("alertdialog", { name: CONFLICT });
    await expect(conflict).toBeVisible();
    expect(sent).toHaveLength(1);
    // 고르기 전에는 서버의 결과와 이 창의 초안이 모두 남아 있다.
    expect(await titleNow(request)).toContain(POTTERY);
    await expect(title).toContainText("이전 초안");
    await conflict.getByRole("button", { name: choice }).click();
    if (choice === "새로 불러오기") await expect(title).toContainText(POTTERY);
    else await expect.poll(() => titleNow(request)).toBe("이전 초안");
    await resend(page, ask);
    await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
    await expect(title).toContainText(POTTERY);
    expect(sent).toHaveLength(2);
    expect(sent[1]).toEqual(sent[0]);
    expect(new Set(jobs).size).toBe(1);
    // 결과를 연 뒤의 자동 저장까지 기다린다.
    await page.waitForTimeout(1500);
    await expect(conflict).toHaveCount(0);
  });

test("다시 보내기 · 새로고침 뒤 고쳐 보내면 새 키이고, 거절되거나 멈춘 뒤에도 새 키다", async ({ page }) => {
  const sent = generations(page);
  let asks = 0;
  await page.route(ASK_FIRST, (route) => {
    asks++;
    return route.fulfill(answer({ questions: [] }));
  });
  let count = 0;
  await page.route("**/generations", (route) => {
    count++;
    // 첫째와 셋째는 서버에 닿지 않고 답도 없다. 둘째는 거절한다.
    if (count === 2) return route.fulfill(answer({}, 429));
    if (count > 3) return route.fallback();
  });
  await signIn(page);
  const chat = await make(page);
  const input = chat.getByLabel("바꾸고 싶은 점");
  await expect.poll(() => sent.length).toBe(1);
  await page.reload();
  await expect(input).toHaveValue(demo.a.prompt);
  await page.waitForTimeout(1000);
  expect(sent).toHaveLength(1);
  const edited = demo.a.prompt + " 조용한 분위기로";
  await input.fill(edited);
  await input.press("Enter");
  await expect(chat.getByText(/작업이 많아요/)).toBeVisible();
  await expect(input).toHaveValue(edited);
  await input.press("Enter");
  await expect.poll(() => sent.length).toBe(3);
  await page.getByRole("button", { name: "만들기 멈추기" }).click();
  await expect(input).toHaveValue(edited);
  await input.press("Enter");
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  expect(asks).toBe(1);
  expect(sent.slice(1).map((s) => s.body.prompt)).toEqual([edited, edited, edited]);
  expect(new Set(sent.map((s) => s.key)).size).toBe(4);
});

test("신청 폼 · 틀린 항목과 바뀐 폼을 알리고, 다시 보내도 같은 번호를 쓴다", async ({ page }) => {
  const form = {
    title: "견적 요청",
    purpose: "견적 안내",
    submitLabel: "요청하기",
    doneMessage: "곧 연락드려요.",
    fields: [
      { id: "phone", type: "phone", label: "연락처", required: true },
      { id: "kind", type: "choice", label: "공사 종류", required: false, options: ["도배", "타일"] },
    ],
  };
  let version = "one";
  await page.route("**/sites/founder-a", (route) =>
    route.fulfill({
      headers: { "access-control-allow-origin": "http://127.0.0.1:3001" },
      json: {
        siteId: "founder-a",
        releaseId: "r-" + version,
        formVersion: version,
        spec: {
          schemaVersion: 1,
          pageType: "landing",
          siteName: "동네 공사",
          form:
            version === "one"
              ? form
              : {
                  ...form,
                  purpose: "방문 일정 안내",
                  fields: [
                    form.fields[0],
                    { ...form.fields[1], options: ["도배", "미장"] },
                    { id: "size", type: "text", label: "평수", required: true },
                  ],
                },
          blocks: [
            { id: "title", type: "heading", text: "집을 고쳐 드려요" },
            { id: "go", type: "button", text: "견적 받기", targetId: "open-apply" },
          ],
        },
      },
    }),
  );
  const sent: { key: string; body: { formVersion: string; answers: Record<string, string>; consent: boolean } }[] = [];
  const answers: ({ status: number; json: unknown } | "offline")[] = [
    { status: 422, json: { detail: { fields: { phone: "전화번호를 확인해 주세요." } } } },
    "offline",
    { status: 429, json: { detail: "Too many submissions" } },
    { status: 409, json: { detail: "form changed" } },
    { status: 201, json: { submissionId: "s1", receivedAt: "2027-01-01T00:00:00Z" } },
  ];
  let release = () => {};
  await page.route("**/sites/founder-a/submissions", async (route) => {
    const headers = {
      "access-control-allow-origin": "http://127.0.0.1:3001",
      "access-control-allow-headers": "content-type, idempotency-key",
    };
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 200, headers });
    sent.push({ key: route.request().headers()["idempotency-key"], body: route.request().postDataJSON() });
    const next = answers.shift()!;
    if (next === "offline") return route.abort();
    if (next.status === 409) version = "two";
    if (next.status === 201) await new Promise<void>((done) => (release = done));
    return route.fulfill({ ...next, headers });
  });
  await page.goto("http://127.0.0.1:3001/?site=founder-a");
  await page.getByRole("button", { name: /견적 받기/ }).click();
  const pop = page.getByRole("dialog", { name: "견적 요청" });
  const phone = pop.getByLabel("연락처"),
    submit = pop.getByRole("button", { name: "요청하기" });

  // 필수 항목과 동의가 없으면 보내지 않는다.
  await submit.click();
  expect(sent).toHaveLength(0);
  await phone.fill("12");
  await pop.getByLabel("공사 종류 (선택)").selectOption("타일");
  await pop.getByRole("checkbox").check();
  await submit.click();
  await expect(phone).toHaveAttribute("aria-invalid", "true");
  await expect(phone).toBeFocused();
  await expect(pop.getByText("전화번호를 확인해 주세요.")).toBeVisible();

  // 닫았다 열어도 내용이 남고, 끊긴 뒤 같은 내용을 보내면 같은 번호를 쓴다.
  await phone.fill("010-0000-0000");
  await pop.getByRole("button", { name: "닫기" }).click();
  await page.getByRole("button", { name: /견적 받기/ }).click();
  await expect(phone).toHaveValue("010-0000-0000");
  await submit.click();
  await expect(pop.getByRole("alert")).toContainText("신청을 보내지 못했어요");
  await submit.click();
  await expect(pop.getByRole("alert")).toContainText("신청이 많아");
  expect(sent[2].key).toBe(sent[1].key);
  expect(sent[1].key).not.toBe(sent[0].key);

  // 폼이 바뀌면 새 폼을 받고 내용은 남긴다.
  await submit.click();
  await expect(pop.getByRole("alert")).toContainText("신청 항목이 바뀌었어요");
  await expect(phone).toHaveValue("010-0000-0000");
  await expect(pop.getByLabel(/공사 종류/)).toHaveValue("");
  await pop.getByLabel("평수").fill("24평");
  // 목적과 항목이 바뀌었으므로 다시 동의해야 보낸다.
  await expect(pop.getByText("방문 일정 안내")).toBeVisible();
  await expect(pop.getByRole("checkbox")).not.toBeChecked();
  await submit.click();
  expect(sent).toHaveLength(4);
  await pop.getByRole("checkbox").check();
  // 보내는 동안에는 고칠 수 없다.
  await submit.click();
  await expect(phone).toBeDisabled();
  await expect.poll(() => sent.length).toBe(5);
  release();
  await expect(pop.getByText("곧 연락드려요.")).toBeVisible();
  expect(sent[4].body).toEqual({
    formVersion: "two",
    answers: { phone: "010-0000-0000", kind: "", size: "24평" },
    consent: true,
  });
  await pop.getByRole("button", { name: "확인" }).click();
  await page.getByRole("button", { name: /견적 받기/ }).click();
  await expect(phone).toHaveValue("");
});

test("신청 받기 · 말로 요청해 만든 폼을 체험하고 공개해서 접수한다", async ({ page, context, request }) => {
  const api = "http://127.0.0.1:8000/v1/sites/founder-a/",
    headers = { Authorization: "Bearer dev-a" };
  const stored = async () => (await (await request.get(api + "submissions", { headers })).json()).items;
  await request.post(api + "forms", { headers, data: { open: false } });
  const before = (await stored()).length;
  // 폼을 넣은 뒤의 저장이 서버에서 막히지 않는지도 보므로 진짜 초안을 쓴다.
  await realDraft(page);
  const saves: number[] = [];
  page.on("response", (r) => {
    if (DRAFT.test(r.url()) && r.request().method() === "POST") saves.push(r.status());
  });
  await signIn(page);
  const chat = await make(page);
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();

  // 채팅으로 요청하면 폼 화면이 열리지만 확인하기 전에는 페이지가 그대로다.
  const ask = page.getByLabel("바꾸고 싶은 점");
  await ask.fill("상담 신청을 받게 해줘");
  await ask.press("Enter");
  const sheet = page.getByRole("region", { name: "미리보기" });
  await expect(sheet.getByRole("heading", { name: "신청 받기" })).toBeVisible();
  await expect(sheet.getByText("폼을 만들었어요")).toBeVisible();
  const insert = sheet.getByRole("button", { name: "페이지에 넣기" });
  await sheet.getByLabel("폼 제목").fill("상담 신청");
  await sheet.getByLabel("버튼 글").fill("상담 신청하기");

  // 물을 수 없는 것과 답할 방법이 없는 폼은 넣지 못한다.
  await sheet.getByLabel("3번 항목 이름").fill("주민 등록번호");
  await expect(sheet.getByRole("alert")).toContainText("물을 수 없어요");
  await expect(insert).toBeDisabled();
  // 표에서 복사한 탭은 서버가 받지 않아 빈칸으로 바꾼다.
  await sheet.getByLabel("3번 항목 이름").fill("원하는\t시간");
  await expect(sheet.getByLabel("3번 항목 이름")).toHaveValue("원하는 시간");
  await sheet.getByLabel("3번 항목 형식").selectOption("choice");
  await expect(insert).toBeDisabled();
  await sheet.getByLabel("3번 항목 보기").fill("오전\n오후\n");
  await expect(insert).toBeEnabled();

  // 체험은 실제처럼 검사하지만 접수되지 않는다.
  await sheet.getByRole("button", { name: "신청해 보기" }).click();
  const pop = page.getByRole("dialog", { name: "상담 신청" });
  await expect(pop.getByText("체험이에요")).toBeVisible();
  await pop.getByLabel("이름").fill("시험");
  await pop.getByLabel("연락처").fill("12");
  await pop.getByLabel("원하는 시간 (선택)").selectOption("오후");
  await pop.getByRole("checkbox").check();
  await pop.getByRole("button", { name: "상담 신청하기" }).click();
  await expect(pop.getByText("전화번호를 확인해 주세요.")).toBeVisible();
  await pop.getByLabel("연락처").fill("010-0000-0000");
  await pop.getByRole("button", { name: "상담 신청하기" }).click();
  await expect(pop.getByText("접수했어요")).toBeVisible();
  await pop.getByRole("button", { name: "확인" }).click();
  expect(await stored()).toHaveLength(before);

  // 화면을 옮겨도 넣지 않은 폼이 남는다.
  await sheet.getByRole("button", { name: "편집 화면으로 가기" }).click();
  await expect(sheet.getByRole("button", { name: /상담 신청하기/ })).toHaveCount(0);
  await sheet.getByRole("button", { name: "신청 받기", exact: true }).click();
  await expect(sheet.getByLabel("폼 제목")).toHaveValue("상담 신청");
  await insert.click();
  await expect(sheet.getByRole("button", { name: "페이지에 넣었어요" })).toBeDisabled();
  await expect.poll(() => saves.length).toBeGreaterThan(0);
  expect(new Set(saves)).toEqual(new Set([200]));
  const turn = sheet.getByRole("switch", { name: "신청 접수" });
  await expect(turn).not.toBeChecked();
  await turn.click();
  await expect(turn).toBeChecked();
  await sheet.getByRole("button", { name: "편집 화면으로 가기" }).click();
  await expect(sheet.getByRole("button", { name: /상담 신청하기/ })).toBeVisible();
  await publish(page);

  const visitor = await context.newPage();
  await visitor.goto("http://127.0.0.1:3001/?site=founder-a&owner=1");
  await visitor.getByRole("button", { name: /상담 신청하기/ }).click();
  const real = visitor.getByRole("dialog", { name: "상담 신청" });
  await expect(real.getByText("체험이에요")).toHaveCount(0);
  await real.getByLabel("이름").fill("시험");
  await real.getByLabel("연락처").fill("010-0000-0000");
  await real.getByRole("checkbox").check();
  await real.getByRole("button", { name: "상담 신청하기" }).click();
  await expect(real.getByText("접수했어요")).toBeVisible();
  expect(await stored()).toHaveLength(before + 1);

  // 접수를 끄면 열려 있던 화면에서도 받지 않는다. 폼을 빼면 버튼도 함께 빠진다.
  await sheet.getByRole("button", { name: "신청 받기", exact: true }).click();
  await turn.click();
  await expect(turn).not.toBeChecked();
  await expect(turn).toBeEnabled();
  await real.getByRole("button", { name: "확인" }).click();
  await visitor.getByRole("button", { name: /상담 신청하기/ }).click();
  await real.getByLabel("이름").fill("둘째");
  await real.getByLabel("연락처").fill("010-0000-0000");
  await real.getByRole("checkbox").check();
  await real.getByRole("button", { name: "상담 신청하기" }).click();
  await expect(real.getByRole("alert")).toContainText("지금은 신청을 받지 않아요");
  await sheet.getByRole("button", { name: "페이지에서 폼 빼기" }).click();
  await sheet.getByRole("button", { name: "편집 화면으로 가기" }).click();
  await expect(sheet.getByRole("button", { name: /상담 신청하기/ })).toHaveCount(0);
});

test("신청 받기 · AI가 답하지 못하거나 아직 켤 수 없으면 알리고 좁은 화면에서도 넘치지 않는다", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route(/\/forms\/proposal$/, (route) =>
    route.request().method() === "POST" ? route.fulfill(answer({ detail: "x" }, 502)) : route.fallback(),
  );
  await page.route(/\/forms$/, (route) =>
    route.request().method() === "POST" ? route.fulfill(answer({ detail: "x" }, 503)) : route.fulfill(answer({ open: false })),
  );
  await signIn(page);
  const chat = await make(page);
  await chat.getByRole("button", { name: "신청 받기" }).click();
  const sheet = page.getByRole("region", { name: "미리보기" });
  await sheet.getByLabel("어떤 신청을 받을까요?").fill("견적 요청을 받고 싶어요");
  await sheet.getByRole("button", { name: "AI로 만들기" }).click();
  await expect(sheet.getByText("폼을 만들지 못했어요")).toBeVisible();
  // 쓴 글은 남고 직접 만들 수 있다.
  await expect(sheet.getByLabel("어떤 신청을 받을까요?")).toHaveValue("견적 요청을 받고 싶어요");
  await sheet.getByRole("button", { name: "직접 만들기" }).click();
  await expect(sheet.getByRole("button", { name: "페이지에 넣기" })).toBeEnabled();
  const turn = sheet.getByRole("switch", { name: "신청 접수" });
  await turn.click();
  await expect(sheet.getByText("아직 이 서비스에서 신청 받기를 켤 수 없어요")).toBeVisible();
  await expect(turn).not.toBeChecked();
  expect(
    await sheet.evaluate((e) => [e, ...e.querySelectorAll("*")].every((x) => x.getBoundingClientRect().right <= innerWidth + 1)),
  ).toBe(true);
});

test("신청 받기 · 화면을 떠났다 와도 다시 만들거나 늦은 답으로 덮어쓰지 않고, 접수 설정은 서버와 같다", async ({ page }) => {
  let asked = 0,
    open = false,
    reply = () => {},
    turned = () => {};
  await page.route(/\/forms\/proposal$/, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    asked++;
    await new Promise<void>((done) => (reply = done));
    const field = { id: "phone", type: "phone", label: "늦은 항목", required: true };
    const form = { title: "늦은 폼", purpose: "가", submitLabel: "나", doneMessage: "다", fields: [field] };
    return route.fulfill(answer({ form }));
  });
  await page.route(/\/forms$/, async (route) => {
    if (route.request().method() === "POST") {
      await new Promise<void>((done) => (turned = done));
      open = route.request().postDataJSON().open;
    } else if (route.request().method() !== "GET") return route.fallback();
    return route.fulfill(answer({ open }));
  });
  await signIn(page);
  await make(page);
  const sheet = page.getByRole("region", { name: "미리보기" }),
    title = sheet.getByLabel("폼 제목"),
    back = sheet.getByRole("button", { name: "편집 화면으로 가기" }),
    enter = sheet.getByRole("button", { name: "신청 받기", exact: true });
  const ask = page.getByLabel("바꾸고 싶은 점");
  await expect(enter).toBeEnabled();
  await ask.fill("상담 신청을 받게 해줘");
  await ask.press("Enter");
  await expect.poll(() => asked).toBe(1);
  // 첫 화면에 갔다가 뒤로 온다.
  await page.evaluate(() => (location.hash = ""));
  await expect(sheet).toHaveCount(0);
  await page.goBack();
  await sheet.getByRole("button", { name: "직접 만들기" }).click();
  await title.fill("내가 쓴 폼");
  const late = page.waitForResponse(/\/forms\/proposal$/);
  reply();
  await late;
  await page.waitForTimeout(300);
  await expect(title).toHaveValue("내가 쓴 폼");
  expect(asked).toBe(1);

  const turn = sheet.getByRole("switch", { name: "신청 접수" });
  await turn.click();
  await back.click();
  await enter.click();
  await expect(turn).toBeDisabled();
  turned();
  await expect(turn).toBeChecked();
  await expect(turn).toBeEnabled();
});

test("신청 받기 · 답한 내용에 신청 요청이 있으면 답을 넣고 질문을 닫는다", async ({ page }) => {
  const { chat, button, reply } = await asked(page);
  await page.route(POLL, async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    await route.fulfill({ response: res, json: { ...body, ...(body.status === "succeeded" && { form: true }) } });
  });
  await reply("순서", "반복문");
  await reply("후기", "아직 없어요");
  await button("페이지에 넣기").click();
  await expect(chat.getByText("페이지를 바꿨어요. 신청 폼은")).toBeVisible();
  await expect(page.locator(".g-ask")).toHaveCount(0);
});

test("신청 받기 · 블록이 가득 찬 페이지의 버튼을 신청 버튼으로 바꾸지 않는다", async ({ page }) => {
  await page.route(POLL, async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    for (let i = 0; body.spec && body.spec.blocks.length < 20; i++)
      body.spec.blocks.push({ id: "more" + i, type: "text", text: "내용 " + i });
    await route.fulfill({ response: res, json: body });
  });
  await signIn(page);
  const chat = await make(page);
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  await chat.getByRole("button", { name: "신청 받기" }).click();
  const sheet = page.getByRole("region", { name: "미리보기" });
  await sheet.getByRole("button", { name: "직접 만들기" }).click();
  await expect(sheet.getByRole("alert")).toContainText("페이지가 가득 차서");
  await expect(sheet.getByRole("button", { name: "페이지에 넣기" })).toBeDisabled();
});

test("신청 받기 · 지운 신청 버튼을 다시 넣고, 버튼만 남은 페이지는 비우지 않는다", async ({ page }) => {
  let blocks = [{ id: "intro", type: "text", text: "소개" }] as object[];
  const fields = [{ id: "phone", type: "phone", label: "연락처", required: true }];
  const form = { title: "상담 신청", purpose: "상담 연락", submitLabel: "상담 신청하기", doneMessage: "연락드릴게요.", fields };
  await page.route(POLL, async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    if (body.spec) body.spec = { ...body.spec, blocks, form };
    await route.fulfill({ response: res, json: body });
  });
  await signIn(page);
  const chat = await make(page);
  const sheet = page.getByRole("region", { name: "미리보기" }),
    insert = sheet.getByRole("button", { name: "페이지에 넣기" }),
    remove = sheet.getByRole("button", { name: "페이지에서 폼 빼기" });
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  await chat.getByRole("button", { name: "신청 받기" }).click();
  await expect(sheet.getByText("페이지에 신청 버튼이 없어요")).toBeVisible();
  await insert.click();
  await expect(sheet.getByRole("button", { name: "페이지에 넣었어요" })).toBeDisabled();
  await sheet.getByRole("button", { name: "편집 화면으로 가기" }).click();
  await expect(sheet.getByRole("button", { name: /상담 신청하기/ })).toBeVisible();

  // 폼의 버튼 글을 바꾸면 페이지의 버튼도 따라간다.
  await sheet.getByRole("button", { name: "신청 받기", exact: true }).click();
  await sheet.getByLabel("버튼 글").fill("견적 요청하기");
  await insert.click();
  await sheet.getByRole("button", { name: "편집 화면으로 가기" }).click();
  await expect(sheet.getByRole("button", { name: /견적 요청하기/ })).toBeVisible();
  await expect(sheet.getByRole("button", { name: /상담 신청하기/ })).toHaveCount(0);

  // 창업자가 따로 고친 버튼 글은 그대로 둔다.
  blocks = [
    { id: "intro", type: "text", text: "소개" },
    { id: "mine", type: "button", text: "직접 쓴 글", targetId: "open-apply" },
  ];
  await page.evaluate(() => (location.hash = ""));
  await make(page);
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  await chat.getByRole("button", { name: "신청 받기" }).click();
  await sheet.getByLabel("버튼 글").fill("견적 요청하기");
  await insert.click();
  await sheet.getByRole("button", { name: "편집 화면으로 가기" }).click();
  await expect(sheet.getByRole("button", { name: /직접 쓴 글/ })).toBeVisible();

  blocks = [{ id: "apply", type: "button", text: "상담 신청하기", targetId: "open-apply" }];
  await page.evaluate(() => (location.hash = ""));
  await make(page);
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  await chat.getByRole("button", { name: "신청 받기" }).click();
  await remove.click();
  await expect(sheet.getByText("신청 버튼만 남아 있어")).toBeVisible();
  await expect(remove).toBeVisible();
});

test("공개하기 · 신청 버튼만 있고 폼이 없으면 알리고, 막지는 않는다", async ({ page }) => {
  let blocks: object[] = [
    { id: "intro", type: "text", text: "소개" },
    { id: "go", type: "button", text: "신청하기", targetId: "open-apply" },
  ];
  await page.route(POLL, async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    if (body.spec) body.spec = { ...body.spec, blocks };
    await route.fulfill({ response: res, json: body });
  });
  await signIn(page);
  const chat = await make(page);
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  const sheet = page.getByRole("region", { name: "미리보기" }),
    open = page.getByRole("button", { name: "공개하기", exact: true }),
    go = sheet.getByRole("button", { name: "공개하기", exact: true });
  await open.first().click();
  await sheet.getByLabel("내용을 모두 확인했어요").check();
  await expect(sheet.getByText("신청 버튼이 있지만 신청 폼이 없어요")).toBeVisible();
  await expect(go).toBeEnabled();

  await sheet.getByRole("button", { name: "신청 폼 만들기" }).click();
  await expect(sheet.getByRole("heading", { name: "신청 받기" })).toBeVisible();
  await sheet.getByRole("button", { name: "직접 만들기" }).click();
  await sheet.getByRole("button", { name: "페이지에 넣기" }).click();
  await open.first().click();
  await sheet.getByLabel("내용을 모두 확인했어요").check();
  await expect(sheet.getByText("신청 버튼이 있지만 신청 폼이 없어요")).toHaveCount(0);
  await expect(go).toBeEnabled();

  // 글에 같은 말이 있는 것은 버튼이 아니다.
  blocks = [{ id: "intro", type: "text", text: "open-apply" }];
  await page.evaluate(() => (location.hash = ""));
  await make(page);
  await open.first().click();
  await expect(go).toBeVisible();
  await expect(sheet.getByText("신청 버튼이 있지만 신청 폼이 없어요")).toHaveCount(0);
});

test("신청 받기 · 고칠 곳이 있는 폼은 AI가 덮어쓰지 않고, 화면을 연 채 채팅으로도 바꾼다", async ({ page }) => {
  const sent: { spec: { form?: { fields: object[] } } }[] = [];
  await page.route(/\/forms\/proposal$/, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    sent.push(route.request().postDataJSON());
    return route.fulfill(answer({ form: sent.at(-1)!.spec.form }));
  });
  await signIn(page);
  const chat = await make(page);
  await expect(chat.getByText("첫 화면이 완성됐어요")).toBeVisible();
  await chat.getByRole("button", { name: "신청 받기" }).click();
  const sheet = page.getByRole("region", { name: "미리보기" }),
    words = sheet.getByLabel("AI에게 바꿔 달라고 하기"),
    send = sheet.getByRole("button", { name: "AI로 만들기" });
  await sheet.getByRole("button", { name: "직접 만들기" }).click();
  await sheet.getByLabel("폼 제목").fill("내가 쓴 폼");
  await sheet.getByLabel("3번 항목 이름").fill("");
  await words.fill("날짜 항목도 넣어줘");
  await send.click();
  await expect(sheet.getByText("먼저 고친 뒤")).toBeVisible();
  await expect(sheet.getByLabel("폼 제목")).toHaveValue("내가 쓴 폼");
  await expect(words).toHaveValue("날짜 항목도 넣어줘");
  expect(sent).toHaveLength(0);

  await sheet.getByLabel("3번 항목 이름").fill("날짜");
  await send.click();
  await expect(sheet.getByText("폼을 만들었어요")).toBeVisible();
  expect(sent[0].spec.form).toMatchObject({ title: "내가 쓴 폼" });
  const ask = page.getByLabel("바꾸고 싶은 점");
  await ask.fill("견적 신청도 받게 해줘");
  await ask.press("Enter");
  await expect.poll(() => sent.length).toBe(2);
  expect(sent[1].spec.form).toMatchObject({ title: "내가 쓴 폼" });
});

// 한국 시간으로 며칠 뒤의 시각. 입력칸에 넣는 모양이다.
const dayAfter = (days: number, time: string) =>
  new Date(Date.now() + 9 * 3600_000 + days * 86400_000).toISOString().slice(0, 11) + time;

test("예약 받기 · 회차를 만들어 켜면 방문자가 로그인해 예약하고, 창업자가 예약자를 본다", async ({ page, browser, request }) => {
  const headers = { Authorization: "Bearer dev-a" };
  // 회차는 지울 수 없어 다시 실행해도 겹치지 않는 이름을 쓴다.
  const run = Date.now().toString(36), name = "도자기 원데이 " + run;
  const API = "http://127.0.0.1:8000/v1/sites/founder-a/";
  await signIn(page);
  await make(page);
  const sheet = page.getByRole("region", { name: "미리보기" });
  await expect(page.getByText("첫 화면이 완성됐어요")).toBeVisible();
  await publish(page);
  const enter = sheet.getByRole("button", { name: "예약 받기", exact: true }),
    login = sheet.getByRole("switch", { name: "방문자 로그인" }),
    taking = sheet.getByRole("switch", { name: "예약 접수" });
  await enter.click();
  await expect(sheet.getByRole("heading", { name: "예약 받기" })).toBeFocused();
  await expect(login).toBeEnabled();
  await expect(taking).toBeDisabled();
  await login.click();
  await expect(taking).toBeEnabled();
  await taking.click();
  await expect(taking).toBeChecked();

  // 끝이 시작보다 빠르면 저장하지 않고 알린다. 고치던 내용은 남는다.
  await sheet.getByRole("button", { name: "시간 더하기" }).click();
  await sheet.getByLabel("제목").fill("도자기 <원데이> " + run);
  await sheet.getByLabel("시작", { exact: true }).fill(dayAfter(3, "10:00"));
  await sheet.getByLabel("끝", { exact: true }).fill(dayAfter(3, "12:00"));
  await sheet.getByLabel("정원").fill("1");
  const save = sheet.getByRole("button", { name: "저장하기" });
  await page.route("**/booking/sessions", (route) =>
    route.request().method() === "POST" ? route.fulfill(answer({ detail: [] }, 422)) : route.fallback(),
  );
  await save.click();
  await expect(sheet.getByText("시간을 확인해 주세요.")).toBeVisible();
  await page.unroute("**/booking/sessions");
  // 저장된 뒤 응답만 끊기면 목록에 보여주고, 그대로 다시 저장해도 하나만 생긴다.
  let lost = true;
  await page.route("**/booking/sessions", async (route) => {
    if (!lost || route.request().method() !== "POST") return route.fallback();
    lost = false;
    await route.fetch();
    return route.abort();
  });
  await save.click();
  await expect(sheet.getByText("저장됐는지 확인하지 못했어요.")).toBeVisible();
  await expect(sheet.getByRole("listitem").filter({ hasText: name })).toHaveCount(1);
  await save.click();
  await expect(sheet.getByText("시간을 더했어요.")).toBeVisible();
  await expect(sheet.getByRole("listitem").filter({ hasText: name })).toHaveCount(1);
  const row = sheet.getByRole("listitem").filter({ hasText: name });
  await expect(row).toContainText("10:00~12:00");
  await expect(row).toContainText("예약 0명 / 정원 1명");

  // 제목을 고치는 사이에 첫 예약이 들어온다.
  await sheet.getByRole("button", { name: new RegExp(name + " .* 고치기") }).click();
  await sheet.getByLabel("제목").fill("바꾼 제목");

  // 방문자: 신청 폼이 없는 사이트라 예약하기로 연다. 로그인하고 돌아오면 예약 창이 다시 열린다.
  const visitor = await browser.newContext({ viewport: { width: 320, height: 640 } });
  const shop = await visitor.newPage();
  await shop.goto("http://127.0.0.1:3001/?site=founder-a");
  await shop.getByRole("button", { name: "예약하기", exact: true }).click();
  const list = shop.getByRole("dialog", { name: "예약하기" });
  const seat = list.getByRole("button", { name: new RegExp(name) });
  await expect(seat).toContainText("1자리 남음");
  await expect(seat).toBeDisabled();
  // 로그인하지 않고 닫거나 실패하고 돌아오면 예약 창이 저절로 열리지 않는다.
  const enterLogin = list.getByRole("button", { name: "로그인하고 예약하기" });
  await enterLogin.click();
  await shop.getByRole("dialog", { name: "로그인" }).getByRole("button", { name: "닫기" }).click();
  await shop.reload();
  await expect(shop.getByRole("button", { name: "예약하기", exact: true })).toBeVisible();
  await expect(list).toBeHidden();
  await shop.evaluate(() => sessionStorage.setItem("grigo-booking", "founder-a"));
  await shop.goto("http://127.0.0.1:3001/?site=founder-a&loginError=1");
  await expect(shop.getByText("로그인을 완료하지 못했어요.")).toBeVisible();
  await expect(shop.getByRole("button", { name: "예약하기", exact: true })).toBeVisible();
  await expect(list).toBeHidden();
  await shop.getByRole("button", { name: "예약하기", exact: true }).click();
  await enterLogin.click();
  await shop.getByRole("button", { name: "카카오 로그인" }).click();
  await expect(seat).toBeEnabled();
  await seat.click();
  const ask = shop.getByRole("dialog", { name });
  await ask.getByLabel("이름").fill("김방문");
  await ask.getByLabel("연락처").fill("12");
  await ask.getByLabel("개인정보 수집·이용에 동의해요").check();
  await ask.getByRole("button", { name: "예약하기" }).click();
  await expect(ask.getByText("표시한 항목을 확인해 주세요.")).toBeVisible();
  await ask.getByLabel("연락처").fill("010-1234-5678");
  // 저장된 뒤 응답만 끊겨도 다시 누르면 같은 예약이 온다.
  let cut = true;
  await shop.route("**/sites/founder-a/bookings", async (route) => {
    if (!cut || route.request().method() !== "POST") return route.fallback();
    cut = false;
    await route.fetch();
    return route.abort();
  });
  await ask.getByRole("button", { name: "예약하기" }).click();
  await expect(ask.getByText("예약을 보내지 못했어요.")).toBeVisible();
  await ask.getByRole("button", { name: "예약하기" }).click();
  await expect(ask.getByText("예약했어요")).toBeVisible();
  await ask.getByRole("button", { name: "확인" }).click();
  await expect(seat).toContainText("예약했어요");
  await expect(seat).toBeDisabled();
  expect(await shop.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);

  // 창업자: 예약자가 보이고, 예약이 있는 회차는 정원과 마감만 바꿀 수 있다.
  await save.click();
  await expect(sheet.getByText("그사이 예약이 들어와")).toBeVisible();
  await expect(sheet.getByLabel("제목")).toHaveValue(name);
  await expect(sheet.getByLabel("제목")).toBeDisabled();
  await sheet.getByLabel("정원").fill("3");
  await save.click();
  await expect(row.first()).toContainText("예약 1명 / 정원 3명");
  await expect(sheet.getByText("김방문").first()).toBeVisible();
  await expect(sheet.getByText("010-1234-5678").first()).toBeVisible();
  await sheet.getByRole("button", { name: new RegExp(name + " .* 고치기") }).click();
  await expect(sheet.getByLabel("제목")).toBeDisabled();
  await sheet.getByLabel("정원").fill("2");
  await save.click();
  await expect(row.first()).toContainText("예약 1명 / 정원 2명");
  await login.click();
  await expect(sheet.getByText("예약을 받고 있거나 앞으로의 예약이 남아 있어 로그인을 끌 수 없어요.")).toBeVisible();
  await expect(login).toBeChecked();

  // 공개를 내리고 로그인이 끝나도 점검 중 화면에서 로그인해 본인 예약을 취소한다.
  const turn = (action: string) => request.post(API + action, { headers: { ...headers, "Idempotency-Key": action + run }, data: {} });
  expect((await turn("unpublish")).ok()).toBe(true);
  await visitor.clearCookies();
  await shop.goto("http://127.0.0.1:3001/?site=founder-a");
  const mine = shop.getByRole("dialog", { name: "내 예약" }),
    held = mine.getByRole("listitem").filter({ hasText: name });
  await expect(shop.getByRole("heading", { name: "잠시 점검 중이에요" })).toBeVisible();
  await expect(shop.getByRole("button", { name: "로그인", exact: true })).toHaveCount(0);
  await shop.getByRole("button", { name: "내 예약 확인" }).click();
  await mine.getByRole("button", { name: "로그인하고 내 예약 보기" }).click();
  await shop.getByRole("button", { name: "카카오 로그인" }).click();
  await expect(held).toContainText("까지 취소할 수 있어요");
  await held.getByRole("button", { name: /예약 취소/ }).click();
  await held.getByRole("button", { name: "그대로 두기" }).click();
  await held.getByRole("button", { name: /예약 취소/ }).click();
  await held.getByRole("button", { name: "취소하기" }).click();
  await expect(mine.getByText("예약을 취소했어요.")).toBeVisible();
  await expect(held).toContainText("취소했어요");
  await expect(held.getByRole("button")).toHaveCount(0);
  expect(await shop.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await shop.reload();
  await expect(shop.getByRole("heading", { name: "잠시 점검 중이에요" })).toBeVisible();
  await expect(shop.getByRole("button", { name: "내 예약 확인" })).toHaveCount(0);
  expect((await turn("reopen")).ok()).toBe(true);

  // 다시 예약하면 창업자가 취소하고, 방문자는 사이트에서 취소했다는 것을 본다.
  await shop.reload();
  await shop.getByRole("button", { name: "예약하기", exact: true }).click();
  await seat.click();
  await ask.getByLabel("개인정보 수집·이용에 동의해요").check();
  await ask.getByRole("button", { name: "예약하기" }).click();
  await expect(ask.getByText("예약했어요")).toBeVisible();
  await sheet.getByRole("button", { name: "편집 화면으로 가기" }).click();
  await enter.click();
  const guest = sheet.getByRole("listitem").filter({ hasText: "김방문" }).filter({ hasText: name });
  await guest.first().getByRole("button", { name: /예약 취소/ }).click();
  await page.getByRole("alertdialog", { name: "예약을 취소할까요?" }).getByRole("button", { name: "예약 취소하기" }).click();
  await expect(sheet.getByText("예약한 사람에게 직접 알려 주세요.")).toBeVisible();
  await expect(guest.first()).toContainText("내가 취소함");
  await expect(guest.nth(1)).toContainText("예약자가 취소함");
  await expect(row.first()).toContainText("예약 0명 / 정원 2명");

  // 예약 접수를 멈춘 뒤에도 내 예약은 볼 수 있다. 다른 시험에 남지 않게 되돌린다.
  await taking.click();
  await expect(taking).not.toBeChecked();
  await shop.reload();
  await expect(shop.getByRole("button", { name: "로그인", exact: true }).or(shop.getByRole("button", { name: "로그아웃" }))).toBeVisible();
  await expect(shop.getByRole("button", { name: "예약하기", exact: true })).toHaveCount(0);
  await shop.getByRole("button", { name: "내 예약", exact: true }).click();
  await expect(held.first()).toContainText("사이트에서 취소했어요");
  await login.click();
  await expect(login).not.toBeChecked();
  const off = await request.get(API + "customers", { headers });
  expect(await off.json()).toEqual({ open: false });
  await visitor.close();
});

test("예약 창 · 신청 폼이 없는 페이지는 신청 버튼으로 열고, 거절된 이유와 빈 목록을 알린다", async ({ page }) => {
  const allow = { "access-control-allow-origin": "http://127.0.0.1:3001", "access-control-allow-credentials": "true" };
  const session = { sessionId: "s", sessionVersion: "1", title: "원데이", startsAt: "2030-01-05T01:00:00Z", endsAt: "2030-01-05T03:00:00Z", cancelUntil: "2030-01-04T01:00:00Z", left: 2 };
  let offer: object = { open: true, sessions: [session, { ...session, sessionId: "f", title: "마감반", left: 0 }] };
  let code = "SESSION_FULL";
  await page.route("**/sites/founder-a", (route) =>
    route.fulfill({ json: { siteId: "founder-a", releaseId: "v1", spec: demo.b.current, login: true }, headers: allow }),
  );
  await page.route("**/auth/me?*", (route) => route.fulfill({ json: { provider: "google" }, headers: allow }));
  await page.route("**/sites/founder-a/booking", (route) => route.fulfill({ json: offer, headers: allow }));
  await page.route("**/sites/founder-a/bookings", (route) =>
    route.request().method() === "GET"
      ? route.fulfill({ json: { items: [{ sessionId: "x", status: "confirmed", name: "김방문", phone: "010-1" }], next: null }, headers: allow })
      : route.request().method() === "POST"
        ? route.fulfill({ status: code ? 409 : 401, json: { detail: code }, headers: allow })
        : route.fulfill({ status: 204, headers: { ...allow, "access-control-allow-headers": "content-type,idempotency-key" } }),
  );
  await page.goto("http://127.0.0.1:3001/?site=founder-a");
  await expect(page.getByRole("button", { name: "예약하기", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "수강 신청" }).click();
  const list = page.getByRole("dialog", { name: "예약하기" });
  await expect(list.getByRole("button", { name: /마감반/ })).toBeDisabled();
  await expect(list.getByRole("button", { name: /원데이/ })).toContainText("2030년 1월 5일 (토) 10:00~12:00");
  await list.getByRole("button", { name: /원데이/ }).click();
  const ask = page.getByRole("dialog", { name: "원데이" });
  // 지난 예약의 이름과 연락처가 채워져 있다.
  await expect(ask.getByLabel("이름")).toHaveValue("김방문");
  await expect(ask).toContainText("2030년 1월 4일 (금) 10:00까지 취소할 수 있어요.");
  await ask.getByLabel("개인정보 수집·이용에 동의해요").check();
  const send = ask.getByRole("button", { name: "예약하기" });
  for (const [next, text] of [
    ["SESSION_FULL", "방금 자리가 모두 찼어요."],
    ["SESSION_CHANGED", "예약 시간이나 내용이 바뀌었어요."],
    ["ALREADY_BOOKED", "이미 예약한 시간이에요."],
    ["", "로그인이 끝났어요."],
  ]) {
    code = next;
    if (next === "SESSION_CHANGED")
      offer = { open: true, sessions: [{ ...session, sessionVersion: "2", cancelUntil: "2020-01-01T00:00:00Z" }] };
    await ask.getByLabel("개인정보 수집·이용에 동의해요").check();
    await send.click();
    await expect(ask.getByText(text)).toBeVisible();
    if (next) await expect(ask.getByLabel("개인정보 수집·이용에 동의해요")).not.toBeChecked();
    // 다시 고르면 앞의 이유는 사라지고 적은 내용은 남는다.
    await ask.getByRole("button", { name: "닫기" }).click();
    await list.getByRole("button", { name: /원데이/ }).click();
    await expect(ask.getByText(text)).toHaveCount(0);
    await expect(ask.getByLabel("이름")).toHaveValue("김방문");
    if (next === "SESSION_CHANGED") await expect(ask).toContainText("지금 예약하면 취소할 수 없어요.");
  }
  await ask.getByRole("button", { name: "닫기" }).click();
  await list.getByRole("button", { name: "닫기" }).click();
  offer = { open: true, sessions: [] };
  await page.getByRole("button", { name: "예약하기", exact: true }).click();
  await expect(list.getByText("지금 예약할 수 있는 시간이 없어요.")).toBeVisible();
});

test("내 예약 · 취소할 수 없는 예약과 거절, 끊긴 응답, 끝난 로그인을 알리고 더 불러온다", async ({ page }) => {
  const allow = { "access-control-allow-origin": "http://127.0.0.1:3001", "access-control-allow-credentials": "true" };
  const one = { bookingId: "a", sessionId: "s", status: "confirmed", cancelledBy: null, title: "원데이", startsAt: "2030-01-05T01:00:00Z", endsAt: "2030-01-05T03:00:00Z", cancelUntil: "2030-01-04T01:00:00Z", name: "김방문", phone: "010-1" };
  let status = 409, more = 500, signed = true;
  await page.route("**/sites/founder-a", (route) =>
    route.fulfill({ json: { siteId: "founder-a", releaseId: "v1", spec: demo.b.current, login: true }, headers: allow }),
  );
  await page.route("**/auth/me?*", (route) => route.fulfill({ json: { provider: "google" }, headers: allow }));
  await page.route("**/sites/founder-a/booking", (route) => route.fulfill({ json: { open: false, sessions: [] }, headers: allow }));
  await page.route("**/sites/founder-a/bookings", (route) =>
    signed
      ? route.fulfill({ json: { items: [one, { ...one, bookingId: "b", title: "기한 지난 반", cancelUntil: "2020-01-01T00:00:00Z" }], next: "b" }, headers: allow })
      : route.fulfill({ status: 401, json: {}, headers: allow }),
  );
  await page.route("**/sites/founder-a/bookings?before=b", (route) =>
    route.fulfill({ status: more, json: { items: [{ ...one, bookingId: "c", title: "지난 반", startsAt: "2020-01-01T00:00:00Z", endsAt: "2020-01-01T01:00:00Z", cancelUntil: "2020-01-01T00:00:00Z" }], next: null }, headers: allow }),
  );
  await page.route("**/bookings/a/cancel", (route) => (status ? route.fulfill({ status, json: {}, headers: allow }) : route.abort()));
  await page.goto("http://127.0.0.1:3001/?site=founder-a");
  // 예약을 받지 않아도 예약한 적이 있으면 버튼이 있다.
  await page.getByRole("button", { name: "내 예약", exact: true }).click();
  const mine = page.getByRole("dialog", { name: "내 예약" });
  await expect(mine.getByRole("listitem").filter({ hasText: "원데이" })).toContainText("2030년 1월 4일 (금) 10:00까지 취소할 수 있어요");
  const late = mine.getByRole("listitem").filter({ hasText: "기한 지난 반" });
  await expect(late).toContainText("취소할 수 있는 시간이 지났어요");
  await expect(late.getByRole("button")).toHaveCount(0);
  await mine.getByRole("button", { name: "더 보기" }).click();
  await expect(mine.getByText("예약을 더 불러오지 못했어요.")).toBeVisible();
  more = 200;
  await mine.getByRole("button", { name: "더 보기" }).click();
  await expect(mine.getByRole("listitem").filter({ hasText: "지난 예약이에요" })).toHaveCount(1);
  for (const [next, text] of [[409, "취소할 수 있는 시간이 지났어요."], [0, "취소됐는지 확인하지 못했어요."]] as const) {
    status = next;
    await mine.getByRole("button", { name: /^원데이 .* 예약 취소$/ }).click();
    await mine.getByRole("button", { name: "취소하기" }).click();
    await expect(mine.getByText(text, { exact: next === 409 }).last()).toBeVisible();
  }
  signed = false;
  await mine.getByRole("button", { name: "닫기" }).click();
  await page.getByRole("button", { name: "내 예약", exact: true }).click();
  await expect(mine.getByRole("button", { name: "로그인하고 내 예약 보기" })).toBeVisible();
});

test("예약 AI · 말한 시간을 제안받아 빈 값을 채우고, 고치고 뺀 뒤 한꺼번에 넣는다", async ({ page }) => {
  const name = "물레 체험 " + Date.now().toString(36);
  await signIn(page);
  await make(page);
  const sheet = page.getByRole("region", { name: "미리보기" });
  await expect(page.getByText("첫 화면이 완성됐어요")).toBeVisible();
  await sheet.getByRole("button", { name: "예약 받기", exact: true }).click();
  const words = sheet.getByLabel("AI에게 시간을 말해 주세요"),
    ask = sheet.getByRole("button", { name: "AI로 만들기" }),
    offers = sheet.getByRole("form", { name: "AI가 만든 시간" });
  // 만들지 못하면 적은 말이 남는다.
  await words.fill("mock:fail");
  await ask.click();
  await expect(sheet.getByText("시간을 만들지 못했어요.")).toBeVisible();
  await expect(words).toHaveValue("mock:fail");
  await words.fill("매주 토요일 오전 10시부터 2시간");
  await ask.click();
  await expect(sheet.getByText("끝나는 날을 말하지 않아 4주 동안만 만들었어요.")).toBeVisible();
  const count = await offers.getByRole("listitem").count();
  expect(count).toBeGreaterThan(2);
  await expect(offers.getByRole("listitem").first()).toContainText("정원 비어 있음");
  // 제안을 고치다가 다시 만들면 고치던 칸을 닫고 새 목록을 쓴다.
  await offers.getByRole("button", { name: /제안 고치기/ }).first().click();
  await words.fill("매주 토요일 오전 10시부터 2시간");
  await ask.click();
  await expect(sheet.getByRole("button", { name: "고치기 마치기" })).toHaveCount(0);
  await expect(offers.getByRole("button", { name: /제안 고치기/ }).first()).toBeEnabled();
  // 비어 있는 값을 채워야 넣을 수 있다.
  await offers.getByRole("button", { name: `${count}개 넣기` }).click();
  await expect(offers.getByLabel("비어 있는 제목")).toBeFocused();
  await offers.getByLabel("비어 있는 제목").fill(name);
  await offers.getByLabel("비어 있는 정원").fill("8");
  await offers.getByRole("button", { name: /제안 빼기/ }).last().click();
  await offers.getByRole("button", { name: /제안 고치기/ }).first().click();
  await sheet.getByLabel("정원", { exact: true }).fill("3");
  await sheet.getByRole("button", { name: "고치기 마치기" }).click();
  await expect(offers.getByRole("listitem").first()).toContainText("정원 3명");
  await expect(sheet.getByRole("listitem").filter({ hasText: name }).filter({ hasText: "예약 0명" })).toHaveCount(0);
  // 첫 번째를 저장한 뒤 응답이 끊겨도 다시 누르면 남은 것만 한 번씩 들어간다.
  let sent = 0;
  await page.route("**/booking/sessions", async (route) => {
    if (route.request().method() !== "POST" || ++sent !== 1) return route.fallback();
    await route.fetch();
    return route.abort();
  });
  await offers.getByRole("button", { name: `${count - 1}개 넣기` }).click();
  await expect(sheet.getByText(`1개를 넣고 ${count - 2}개가 남았어요.`)).toBeVisible();
  await offers.getByRole("button", { name: `${count - 2}개 넣기` }).click();
  await expect(sheet.getByText(`시간 ${count - 2}개를 넣었어요.`)).toBeVisible();
  await expect(offers).toHaveCount(0);
  const saved = sheet.getByRole("listitem").filter({ hasText: name });
  await expect(saved).toHaveCount(count - 1);
  await expect(saved.first()).toContainText("10:00~12:00");
  await expect(saved.first()).toContainText("예약 0명 / 정원 3명");
  await expect(saved.last()).toContainText("예약 0명 / 정원 8명");
  // 제목을 나중에 채워 이미 있는 회차와 같아진 것은 또 만들지 않는다.
  await words.fill("매주 토요일 오전 10시부터 2시간");
  await ask.click();
  await offers.getByLabel("비어 있는 제목").fill(name);
  await offers.getByLabel("비어 있는 정원").fill("8");
  // 서버의 목록을 확인하지 못하면 하나도 넣지 않는다.
  await page.route("**/booking/sessions", (route) => route.abort(), { times: 1 });
  await offers.getByRole("button", { name: `${count}개 넣기` }).click();
  await expect(sheet.getByText("이미 있는 시간을 확인하지 못해 아직 넣지 않았어요.")).toBeVisible();
  await offers.getByRole("button", { name: `${count}개 넣기` }).click();
  await expect(sheet.getByText(`이미 있는 시간 ${count - 1}개는 뺐어요.`)).toBeVisible();
  await expect(saved).toHaveCount(count);
});

test("예약 AI · 한 번에 채운 끝나는 시각은 시작보다 늦은 시간에만 쓴다", async ({ page }) => {
  await signIn(page);
  await make(page);
  const sheet = page.getByRole("region", { name: "미리보기" });
  await expect(page.getByText("첫 화면이 완성됐어요")).toBeVisible();
  await sheet.getByRole("button", { name: "예약 받기", exact: true }).click();
  const at = (hour: string) => ({
    title: "끝 없는 수업", startsAt: `2099-01-03T${hour}:00:00+09:00`, endsAt: null, capacity: 8, closesAt: null, cancelUntil: null,
  });
  await page.route("**/booking/proposal", (route) => route.fulfill({ json: { sessions: [at("10"), at("14")], reason: null } }));
  let sent = 0;
  await page.route("**/booking/sessions", (route) => {
    if (route.request().method() === "POST") sent++;
    return route.fallback();
  });
  await sheet.getByLabel("AI에게 시간을 말해 주세요").fill("1월 3일 10시, 14시 수업");
  await sheet.getByRole("button", { name: "AI로 만들기" }).click();
  const offers = sheet.getByRole("form", { name: "AI가 만든 시간" });
  await offers.getByLabel("비어 있는 끝나는 시각").fill("12:00");
  await expect(offers.getByRole("listitem").first()).toContainText("10:00~12:00");
  await expect(offers.getByRole("listitem").last()).toContainText("끝나는 시각 비어 있음");
  await offers.getByRole("button", { name: "2개 넣기" }).click();
  await expect(sheet.getByText("끝나는 시각이 시작보다 늦지 않은 시간이 있어요.")).toBeVisible();
  expect(sent).toBe(0);
});

test("초안 버전 · 저장 응답만 끊겨도 같은 내용이면 버전을 맞춰 AI 수정을 이어 간다", async ({ page }) => {
  const { retitle, send } = await savedDraft(page);
  await page.route(DRAFT, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    await route.fetch();
    return route.abort();
  });
  await retitle("저장은 된 이 탭의 제목");
  const posted: number[] = [];
  page.on("response", (r) => {
    if (EDITS.test(r.url()) && r.request().method() === "POST") posted.push(r.status());
  });
  await send("이어서 고친 제목");
  await expect(page.locator('[data-block="title"]')).toContainText("이어서 고친 제목");
  expect(posted).toEqual([409, 202]);
  await expect(page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })).toBeHidden();
});

test("초안 버전 · 멈추기 전에 끝난 내 작업은 다음 요청에서 다른 탭으로 오인하지 않는다", async ({ page, request }) => {
  const { send, ask } = await savedDraft(page);
  await page.route(POLL, (route) => route.fulfill(answer({ status: "running" })));
  const accepted = page.waitForResponse((r) => EDITS.test(r.url()) && r.request().method() === "POST");
  await send("멈추기 전에 완성된 제목");
  const id = (await (await accepted).json()).jobId;
  await expect.poll(async () => (await (await request.get(
    "http://127.0.0.1:8000/v1/sites/founder-a/generations/" + id,
    { headers: { Authorization: "Bearer dev-a" } },
  )).json()).status).toBe("succeeded");
  await page.getByRole("button", { name: "고치기 멈추기" }).click();
  await expect(ask).toBeEnabled();
  await page.unroute(POLL);
  await send("멈춘 뒤 다시 고친 제목");
  await expect(page.locator('[data-block="title"]')).toContainText("멈춘 뒤 다시 고친 제목");
  await expect(page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })).toBeHidden();
});

test("초안 버전 · 응답을 잃은 저장 뒤 더 고친 내용도 저장 복구를 거쳐 AI로 이어 간다", async ({ page }) => {
  const { retitle, send } = await savedDraft(page);
  let allow = false;
  let stored = false;
  await page.route(DRAFT, async (route) => {
    if (route.request().method() !== "POST" || allow) return route.fallback();
    const body = route.request().postDataJSON();
    if (body.spec.blocks[0].text === "응답을 잃은 첫 편집") {
      if (!stored) {
        const saved = await route.fetch();
        expect(saved.ok()).toBeTruthy();
        stored = true;
      }
      return route.abort();
    }
    return route.fulfill(answer({ detail: "temporary" }, 503));
  });
  const posted: number[] = [];
  await page.route(EDITS, (route) => {
    allow = true;
    return route.continue();
  });
  page.on("response", (r) => {
    if (EDITS.test(r.url()) && r.request().method() === "POST") posted.push(r.status());
  });
  await retitle("응답을 잃은 첫 편집");
  await expect.poll(() => stored).toBe(true);
  await retitle("그 뒤 더 고친 편집");
  await send("저장 복구 뒤 AI 제목");
  await expect(page.locator('[data-block="title"]')).toContainText("저장 복구 뒤 AI 제목");
  expect(posted).toEqual([409, 202]);
  await expect(page.getByRole("alertdialog", { name: "다른 창에서 고친 내용이 있어요" })).toBeHidden();
});
