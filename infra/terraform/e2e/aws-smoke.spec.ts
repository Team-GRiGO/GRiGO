import { test, expect, type APIRequestContext } from "@playwright/test";
import { target } from "./viewer";

const { origin, signed } = target(process.env.GRIGO_E2E_TARGET_ORIGIN);
const sha = process.env.GRIGO_E2E_SHA;
if (!sha || !/^[a-f0-9]{40}$/.test(sha)) {
  throw new Error("An exact commit SHA is required");
}

const checkFadmin = process.env.GRIGO_E2E_FADMIN === "1";
if (checkFadmin && (!process.env.CODEBUILD_BUILD_ID || signed)) {
  throw new Error("The FADMIN smoke needs CodeBuild and an isolated operator API");
}

// Network exceptions may contain the outgoing Cookie header. Never serialize
// the original API, URL, body, or browser error to a public test report.
async function isolated(label: string, run: () => Promise<void>) {
  try {
    await run();
  } catch {
    throw new Error("CloudFront smoke failed: " + label);
  }
}

async function expectRelease(request: APIRequestContext) {
  const marker = new URL("/release.txt", origin);
  marker.searchParams.set("e2e", process.env.GRIGO_E2E_RUN ?? "smoke");
  const release = await request.get(marker.href, {
    headers: { "Cache-Control": "no-cache" }, maxRedirects: 0, ...(signed ? { timeout: 6000 } : {}),
  });
  expect(release.ok()).toBeTruthy();
  if (signed) expect(release.headers()["cache-control"] === "no-store").toBeTruthy();
  expect((await release.text()).trim().split(/\s+/)[0] === sha, "배포 커밋 확인").toBeTruthy();
}

test("격리 AWS 배포 커밋과 Studio 화면", async ({ page, request }) => {
  if (signed) {
    await isolated("initial release", () => expectRelease(request));
    await isolated("anonymous Studio", async () => {
      const guest = new URL("/v1/auth/me", origin).href;
      await page.context().route("**/*", route => {
        const req = route.request();
        return new URL(req.url()).origin === origin.origin && req.method() === "GET"
          ? route.continue() : route.abort();
      });
      const [reply, response] = await Promise.all([
        page.waitForResponse(res => res.url() === guest, { timeout: 9000 }),
        page.goto(origin.href, { timeout: 9000 }),
      ]);
      expect(response?.status() === 200 && page.url() === origin.href).toBeTruthy();
      expect(reply.status() === 200 && (await reply.text()).trim() === "{}").toBeTruthy();
      expect(reply.headers()["cache-control"] === "no-store").toBeTruthy();
      await expect(page).toHaveTitle("GRiGO");
      const prompt = page.getByPlaceholder("어떤 홈페이지를 만들고 싶으세요?");
      await expect(prompt).toBeVisible();
      await expect(page.getByRole("button", { name: "로그인", exact: true })).toBeVisible();
      await expect(prompt).toHaveAttribute("readonly", "");
    });
    await isolated("final release", () => expectRelease(request));
    return;
  }
  await expectRelease(request);
  const response = await page.goto(origin.href);
  expect(response?.ok()).toBeTruthy();
  expect(new URL(page.url()).origin).toBe(origin.origin);
  await expect(page).toHaveTitle("GRiGO");
  await expect(page.getByPlaceholder("어떤 홈페이지를 만들고 싶으세요?")).toBeVisible();
  await expectRelease(request);
});

if (signed) {
  test("서명이 없거나 잘못된 경우 시험 파일 접근 거부", async ({ playwright }) => {
    // Explicitly override the default viewer state. Never copy a real cookie
    // into this negative test, even for a single otherwise valid field.
    const dummy = ["Policy", "Signature", "Key-Pair-Id", "Hash-Algorithm"].map(key => ({
      name: "CloudFront-" + key, value: key === "Hash-Algorithm" ? "SHA256" : "invalid",
      domain: origin.hostname, path: "/", expires: -1,
      secure: true, httpOnly: true, sameSite: "Lax" as const,
    }));
    for (const cookies of [[], dummy]) {
      await isolated(cookies.length ? "invalid viewer" : "missing viewer", async () => {
        const client = await playwright.request.newContext({ storageState: { cookies, origins: [] } });
        try {
          for (const path of ["/", "/release.txt", "/v1/auth/me"]) {
            const response = await client.get(new URL(path, origin).href, { maxRedirects: 0, timeout: 4000 });
            expect(response.status()).toBe(403);
          }
        } finally {
          await client.dispose();
        }
      });
    }
  });
}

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
