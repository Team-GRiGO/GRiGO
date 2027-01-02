import { expect, test } from "@playwright/test";

// Exercise the actual runtime styles even on CI builds without static publishing.
for (const width of [360, 1280]) {
  test(`section menu remains clickable at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 760 });
    const body = `<!doctype html>
      <div class="public-section-layout">
        <nav class="public-pages"><a href="#home">홈</a>
          <a href="#about">서비스 소개 및 이용 방법</a><a href="#events">행사 일정과 신청 안내</a>
        </nav>
        <div class="login-bar"><button>로그인</button></div>
        <iframe class="section-page section-page--full" title="본문"></iframe>
      </div>`;
    await page.route("http://127.0.0.1:3001/menu", route => route.fulfill({ contentType: "text/html; charset=utf-8", body }));
    await page.goto("http://127.0.0.1:3001/menu");
    for (const path of ["packages/renderer/style.css", "apps/runtime-web/app/closed.css", "apps/runtime-web/app/login.css"])
      await page.addStyleTag({ path });
    const frame = page.locator("iframe");
    const top = () => frame.evaluate(el => el.getBoundingClientRect().top);
    const bottom = (selector: string) => page.locator(selector).evaluate(el => el.getBoundingClientRect().bottom);
    expect(await top()).toBeGreaterThanOrEqual(await bottom(".login-bar"));
    await page.getByRole("link", { name: "홈" }).click();
    await page.locator(".login-bar").evaluate(el => el.remove());
    expect(await top()).toBeGreaterThanOrEqual(await bottom("nav"));
    await page.getByRole("link", { name: "행사 일정과 신청 안내" }).click();
    await expect(page).toHaveURL(/#events$/);
  });
}
