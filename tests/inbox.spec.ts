import { test, expect, type Page } from "@playwright/test";

async function account(page: Page) {
  await page.getByRole("button", { name: /계정 메뉴$/ }).click();
  await page.getByRole("button", { name: "계정", exact: true }).click();
}
const entry = {
  submissionId: "id-1", releaseId: "r1", receivedAt: "2026-12-30T17:00:00Z", status: "received",
  answers: [{ id: "a", type: "text", label: "제출 당시 질문", value: "모의 답변" }],
};

test("신청 목록 · 직접 열고 이전 접수를 읽으며 재조회 권한이 없으면 답변을 지운다", async ({ page }) => {
  await page.goto("http://127.0.0.1:8000/v1/auth/google/start");
  let denied = false;
  const queries: string[] = [];
  await page.route("**/sites/founder-a/submissions*", route => {
    const cursor = new URL(route.request().url()).searchParams.get("before");
    queries.push(cursor || "");
    if (cursor && queries.length === 2) return route.fulfill({ status: 503 });
    return denied ? route.fulfill({ status: 403 }) : route.fulfill({ json: {
      items: [cursor ? { ...entry, submissionId: "id-2" } : entry],
      next: cursor ? null : "id-1",
    }});
  });
  await account(page);
  const panel = page.getByRole("region", { name: "신청 내역" });
  const show = panel.getByRole("button", { name: "신청 목록 보기" });
  await expect(show).toBeVisible();
  expect(queries).toEqual([]);
  await show.click();
  await panel.locator("summary").click();
  await expect(panel).toContainText("2026. 12. 31.");
  await expect(panel).toContainText("공개본 · r1");
  await expect(panel).toContainText("제출 당시 질문");
  await expect(panel.getByText("모의 답변")).toBeVisible();
  await panel.getByText("이전 신청 더 보기").click();
  await expect(panel.getByRole("alert")).toContainText("이전 신청을 불러오지 못했어요");
  await expect(panel.getByText("모의 답변")).toBeVisible();
  await panel.getByRole("button", { name: "이전 신청 더 보기" }).click();
  await expect(panel.locator("summary")).toHaveCount(2);
  expect(queries).toEqual(["", "id-1", "id-1"]);
  await page.goto("http://127.0.0.1:3000/");
  await page.reload();
  await account(page);
  await expect(panel).not.toContainText("모의 답변");
  await show.click();
  await expect(panel).toContainText("id-1");
  denied = true;
  await panel.getByText("다시 확인", { exact: true }).click();
  await expect(panel.getByRole("alert")).toContainText("권한");
  await expect(panel).not.toContainText("모의 답변");
});

test("신청 목록 · 창을 벗어나거나 사이트를 바꾸면 기존 답변을 숨긴다", async ({ page }) => {
  await page.goto("http://127.0.0.1:8000/v1/auth/google/start");
  await page.route("**/v1/sites", route => route.fulfill({ json: [
    { siteId: "founder-a", name: "꽃집" }, { siteId: "founder-two", name: "사진관" },
  ] }));
  await page.route("**/sites/founder-a/submissions*", route =>
    new URL(route.request().url()).searchParams.has("before")
      ? route.fulfill({ status: 503 })
      : route.fulfill({ json: { items: [entry], next: "id-1" } }));
  await page.route("**/sites/founder-two/submissions", route =>
    route.fulfill({ json: { items: [], next: null } }));
  await account(page);
  const show = page.getByRole("button", { name: "신청 목록 보기" });
  const panel = page.getByRole("region", { name: "신청 내역" });
  await show.click();
  await expect(panel).toContainText("모의 답변");
  await page.evaluate(() => window.dispatchEvent(new Event("blur")));
  await expect(panel).not.toContainText("모의 답변");
  await panel.getByRole("button", { name: "다시 확인" }).click();
  await expect(panel).toContainText("id-1");
  // 이전 접수 조회에 실패한 뒤 창을 벗어나면 재시도 버튼과 안내가 함께 사라진다.
  const older = panel.getByRole("button", { name: "이전 신청 더 보기" });
  await older.click();
  await expect(panel.getByRole("alert")).toContainText("이전 신청을 불러오지 못했어요");
  await expect(older).toBeVisible();
  await page.evaluate(() => window.dispatchEvent(new Event("blur")));
  await expect(panel).not.toContainText("모의 답변");
  await expect(older).toHaveCount(0);
  await expect(panel.getByRole("alert")).toHaveCount(0);
  await expect(panel).toContainText("개인정보 보호를 위해 내용을 숨겼어요");
  await panel.getByRole("button", { name: "다시 확인" }).click();
  await expect(panel).toContainText("id-1");
  if (process.env.NEXT_PUBLIC_DOMAIN_PUBLISH === "1") {
    await page.getByRole("button", { name: /사진관/ }).click();
    await page.getByRole("button", { name: "Demo Founder" }).click();
    await show.click();
    await expect(panel).toContainText("아직 접수된 신청이 없어요");
    await expect(panel).not.toContainText("모의 답변");
  }
});

test("설문·리뷰 · 제출별 원문과 정제 결과를 확인하고 권한이 사라지면 숨긴다", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await page.goto("http://127.0.0.1:8000/v1/auth/google/start");
  let denied = false;
  await page.route("**/sites/founder-a/voice/entries*", route => {
    if (denied) return route.fulfill({ status: 403 });
    const older = new URL(route.request().url()).searchParams.get("before") === "review-1";
    const shared = { receivedAt: entry.receivedAt, releaseId: "r1", moderation: "pending" };
    return route.fulfill({ json: {
      items: [older ? {
        ...shared, entryId: "survey-1", kind: "survey", surveyAnswers: entry.answers,
        refinement: { status: "needs_review", redactedSummary: "설문 요약" },
      } : {
        ...shared, entryId: "review-1", kind: "review", payload: { rating: 4, comment: "원문 연락처" },
        refinement: { status: "ready", redactedSummary: "[연락처]" },
      }],
      next: older ? null : "review-1",
    } });
  });
  await account(page);
  const panel = page.getByRole("region", { name: "설문·리뷰 내역" });
  await panel.getByRole("button", { name: "설문·리뷰 목록 보기" }).click();
  await panel.locator("summary").filter({ hasText: "review-1" }).click();
  await expect(panel).toContainText("원문 연락처");
  await expect(panel).toContainText("[연락처]");
  await panel.getByRole("button", { name: "이전 설문·리뷰 더 보기" }).click();
  await panel.locator("summary").filter({ hasText: "survey-1" }).click();
  await expect(panel).toContainText("제출 당시 질문");
  await expect(panel).toContainText("모의 답변");
  await expect(panel).toContainText("설문 요약");
  denied = true;
  await panel.getByRole("button", { name: "다시 확인" }).click();
  await expect(panel.getByRole("alert")).toContainText("권한");
  await expect(panel.locator("details")).toHaveCount(0);
});

const cors = {
  "access-control-allow-origin": "http://127.0.0.1:3000",
  "access-control-allow-credentials": "true",
  "access-control-allow-methods": "GET, POST, OPTIONS",
  "access-control-allow-headers": "authorization, content-type, idempotency-key",
};

test("신청 목록 · 처리 후 되돌리고 응답이 끊기면 서버 상태를 다시 확인한다", async ({ page }) => {
  await page.goto("http://127.0.0.1:8000/v1/auth/google/start");
  let status = "received";
  let lost = false;
  await page.route("**/sites/founder-a/submissions**", route => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
    if (route.request().method() === "GET") {
      return route.fulfill({ headers: cors, json: { items: [{ ...entry, status }], next: null } });
    }
    status = route.request().postDataJSON().status;
    return lost ? route.abort() : route.fulfill({ headers: cors, json: { ...entry, status } });
  });
  await page.route("**/sites/founder-a/voice/entries*", route => route.fulfill({ json: {
    items: [{
      entryId: "review-1", kind: "review", receivedAt: entry.receivedAt, releaseId: "r1",
      moderation: "pending", payload: { rating: 4, comment: "리뷰 원문" },
      refinement: { status: "ready", redactedSummary: "리뷰 요약" },
    }], next: null,
  } }));
  await page.route("**/sites/founder-a/bookings**", route => route.fulfill({ json: {
    items: [], next: null,
  } }));
  await account(page);
  const panel = page.getByRole("region", { name: "신청 내역" });
  const voice = page.getByRole("region", { name: "설문·리뷰 내역" });
  const bookings = page.getByRole("region", { name: "예약 내역" });
  await voice.getByText("설문·리뷰 목록 보기").click();
  await voice.locator("summary").click();
  await bookings.getByText("예약 목록 보기").click();
  await expect(bookings).toContainText("아직 접수된 예약이 없어요.");
  await panel.getByText("신청 목록 보기").click();
  await panel.locator("summary").click();
  await panel.getByText("처리함으로 변경").click();
  await expect(panel.locator("summary")).toContainText("처리함");
  await expect(voice.getByText("리뷰 원문")).toBeVisible();
  await expect(voice.getByText("리뷰 요약")).toBeVisible();
  await expect(voice.getByRole("button", { name: "처리함으로 변경" })).toHaveCount(0);
  await panel.getByText("접수됨으로 되돌리기").click();
  await expect(panel.locator("summary")).toContainText("접수됨");
  lost = true;
  await panel.getByText("처리함으로 변경").click();
  await expect(panel.getByRole("alert")).toContainText("변경 결과");
  await expect(panel.locator("details")).toHaveCount(0);
  await panel.getByRole("button", { name: "다시 확인" }).click();
  await expect(panel.locator("summary")).toContainText("처리함");
});

test("예약 목록 · 모바일에서 이전 예약을 확인하고 먼저 취소한 사람을 표시한다", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await page.goto("http://127.0.0.1:8000/v1/auth/google/start");
  const booking = {
    bookingId: "b1", bookedAt: entry.receivedAt, title: "도예 수업", name: "예약자",
    phone: "010-0000-0000", startsAt: "2099-01-01T01:00:00Z", endsAt: "2099-01-01T02:00:00Z",
    status: "confirmed", cancelledBy: null,
  };
  let calls = 0;
  await page.route("**/sites/founder-a/bookings**", route => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
    if (route.request().method() === "POST") {
      calls++;
      return route.fulfill({ headers: cors, json: { ...booking, status: "cancelled", cancelledBy: "member" } });
    }
    const older = new URL(route.request().url()).searchParams.get("before") === "b1";
    return route.fulfill({ headers: cors, json: {
      items: [older ? { ...booking, bookingId: "b2", title: "이전 수업", status: "cancelled", cancelledBy: "founder" } : booking],
      next: older ? null : "b1",
    } });
  });
  await account(page);
  const panel = page.getByRole("region", { name: "예약 내역" });
  await panel.getByText("예약 목록 보기").click();
  await panel.getByText("이전 예약 더 보기").click();
  await expect(panel).toContainText("창업자가 취소함");
  await panel.locator("summary").filter({ hasText: "도예 수업" }).click();
  await panel.getByRole("button", { name: "예약 취소", exact: true }).click();
  await page.getByRole("alertdialog").getByText("예약 취소하기").click();
  await expect(panel).toContainText("예약자가 취소함");
  await expect(panel.getByRole("button", { name: "예약 취소", exact: true })).toHaveCount(0);
  expect(calls).toBe(1);
  await page.evaluate(() => window.dispatchEvent(new Event("blur")));
  await expect(panel).not.toContainText(booking.phone);
});
