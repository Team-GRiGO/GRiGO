import { test, expect, type APIRequestContext } from "@playwright/test";

const origin = new URL(process.env.GRIGO_E2E_TARGET_ORIGIN ?? "");
const sha = process.env.GRIGO_E2E_SHA;
if (origin.protocol !== "https:" || origin.username || origin.password
  || origin.pathname !== "/" || origin.search || origin.hash
  || ["grigo.site", "www.grigo.site", "api.grigo.site", "origin.grigo.site"].includes(origin.hostname.replace(/\.+$/, ""))
  || !sha || !/^[a-f0-9]{40}$/.test(sha)) {
  throw new Error("An isolated HTTPS deployment origin and exact commit SHA are required");
}

const checkFadmin = process.env.GRIGO_E2E_FADMIN === "1";
if (checkFadmin && !process.env.CODEBUILD_BUILD_ID) {
  throw new Error("The FADMIN smoke must run in AWS CodeBuild");
}

async function expectRelease(request: APIRequestContext) {
  const marker = new URL("/release.txt", origin);
  marker.searchParams.set("e2e", process.env.GRIGO_E2E_RUN ?? "smoke");
  const release = await request.get(marker.href, { headers: { "Cache-Control": "no-cache" }, maxRedirects: 0 });
  expect(release.ok()).toBeTruthy();
  expect((await release.text()).trim().split(/\s+/)[0] === sha, "배포 커밋 확인").toBeTruthy();
}

test("격리 AWS 배포 커밋과 Studio 화면", async ({ page, request }) => {
  await expectRelease(request);
  const response = await page.goto(origin.href);
  expect(response?.ok()).toBeTruthy();
  expect(new URL(page.url()).origin).toBe(origin.origin);
  await expect(page).toHaveTitle("GRiGO");
  await expect(page.getByPlaceholder("어떤 홈페이지를 만들고 싶으세요?")).toBeVisible();
  await expectRelease(request);
});

if (origin.origin === "https://staging.grigo.site") {
  test("스테이징 두 화면과 API가 같은 커밋을 서비스한다", async ({ page, request }) => {
    for (const path of ["/v1/auth/me", "/auth/me", "/class/release.txt"]) {
      const reply = await request.get(new URL(path, origin).href, { maxRedirects: 0 });
      expect(reply.status()).toBe(200);
      expect(reply.headers()["x-grigo-revision"]).toBe(sha);
      expect(reply.headers()["x-grigo-environment"]).toBe("staging");
    }
    await page.goto(origin.href);
    await expect(page.locator("[data-grigo-stage]")).toHaveAttribute("data-grigo-stage", sha!);
    const site = page.waitForResponse((reply) => reply.url() === new URL("/sites/founder-b", origin).href);
    await page.goto(new URL("/?site=founder-b", origin).href);
    expect((await site).status()).toBe(200);
    await expect(page.locator("[data-grigo-stage]")).toHaveAttribute("data-grigo-stage", sha!);
    await page.getByRole("button", { name: "로그인", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("Google");
    await expect(dialog).toContainText("카카오");
    await expect(dialog).not.toContainText("네이버");
    await expectRelease(request);
  });
}

if (checkFadmin) {
  test("격리 AWS 운영 화면의 로그인 안내와 익명 접근 차단", async ({ page, request }) => {
    await expectRelease(request);

    const admin = new URL("/admin", origin);
    const me = new URL("/v1/admin/me", origin);
    for (const viewport of [{ width: 1280, height: 800 }, { width: 320, height: 720 }]) {
      await page.setViewportSize(viewport);
      const response = await page.goto(admin.href);
      expect(response?.ok()).toBeTruthy();
      expect(page.url() === admin.href, "같은 오리진의 운영 화면").toBeTruthy();

      await expect(page.getByRole("heading", { name: "운영자 로그인" })).toBeVisible();
      const login = page.getByRole("link", { name: "로그인하기" });
      await expect(login).toBeVisible();
      const loginHref = await login.getAttribute("href");
      expect(loginHref && new URL(loginHref, admin).href === new URL("/v1/admin/cognito/start", origin).href,
        "같은 오리진의 Cognito 로그인 시작 경로").toBeTruthy();
      await page.getByText("처음 로그인해요").click();
      await expect(page.getByText(/인증 앱.*6자리/)).toBeVisible();
      await page.getByText("인증 앱을 잃어버렸어요").click();
      await expect(page.getByText(/인증 기기를 잃어버렸다면 지정 관리자에게 문의/)).toBeVisible();

      const retry = page.getByRole("button", { name: "접근 다시 확인" });
      const [retryResponse] = await Promise.all([
        page.waitForResponse((res) => res.url() === me.href && res.request().method() === "GET"),
        retry.click(),
      ]);
      expect(retryResponse.status()).toBe(401);
      await expect(retry).toBeVisible();
      await expect(page.getByRole("navigation", { name: "운영 메뉴", includeHidden: true })).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth),
        "운영 화면 가로 넘침 확인").toBeTruthy();
    }

    for (const endpoint of ["me", "overview", "tasks", "controls"]) {
      const response = await request.get(new URL("/v1/admin/" + endpoint, origin).href, { maxRedirects: 0 });
      expect(response.status(), "익명 GET " + endpoint).toBe(401);
    }
    const controls = await request.post(new URL("/v1/admin/controls", origin).href, {
      data: {},
      headers: { Origin: origin.origin },
      maxRedirects: 0,
    });
    expect(controls.status(), "익명 POST controls").toBe(401);
    await expectRelease(request);
  });
}
