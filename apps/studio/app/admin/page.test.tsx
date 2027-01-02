// @vitest-environment jsdom
import React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import AdminPage from "./page";

vi.mock("../api", () => ({ control: () => "" }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function mockAdminResponse(status: number) {
  const fetchMock = vi.fn().mockResolvedValue({ ok: false, status });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

it("401이면 운영자 등록과 세션 복구를 안내한다", async () => {
  const fetchMock = mockAdminResponse(401);
  render(<AdminPage />);

  const login = await screen.findByRole("link", {
    name: "로그인하기",
  });
  expect(login.getAttribute("href")).toBe("/v1/admin/cognito/start");
  expect(
    screen.getByText(
      /Cognito 로그인 화면에서 임시 비밀번호를 변경하고 인증 앱을 등록한 뒤.*6자리 코드/,
    ),
  ).toBeTruthy();
  expect(
    screen.getByText(
      /접속할 수 없거나 인증 기기를 잃어버렸다면 지정 관리자/,
    ),
  ).toBeTruthy();
  expect(
    screen.getByText(/본인 확인을 마친 뒤에도.*운영자 접근 권한/),
  ).toBeTruthy();
  expect(screen.queryByRole("navigation", { name: "운영 메뉴" })).toBeNull();
  expect(screen.queryByText(/회원 ?가입|계정 만들기/)).toBeNull();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith("/v1/admin/me", expect.any(Object));
});

it.each([
  ["failed", "인증을 완료하지 못했어요. 다시 로그인해 주세요."],
  ["denied", "이 계정에는 운영자 접근 권한이 없어요."],
])("로그인 결과 %s를 안내하고 주소에서 제거한다", async (result, message) => {
  mockAdminResponse(401);
  window.history.replaceState(null, "", `/admin?login=${result}&keep=1`);
  render(<AdminPage />);

  expect((await screen.findByRole("alert")).textContent).toBe(message);
  expect(window.location.pathname + window.location.search).toBe(
    "/admin?keep=1",
  );
});

it("403이면 접근 권한 오류를 표시하고 보호된 데이터를 요청하지 않는다", async () => {
  const fetchMock = mockAdminResponse(403);
  render(<AdminPage />);

  expect((await screen.findByRole("alert")).textContent).toBe(
    "지정된 운영자 계정만 접근할 수 있어요.",
  );
  expect(screen.queryByRole("navigation", { name: "운영 메뉴" })).toBeNull();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith("/v1/admin/me", expect.any(Object));
});

it("로그인한 뒤 401이면 세션 만료를 안내한다", async () => {
  let expired = false;
  mockOperations("admin", () => expired ? { ok: false, status: 401 } : undefined);
  await screen.findByRole("heading", { name: "구성요소 상태" });
  expired = true;
  fireEvent.click(screen.getByRole("button", { name: "새로고침" }));
  expect(await screen.findByRole("heading", { name: "세션 만료" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "로그인하기" })).toBeTruthy();
});

it("서비스 오류 후 다시 시도하면 운영자 접근 권한을 다시 확인한다", async () => {
  const fetchMock = mockAdminResponse(401).mockResolvedValueOnce({
    ok: false,
    status: 503,
  });
  render(<AdminPage />);

  fireEvent.click(await screen.findByRole("button", { name: "다시 시도" }));
  expect(
    await screen.findByRole("link", { name: "로그인하기" }),
  ).toBeTruthy();
  expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
    "/v1/admin/me",
    "/v1/admin/me",
  ]);
});

const time = "2026-12-31T00:00:00Z";
const summary = {
  asOf: time,
  blocked: { ai: true, publish: false },
  sites: [{
    siteId: "site-a",
    blocked: { ai: true, publish: false },
    siteBlocked: { ai: true, publish: false },
  }],
};
const row = {
  id: "request-a",
  status: "open",
  assigned: false,
  version: 1,
  createdAt: time,
  updatedAt: time,
};
const detail = {
  ...row,
  message: "고객 요청 원문",
  replies: [],
  assignee: null,
  history: [{ action: "created", actor: null, at: time, status: "open" }],
};
const basis = {
  prices: [{
    model: "gpt-6.1-terra", date: "2027-01-02", input: 1, cacheRead: 0.05, cacheWrite: 1.25, output: 5,
    longOver: 272000, longInput: 2, longOutput: 1.5, source: "OpenAI 공식 단가", url: "https://developers.openai.com/api/docs/pricing",
  }],
  rates: [{ date: "2026-12-31", krw: 1334.8, source: "서울외국환중개 매매기준율", url: "http://www.smbs.biz/ExRate/StdExRate.jsp" }],
};
const totals = {
  cost: { usd: 0.01495, krw: 19.95526, unpriced: 1 },
  tokens: { input: 1600, cacheRead: 400, cacheWrite: 0, output: 400, total: 2000 }, tasks: 1, calls: 3, unconfirmed: 1, running: 1,
};
// 2026-12-31 하루(KST). 집계는 그 전에 시작했다.
const usage = {
  asOf: time, since: "2026-12-01T00:00:00Z", start: "2026-12-31T00:00:00+09:00", end: "2027-01-01T00:00:00+09:00",
  total: totals, kinds: [{ kind: "generate", ...totals }], days: [{ date: "2026-12-31", ...totals }], sites: [{ siteId: null, ...totals }], basis,
};
const noCalls = {
  ...usage, total: { tokens: { input: 0, cacheRead: 0, cacheWrite: 0, output: 0, total: 0 }, cost: { usd: 0, krw: 0, unpriced: 0 }, tasks: 0, calls: 0, unconfirmed: 0, running: 0 },
  kinds: [], days: [], sites: [],
};
// 로그인은 모두 정해졌고 첫 생성은 관찰 중인 계정이 남았다.
const conversions = {
  asOf: time, recording: true, since: usage.since, start: usage.start, end: usage.end,
  login: { started: 1200, succeeded: 800, pending: 0, rate: 2 / 3, status: "final" },
  firstGenerationAccepted: { accounts: 8, accepted: 4, observing: 3, expired: 1, unknown: 2, rate: 0.5, status: "observing" },
};
const noAws = {
  asOf: time, enabled: false, failed: false, lastSuccess: null, queried: null, start: "2026-12-31", end: "2027-01-01",
  covered: null, pendingDays: 0, uncollectedDays: 1, totals: null,
};
const service = (control: number | null, open: number | null, login: number | null, admin: number | null) =>
  Object.entries({ control, public: open, login, admin }).map(([service, requests]) => ({ service, requests }));
const traffic = {
  asOf: time, start: usage.start, end: usage.end, status: "ok", since: usage.since, updatedAt: time, collectedAt: time,
  covered: { start: usage.start, end: time }, missingMinutes: 0, landing: 1234,
  days: [{ date: "2026-12-31", landing: 1234, missingMinutes: 0 }], services: service(1000, 200, 0, 30),
};
const json = (body: unknown) => ({ ok: true, json: async () => body });

function mockOperations(
  role: "admin" | "viewer",
  handler: (path: string, init: RequestInit) => unknown = () => undefined,
) {
  const fetchMock = vi.fn(async (url: string, init: RequestInit) => {
    const path = url.replace("/v1/admin/", "");
    const result = handler(path, init);
    if (result !== undefined) return result;
    if (path === "me") return json({ role, userId: "operator-a" });
    if (path === "overview?limit=50&offset=0" || path === "overview?limit=50&siteId=site-a") return json(summary);
    if (path === "support/requests") return json([row]);
    if (path === "controls?limit=20" || path === "controls?limit=3" || path === "tasks?limit=200") return json([]);
    if (path === "incidents") return json({ asOf: time, mfaUntil: null, checkedAt: time, uncheckedSites: 0, incidents: [] });
    if (path === "usage?period=today") return json(usage);
    if (path === "conversions?period=today") return json(conversions);
    if (path.startsWith("aws-costs?")) return json(noAws);
    if (path === "traffic?period=today") return json(traffic);
    throw new Error("Unexpected request: " + path);
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<AdminPage />);
  return fetchMock;
}

// 카드 안의 "이름 - 값" 한 줄
const pair = (name: string) => screen.getByText(name).parentElement?.textContent;

it("현황은 실제 값만 세고 조회하지 못한 값은 0으로 보이지 않는다", async () => {
  mockOperations("admin", (path) => {
    if (path === "tasks?limit=200") return json([
      { kind: "job", id: "a", type: "edit", siteId: "site-a", createdAt: time, outcome: "succeeded" },
      { kind: "release", id: "b", type: null, siteId: "site-a", createdAt: time, outcome: "live" },
      { kind: "job", id: "c", type: "edit", siteId: "site-a", createdAt: "2026-12-30T14:59:59Z", outcome: "succeeded" },
    ]);
    if (path === "support/requests") return json([row, { ...row, id: "request-b", status: "resolved" }]);
    if (path === "incidents") return { ok: false, status: 503 };
  });
  const card = async (name: RegExp) => (await screen.findByRole("button", { name })).textContent;
  expect(await card(/^오늘 AI 작업/)).toContain("1건");
  expect(await card(/^지원 요청/)).toContain("1건");
  expect(await card(/^진행 중 장애/)).toMatch(/–조회 실패$/);
  expect(await card(/^오늘 AI 추정 비용/)).toMatch(/20원\$0\.01495 · 미산정 1건$/);
  expect(screen.getByRole("heading", { name: "현황" }).closest("header")?.textContent).not.toContain("정상");
  expect(pair("공개 사이트 점검")).toBe("공개 사이트 점검조회 실패");
  expect(pair("AI 생성")).toBe("AI 생성중지");
});

it("현황에서 지원 목록을 열고 조회 전용에는 상세와 변경을 노출하지 않는다", async () => {
  const fetchMock = mockOperations("viewer");
  fireEvent.click(await screen.findByRole("button", { name: /^지원 요청/ }));
  expect(await screen.findByText("request-a")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /요청 상세/ })).toBeNull();
  expect(screen.queryByText("고객 요청 원문")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "작업 제어" }));
  expect(await screen.findByLabelText("적용 범위")).toBeTruthy();
  expect(screen.queryByLabelText("변경 사유")).toBeNull();
  expect(fetchMock.mock.calls.some(([url, init]) =>
    url.endsWith("/request-a") || init.method === "POST"
  )).toBe(false);
});

it("작업 상세에서 사이트 설정을 검토하고 미확인 변경은 같은 키와 본문으로 다시 보낸다", async () => {
  let applied = false;
  const fetchMock = mockOperations("admin", (path) => {
    if (path === "tasks") return json([{
      kind: "job", id: "job-a", type: "edit", siteId: "site-a", createdAt: time, outcome: "failed",
    }]);
    if (path === "controls") {
      if (applied) return json({
        target: "ai", blocked: false, siteId: "site-a", reason: "점검 종료", before: true, userId: "operator-a", at: time,
      });
      applied = true;
      return { ok: false, status: 503 };
    }
    if (path === "overview?limit=50&siteId=site-a" && applied) return json({
      ...summary,
      sites: [{ ...summary.sites[0], siteBlocked: { ai: false, publish: false } }],
    });
  });
  fireEvent.click(await screen.findByRole("button", { name: "작업 기록" }));
  fireEvent.click(await screen.findByRole("button", { name: "작업 상세 job-a" }));
  fireEvent.click(screen.getByRole("button", { name: "이 사이트 작업 제어" }));
  expect((await screen.findByLabelText<HTMLSelectElement>("적용 범위")).value).toBe("site-a");
  expect(within(screen.getByRole("region", { name: "AI 생성" }))
    .getByText("사이트 자체 설정").parentElement?.textContent).toContain("중지");
  fireEvent.change(screen.getByLabelText("변경 사유"), { target: { value: "점검 종료" } });
  const confirm = within(screen.getByRole("form", { name: "AI 생성 재개 확인" }));
  expect(confirm.getByText("이 사이트의 자체 설정을 재개해요. 전체 중지는 계속 적용돼요.")).toBeTruthy();
  fireEvent.click(confirm.getByRole("button", { name: "확인 · 재개" }));
  fireEvent.click(await screen.findByRole("button", { name: "같은 요청 다시 시도" }));
  await waitFor(() => expect(within(screen.getByRole("region", { name: "AI 생성" }))
    .getByText("사이트 자체 설정").parentElement?.textContent).toContain("정상"));
  expect(within(screen.getByRole("region", { name: "AI 생성" }))
    .getByText("실제 적용").parentElement?.textContent).toContain("중지");
  expect(screen.getByText("작업 제어를 적용했어요.")).toBeTruthy();
  const posts = fetchMock.mock.calls.filter(([url]) => url.endsWith("/controls"));
  expect(posts).toHaveLength(2);
  expect(posts[0][1]).toEqual(posts[1][1]);
  expect(posts[0][1].headers).toMatchObject({ "Idempotency-Key": expect.any(String) });
  expect(JSON.parse(String(posts[0][1].body))).toEqual({
    target: "ai", blocked: false, siteId: "site-a", reason: "점검 종료",
  });
});

it("지원 답변이 충돌하면 새 버전과 이력을 조회하고 명시적으로 다시 저장할 수 있다", async () => {
  let latest: Omit<typeof detail, "assignee"> & { assignee: string | null } = detail;
  const fetchMock = mockOperations("admin", (path, init) => {
    if (path !== "support/requests/request-a") return;
    if (init.method !== "POST") return json(latest);
    if (latest.version === 1) {
      latest = { ...detail, version: 2, assigned: true, assignee: "operator-a" };
      return { ok: false, status: 409 };
    }
    return json({
      ...latest,
      version: 3,
      replies: ["확인했습니다."],
      history: [...latest.history, { action: "replied", actor: "operator-a", at: time, status: "open" }],
    });
  });
  fireEvent.click(await screen.findByRole("button", { name: "고객지원" }));
  fireEvent.click(await screen.findByRole("button", { name: "요청 상세 request-a" }));
  expect(await screen.findByText("고객 요청 원문")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("새 답변"), { target: { value: "확인했습니다." } });
  fireEvent.click(screen.getByRole("button", { name: "답변 등록" }));
  expect((await screen.findByRole("alert")).textContent).toContain("요청이 변경되어");
  await waitFor(() => expect(screen.getByText("operator-a")).toBeTruthy());
  const postBodies = () => fetchMock.mock.calls
    .filter(([, init]) => init.method === "POST")
    .map(([, init]) => JSON.parse(String(init.body)));
  expect(postBodies()).toEqual([{ action: "reply", reply: "확인했습니다.", version: 1 }]);
  fireEvent.click(screen.getByRole("button", { name: "답변 등록" }));
  expect(await screen.findByText("답변 등록 · 접수")).toBeTruthy();
  expect(postBodies()[1]).toEqual({ action: "reply", reply: "확인했습니다.", version: 2 });
});

it("다른 관리자가 배정된 요청은 담당을 넘겨받거나 해제할 수 있다", async () => {
  let latest = { ...detail, assigned: true, assignee: "operator-b" };
  const fetchMock = mockOperations("admin", (path, init) => {
    if (path !== "support/requests/request-a") return;
    if (init.method === "POST") latest = { ...latest, version: 2, assignee: "operator-a" };
    return json(latest);
  });
  fireEvent.click(await screen.findByRole("button", { name: "고객지원" }));
  fireEvent.click(await screen.findByRole("button", { name: "요청 상세 request-a" }));
  const release = await screen.findByRole<HTMLButtonElement>("button", { name: "배정 해제" });
  expect(release.disabled).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "담당 넘겨받기" }));
  const mine = await screen.findByRole<HTMLButtonElement>("button", { name: "나에게 배정" });
  expect(mine.disabled).toBe(true);
  expect(screen.getByText("operator-a")).toBeTruthy();
  const posts = fetchMock.mock.calls.filter(([, init]) => init.method === "POST");
  expect(posts.map(([, init]) => JSON.parse(String(init.body)))).toEqual([{ action: "assign", version: 1 }]);
});

it("이미 같은 상태이면 적용됐다고 하지 않고 이력에 남지 않았음을 알린다", async () => {
  let posted = false;
  mockOperations("admin", (path) => {
    if (path === "controls") {
      posted = true;
      return json({
        target: "publish", blocked: true, siteId: null, reason: "전환 점검", before: true, userId: "operator-a", at: time,
      });
    }
    if (path === "overview?limit=50&offset=0" && posted) return json({ ...summary, blocked: { ai: true, publish: true } });
  });
  fireEvent.click(await screen.findByRole("button", { name: "작업 제어" }));
  fireEvent.click(await screen.findByRole("button", { name: "게시 중지" }));
  fireEvent.change(screen.getByLabelText("변경 사유"), { target: { value: "전환 점검" } });
  fireEvent.click(screen.getByRole("button", { name: "확인 · 중지" }));
  expect(await screen.findByText("이미 중지된 상태라 바뀐 내용이 없어요. 입력한 사유는 이력에 남지 않았어요.")).toBeTruthy();
  expect(screen.queryByText("작업 제어를 적용했어요.")).toBeNull();
  expect(await screen.findByRole("button", { name: "게시 재개" })).toBeTruthy();
});

it("전체 게시 변경이 409이면 새 설정을 조회하고 같은 요청을 자동 전송하지 않는다", async () => {
  let conflict = false;
  const fetchMock = mockOperations("admin", (path) => {
    if (path === "controls") {
      conflict = true;
      return { ok: false, status: 409 };
    }
    if (path === "overview?limit=50&offset=0" && conflict) return json({
      ...summary,
      blocked: { ai: true, publish: true },
    });
  });
  fireEvent.click(await screen.findByRole("button", { name: "작업 제어" }));
  fireEvent.click(await screen.findByRole("button", { name: "AI 생성 재개" }));
  fireEvent.change(screen.getByLabelText("변경 사유"), { target: { value: "다른 대상의 사유" } });
  fireEvent.click(screen.getByRole("button", { name: "게시 중지" }));
  const publish = within(screen.getByRole("region", { name: "게시" }));
  expect(publish.getByText(/^전체 범위/)).toBeTruthy();
  expect(publish.getByLabelText<HTMLTextAreaElement>("변경 사유").value).toBe("");
  fireEvent.change(screen.getByLabelText("변경 사유"), { target: { value: "전환 점검" } });
  fireEvent.click(screen.getByRole("button", { name: "확인 · 중지" }));
  expect((await screen.findByRole("alert")).textContent).toContain("변경이 충돌했어요");
  expect(await screen.findByRole("button", { name: "게시 재개" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: /^확인/ })).toBeNull();
  const posts = fetchMock.mock.calls.filter(([url]) => url.endsWith("/controls"));
  expect(posts).toHaveLength(1);
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith("/controls?limit=20"))).toHaveLength(2);
  expect(JSON.parse(String(posts[0][1].body))).toEqual({
    target: "publish", blocked: true, siteId: null, reason: "전환 점검",
  });
});

it("조회 전용에도 변경 이력을 보여 주고 조회 실패는 다시 시도할 수 있다", async () => {
  let failed = false;
  mockOperations("viewer", (path) => {
    if (path !== "controls?limit=20") return;
    if (!failed) {
      failed = true;
      return { ok: false, status: 503 };
    }
    return json([{
      target: "ai", blocked: true, siteId: null, reason: "긴급 점검", before: false, userId: "operator-b", at: time,
    }]);
  });
  fireEvent.click(await screen.findByRole("button", { name: "작업 제어" }));
  expect((await screen.findByRole("alert")).textContent).toBe("조치 기록을 불러오지 못했어요.");
  expect(screen.getByLabelText<HTMLSelectElement>("적용 범위").disabled).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "이력 다시 조회" }));
  expect(await screen.findByText("AI 생성 중지 · 전체 사이트")).toBeTruthy();
  expect(screen.getByText("긴급 점검")).toBeTruthy();
  expect(screen.getByText(/^operator-b · .* KST$/)).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("지원 상세가 403이면 세션 역할과 목록을 다시 조회하고 원문을 숨긴다", async () => {
  let denied = false;
  const fetchMock = mockOperations("admin", (path) => {
    if (path === "me" && denied) return json({ role: "viewer", userId: "operator-a" });
    if (path === "support/requests/request-a") {
      denied = true;
      return { ok: false, status: 403 };
    }
  });
  fireEvent.click(await screen.findByRole("button", { name: "고객지원" }));
  fireEvent.click(await screen.findByRole("button", { name: "요청 상세 request-a" }));
  expect(await screen.findByText("조회 전용")).toBeTruthy();
  expect(await screen.findByText("request-a")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /요청 상세/ })).toBeNull();
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith("/support/requests/request-a"))).toHaveLength(1);
});

const incident = {
  id: "run-a",
  siteId: "site-a",
  generation: 5,
  releaseId: "release-5",
  status: "awaiting_approval",
  reason: null as string | null,
  target: { generation: 3, releaseId: "release-3" },
  version: 4,
  openedAt: "2026-12-31T00:00:00Z",
  recoveredAt: null as string | null,
  events: [
    { kind: "check_failed", at: "2026-12-31T00:00:00Z", actor: null, generation: 5, reasons: ["PAGE_UNAVAILABLE"] },
    { kind: "awaiting_approval", at: "2026-12-31T00:00:20Z", actor: null, generation: 5, reasons: [] },
  ],
};
const recovered = {
  ...incident,
  id: "run-b",
  siteId: "site-b",
  status: "closed",
  reason: "RECOVERED",
  recoveredAt: "2026-12-31T00:01:15Z",
  events: [
    { ...incident.events[0], at: "2026-12-31T00:00:10Z" },
    { kind: "recovered", at: "2026-12-31T00:01:15Z", actor: null, generation: 5, reasons: [] },
  ],
};
const incidentFeed = {
  asOf: "2026-12-31T00:02:00Z",
  mfaUntil: "2026-12-31T00:04:00Z" as string | null,
  checkedAt: "2026-12-31T00:02:00Z" as string | null,
  uncheckedSites: 0,
  incidents: [recovered, incident],
};
const restorePath = "incidents/run-a/restore";

async function openIncidents() {
  fireEvent.click(await screen.findByRole("button", { name: /^장애 관리/ }));
  return screen.findByRole("region", { name: "장애 이력" });
}

it("승인을 기다리는 장애를 먼저 보여 주고 승인에 버전과 키를 보낸다", async () => {
  const fetchMock = mockOperations("admin", (path) => {
    if (path === "incidents") return json(incidentFeed);
    if (path === restorePath) return json({ ...incident, status: "restoring", version: 5 });
  });
  const history = await openIncidents();
  const region = (name: string) => screen.getByRole("region", { name }).textContent;
  expect(region("선택한 장애")).toContain("승인 대기");
  expect(region("장애 타임라인")).toMatch(/공개 페이지 확인 실패.*페이지가 열리지 않음.*복원 승인 요청/);
  expect(screen.getByText("진행 중 1건 · 승인 대기 1건")).toBeTruthy();
  fireEvent.click(within(history).getByRole("button", { name: "site-b 장애 보기" }));
  expect(region("선택한 장애")).toContain("복구 완료 · 1분 15초");
  expect(region("장애 타임라인")).toContain("정상 복구 확인");
  fireEvent.click(within(history).getByRole("button", { name: "site-a 장애 보기" }));
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 검토" }));
  expect(screen.getByText("세대 5 → 세대 3")).toBeTruthy();
  expect(within(history).getByRole<HTMLButtonElement>("button", { name: "site-b 장애 보기" }).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 승인" }));
  expect(await screen.findByText(/복원을 승인했어요/)).toBeTruthy();
  const posts = fetchMock.mock.calls.filter(([url]) => url.endsWith("/restore"));
  expect(posts).toHaveLength(1);
  expect(posts[0][1].headers).toMatchObject({ "Idempotency-Key": expect.any(String) });
  expect(JSON.parse(String(posts[0][1].body))).toEqual({ version: 4 });
});

it("인증 앱 확인이 만료되면 승인 대신 재확인 링크를 보이고 돌아올 탭을 기억한다", async () => {
  const handler = (path: string) =>
    path === "incidents" ? json({ ...incidentFeed, mfaUntil: "2026-12-31T00:01:59Z" }) : undefined;
  mockOperations("admin", handler);
  await openIncidents();
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 검토" }));
  const link = screen.getByRole("link", { name: "인증 앱으로 다시 확인" });
  expect(link.getAttribute("href")).toBe("/v1/admin/cognito/start");
  expect(screen.queryByRole("button", { name: /복원 승인/ })).toBeNull();
  link.addEventListener("click", (event) => event.preventDefault());
  fireEvent.click(link);
  cleanup();
  mockOperations("admin", handler);
  expect(await screen.findByRole("region", { name: "장애 이력" })).toBeTruthy();
  expect(sessionStorage.length).toBe(0);
});

it("주소 전환이 멈춘 복원은 담당자 확인이 필요하다고 표시하고 승인을 받지 않는다", async () => {
  const stopped = {
    ...incident, status: "manual", reason: "SWITCH_INTERRUPTED",
    events: [...incident.events, { kind: "switch_interrupted", at: "2026-12-31T00:06:00Z", actor: null, generation: 5, reasons: [] }],
  };
  mockOperations("admin", (path) => path === "incidents" ? json({ ...incidentFeed, incidents: [stopped] }) : undefined);
  await openIncidents();
  expect(pair("현재 상태")).toContain("수동 조치 필요");
  expect(screen.getByText(/서버 담당자가 공개 주소를 확인/)).toBeTruthy();
  expect(screen.getByText("주소 전환 중단, 담당자 확인 필요")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /복원 검토/ })).toBeNull();
});

it("조회 전용에는 장애 기록만 보이고 복원 검토가 없다", async () => {
  mockOperations("viewer", (path) => path === "incidents" ? json(incidentFeed) : undefined);
  await openIncidents();
  expect(pair("검증된 복원 대상")).toContain("release-3 · 세대 3");
  expect(screen.queryByRole("button", { name: /복원/ })).toBeNull();
});

it.each([
  [409, "STOCK_PHOTO_UNAVAILABLE:about:1,3", "/about 페이지 1, 3번째 섹션"],
  [409, "STOCK_PHOTO_UNAVAILABLE", "사용할 수 없는 공용 사진"],
  [503, "STOCK_PHOTO_CHECK_FAILED", "사진 승인 정보"],
])("복원할 수 없는 사진 %s · %s은 버전 충돌 또는 게시 중지와 구분한다", async (status, detail, message) => {
  mockOperations("admin", (path) => {
    if (path === "incidents") return json(incidentFeed);
    if (path === restorePath) return { ok: false, status, json: async () => ({ detail }) };
  });
  await openIncidents();
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 검토" }));
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 승인" }));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain(message);
  expect(alert.textContent).toContain("복원하지 않았어요");
  expect(screen.queryByRole("region", { name: "site-a 복원 확인" })).toBeNull();
});

it.each([
  [409, "사이트 상태가 바뀌어"],
  [428, "최근 5분 안에 인증 앱으로"],
])("복원 승인이 %s이면 확인을 닫고 최신 상태를 불러온다", async (status, message) => {
  const fetchMock = mockOperations("admin", (path) => {
    if (path === "incidents") return json(incidentFeed);
    if (path === restorePath) return { ok: false, status };
  });
  await openIncidents();
  const feeds = () => fetchMock.mock.calls.filter(([url]) => url.endsWith("/incidents")).length;
  const before = feeds();
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 검토" }));
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 승인" }));
  expect((await screen.findByRole("alert")).textContent).toContain(message);
  expect(screen.queryByRole("region", { name: "site-a 복원 확인" })).toBeNull();
  await waitFor(() => expect(feeds()).toBe(before + 1));
});

it.each([
  ["restoring", /복원을 승인했어요/],
  ["awaiting_approval", /이미 처리된 승인이라 새로 복원하지 않았어요/],
])("복원 승인 결과를 모르면 같은 키로 다시 시도하고 %s 상태에 맞게 안내한다", async (status, message) => {
  let failed = false;
  const fetchMock = mockOperations("admin", (path) => {
    if (path === "incidents") return json(incidentFeed);
    if (path !== restorePath) return;
    if (failed) return json({ ...incident, status, version: 5 });
    failed = true;
    return { ok: false, status: 500 };
  });
  await openIncidents();
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 검토" }));
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 승인" }));
  fireEvent.click(await screen.findByRole("button", { name: "site-a 같은 요청 다시 시도" }));
  expect(await screen.findByText(message)).toBeTruthy();
  const posts = fetchMock.mock.calls.filter(([url]) => url.endsWith("/restore"));
  expect(posts).toHaveLength(2);
  expect(posts[0][1]).toEqual(posts[1][1]);
});

it.each([
  [null, "점검 기록 없음"],
  ["2026-12-31T00:04:00Z", "점검 중단"],
  ["2026-12-31T00:05:00Z", null],
])("마지막 점검이 %s이면 장애가 없을 때 정상 대신 %s을 표시한다", async (checkedAt, label) => {
  const asOf = "2026-12-31T00:10:00Z";
  mockOperations("admin", (path) =>
    path === "incidents" ? json({ asOf, mfaUntil: null, checkedAt, uncheckedSites: 0, incidents: [] }) : undefined);
  const header = (name: string) => screen.getByRole("heading", { name }).closest("header")?.textContent;
  expect((await screen.findByRole("button", { name: /^진행 중 장애/ })).textContent)
    .toBe("진행 중 장애" + (label ? "–" + label : "0건없음"));
  expect(header("현황")).toContain(label ?? "감지된 장애 없음");
  expect(pair("공개 사이트 점검")).toBe("공개 사이트 점검" + (label ?? "정상"));
  fireEvent.click(screen.getByRole("button", { name: /^장애 관리/ }));
  await screen.findByText("현재 상태");
  expect(pair("현재 상태")).toBe("현재 상태" + (label ?? "감지된 장애 없음"));
  expect(header("장애 관리")).toContain(label ?? "진행 중 0건");
  expect(screen.queryByText("정상")).toBeNull();
  expect(screen.queryAllByText(/진행 중 0건/)).toHaveLength(label ? 0 : 1);
  expect(screen.queryAllByText(/점검기가 실행 중인지 확인되지 않아/)).toHaveLength(label ? 1 : 0);
  expect(screen.queryAllByText(/마지막 작동 시각은 .*9:04 KST/)).toHaveLength(label === "점검 중단" ? 1 : 0);
});

it("점검하지 못한 사이트가 있으면 점검 중단이나 정상이 아니라 그 수를 표시한다", async () => {
  mockOperations("admin", (path) =>
    path === "incidents" ? json({ ...incidentFeed, uncheckedSites: 2, incidents: [] }) : undefined);
  expect((await screen.findByRole("button", { name: /^진행 중 장애/ })).textContent).toBe("진행 중 장애–2곳 점검 못 함");
  expect(pair("공개 사이트 점검")).toBe("공개 사이트 점검2곳 점검 못 함");
  fireEvent.click(screen.getByRole("button", { name: /^장애 관리/ }));
  await screen.findByText("현재 상태");
  expect(pair("현재 상태")).toBe("현재 상태2곳 점검 못 함");
  expect(screen.getByText(/사이트 2곳을 점검하지 못해/)).toBeTruthy();
  expect(screen.queryByText(/점검 중단|감지된 장애 없음|점검기가 실행 중인지/)).toBeNull();
});

it.each([
  ["failed", /인증 앱 확인을 완료하지 못했어요/],
  ["denied", /방금 인증한 계정에는 운영자 접근 권한이 없어요/],
])("로그인된 채 다시 인증한 결과가 %s이면 화면 위에 안내하고 탭을 옮기면 지운다", async (result, message) => {
  window.history.replaceState(null, "", "/admin?login=" + result);
  mockOperations("admin");
  await screen.findByRole("heading", { name: "구성요소 상태" });
  expect(screen.getByRole("alert").textContent).toMatch(message);
  fireEvent.click(screen.getByRole("button", { name: "작업 기록" }));
  await waitFor(() => expect(screen.queryByText(message)).toBeNull());
});

it("장애 목록을 다시 불러오지 못하면 이전에 장애가 없었어도 정상으로 보이지 않는다", async () => {
  let failing = false;
  mockOperations("admin", (path) => {
    if (path === "incidents") return failing ? { ok: false, status: 500 } : json({ ...incidentFeed, incidents: [] });
  });
  fireEvent.click(await screen.findByRole("button", { name: /^장애 관리/ }));
  await screen.findByText("현재 상태");
  expect(pair("현재 상태")).toBe("현재 상태감지된 장애 없음");
  failing = true;
  fireEvent.click(screen.getByRole("button", { name: "새로고침" }));
  await waitFor(() => expect(pair("현재 상태")).toBe("현재 상태조회 실패"));
  expect(screen.queryByText(/진행 중 0건/)).toBeNull();
});

it("점검이 멈춰도 진행 중인 장애를 함께 표시한다", async () => {
  mockOperations("admin", (path) => path === "incidents" ? json({ ...incidentFeed, checkedAt: null }) : undefined);
  expect((await screen.findByRole("button", { name: /^진행 중 장애/ })).textContent).toBe("진행 중 장애1건승인 대기점검 기록 없음");
  await openIncidents();
  expect(screen.getByText("진행 중 1건 · 승인 대기 1건")).toBeTruthy();
  expect(screen.getByText("점검 기록 없음")).toBeTruthy();
});

it("전체 중지가 아닌 대상만 중지된 사이트를 현황에 표시한다", async () => {
  const blocked = { ai: true, publish: true };
  mockOperations("admin", (path) => path === "overview?limit=50&offset=0" ? json({
    ...summary,
    sites: [
      { siteId: "site-a", blocked, siteBlocked: blocked },
      { siteId: "site-b", blocked: summary.blocked, siteBlocked: { ai: false, publish: false } },
    ],
  }) : undefined);
  await screen.findByRole("heading", { name: "구성요소 상태" });
  expect(pair("게시 · site-a")).toBe("게시 · site-a중지");
  expect(pair("AI 생성")).toBe("AI 생성중지");
  expect(screen.getAllByText("중지")).toHaveLength(2);
});

const lastSite = "founder-" + "5".repeat(32);
const paged = (path: string) => {
  if (path === "tasks") return json([{
    kind: "job", id: "job-55", type: "edit", siteId: lastSite, createdAt: time, outcome: "failed",
  }]);
  const first = path === "overview?limit=50&offset=0";
  if (!first && path !== "overview?limit=50&offset=50" && path !== "overview?limit=50&siteId=" + lastSite)
    return undefined;
  const siteBlocked = { ai: true, publish: true };
  return json({
    ...summary,
    page: { offset: first ? 0 : 50, limit: 50, total: 51, nextOffset: first ? 50 : null,
      blockedCounts: { ai: 1, publish: 1 } },
    sites: first ? [{ ...summary.sites[0], siteBlocked: { ai: false, publish: false } }]
      : [{ siteId: lastSite, blocked: siteBlocked, siteBlocked }],
  });
};

it("현황은 다른 페이지의 중지 수도 보이고 개별 중지는 현재 페이지에서 필터링한다", async () => {
  mockOperations("viewer", paged);
  expect(await screen.findByText("전체 중지 · 개별 중지 1곳")).toBeTruthy();
  expect(screen.getByText("전체 정상 · 개별 중지 1곳")).toBeTruthy();
  expect(screen.queryByText("게시 · " + lastSite)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "다음" }));
  expect(await screen.findByText("게시 · " + lastSite)).toBeTruthy();
  expect(screen.getByText("AI 생성 · " + lastSite)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("이 페이지의 개별 중지"), { target: { value: "ai" } });
  expect(screen.queryByText("게시 · " + lastSite)).toBeNull();
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "다음" }).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "이전" }));
  expect(await screen.findByText("전체 51곳 중 1~50번째")).toBeTruthy();
});

it("작업 기록에서 마지막 페이지로 이동하고 페이지가 바뀌면 전체 작업을 조작하지 않는다", async () => {
  const requests = mockOperations("admin", paged);
  fireEvent.click(await screen.findByRole("button", { name: "작업 기록" }));
  fireEvent.click(await screen.findByRole("button", { name: "작업 상세 job-55" }));
  fireEvent.click(screen.getByRole("button", { name: "이 사이트 작업 제어" }));
  const scope = await screen.findByLabelText<HTMLSelectElement>("적용 범위");
  expect(scope.value).toBe(lastSite);
  expect(screen.getByLabelText("변경 사유")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "이전" }));
  expect(await screen.findByText("전체 51곳 중 1~50번째")).toBeTruthy();
  expect(scope.value).not.toBe("");
  expect(screen.queryByLabelText("변경 사유")).toBeNull();
  expect(screen.queryByRole("button", { name: "AI 생성 재개" })).toBeNull();
  fireEvent.change(screen.getByLabelText("사이트 ID"), { target: { value: lastSite } });
  fireEvent.click(screen.getByRole("button", { name: "찾기" }));
  await waitFor(() => expect(scope.value).toBe(lastSite));
  expect(requests.mock.calls.filter(([, init]) => init.method === "POST")).toHaveLength(0);
});

it("검색한 사이트가 없는 경우 제어 대상이 전체 범위로 바뀌지 않는다", async () => {
  const requests = mockOperations("admin", (path) => path.endsWith("siteId=founder-b") ?
    { ok: false, status: 404 } : paged(path));
  fireEvent.click(await screen.findByRole("button", { name: "작업 제어" }));
  fireEvent.change(await screen.findByLabelText("사이트 ID"), { target: { value: "founder-b" } });
  fireEvent.click(screen.getByRole("button", { name: "찾기" }));
  expect(await screen.findByText(/해당 사이트를 찾지 못했어요/)).toBeTruthy();
  expect(screen.getByLabelText<HTMLSelectElement>("적용 범위").value).not.toBe("");
  expect(screen.queryByRole("button", { name: "게시 중지" })).toBeNull();
  expect(requests.mock.calls.filter(([, init]) => init.method === "POST")).toHaveLength(0);
});

it("장애 수 조회에 실패하면 메뉴에 알리고 다시 성공하면 수를 표시한다", async () => {
  let failing = true;
  mockOperations("admin", (path) => {
    if (path === "incidents") return failing ? { ok: false, status: 503 } : json(incidentFeed);
  });
  const open = async (name: string) => {
    fireEvent.click(await screen.findByRole("button", { name }));
    await screen.findByRole("button", { name: "새로고침" });
  };
  await open("작업 제어");
  expect((await screen.findByRole("button", { name: "장애 관리 장애 수 조회 실패" })).textContent).toContain("–");
  failing = false;
  await open("방문 및 전환율");
  expect(await screen.findByRole("button", { name: "장애 관리 진행 중 1건" })).toBeTruthy();
  failing = true;
  await open("사용량과 비용");
  const failed = await screen.findByRole("button", { name: "장애 관리 장애 수 조회 실패, 마지막 확인 1건" });
  failing = false;
  fireEvent.click(failed);
  expect(await screen.findByRole("button", { name: "장애 관리 진행 중 1건" })).toBeTruthy();
  failing = true;
  fireEvent.click(screen.getByRole("button", { name: "새로고침" }));
  expect(await screen.findByRole("button", { name: /장애 수 조회 실패/ })).toBeTruthy();
});

it("15초마다 배경 조회하고 확인 중에는 멈추며 실패하면 이전 목록을 유지한다", async () => {
  let failing = false;
  const fetchMock = mockOperations("admin", (path) => {
    if (path === "incidents") return failing ? { ok: false, status: 500 } : json(incidentFeed);
  });
  const feeds = () => fetchMock.mock.calls.filter(([url]) => url.endsWith("/incidents"));
  await screen.findByRole("heading", { name: "구성요소 상태" });
  fetchMock.mockClear();
  vi.useFakeTimers();
  try {
    fireEvent.click(screen.getByRole("button", { name: /^장애 관리/ }));
    await act(() => vi.advanceTimersByTimeAsync(0));
    failing = true;
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(feeds()).toHaveLength(2);
    expect(feeds()[1][1].headers).toEqual({ "X-GRIGO-Background": "1" });
    expect(screen.getByText(/이전 정보일 수 있어요/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "site-a 복원 검토" }));
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(feeds()).toHaveLength(2);
  } finally {
    vi.useRealTimers();
  }
});

it.each([
  ["집계", json(usage), /호출 3회 · 토큰 2,000미확인 1건 · 진행 중 1건$/],
  ["실제 0건", json(noCalls), /호출 0회 · 토큰 0미확인 0건 · 진행 중 0건$/],
  ["모두 미확인", json({ ...noCalls, total: { ...noCalls.total, calls: 2, unconfirmed: 2 } }), /호출 2회 · 토큰 모름미확인 2건 · 진행 중 0건$/],
  ["집계 시작 전", json({ ...noCalls, since: usage.end }), /호출 수 수집 전$/],
  ["조회 실패", { ok: false, status: 503 }, /호출 수 조회 실패$/],
])("현황의 오늘 AI 호출은 %s을 구분한다", async (_, response, expected) => {
  mockOperations("viewer", (path) => path === "usage?period=today" ? response : undefined);
  expect((await screen.findByRole("button", { name: /^오늘 AI 작업/ })).textContent).toMatch(expected);
});

const cells = (table: string) => within(screen.getByRole("region", { name: table })).getAllByRole("row").slice(1)
  .map((line) => [...line.children].map((cell) => cell.textContent));
const openCost = async () => {
  fireEvent.click(await screen.findByRole("button", { name: "사용량과 비용" }));
  return screen.findByLabelText("조회 기간", { selector: "select" });
};

it("조회 전용도 사용량을 보고 캐시를 다시 더하지 않으며 추정 비용을 근거와 함께 본다", async () => {
  mockOperations("viewer");
  await openCost();
  await screen.findByRole("heading", { name: "종류별 사용량" });
  const line = ["1", "3", "1", "1", "1,600", "400", "400", "2,000", "20원 · 미산정 1건"];
  expect(cells("종류별 사용량")).toEqual([["페이지 생성", ...line]]);
  expect(cells("사이트별 사용량")).toEqual([["사이트 미기록", ...line]]);
  expect(screen.getByText("확인된 토큰").parentElement?.textContent).toBe("확인된 토큰2,000미확인 1건 · 진행 중 1건");
  expect(pair("확인분")).toBe("확인분20원 $0.01495");
  expect(pair("미산정")).toBe("미산정1건");
  expect(screen.getByText(/1달러 = 1,334\.80원/).textContent).toContain("2026-12-31 고시");
  const source = screen.getByRole("link", { name: "OpenAI 공식 단가" });
  expect([source.getAttribute("href"), source.getAttribute("rel")]).toEqual([basis.prices[0].url, "noopener noreferrer"]);
  expect(pair("직접 귀속")).toBe("직접 귀속수집 전");
});

it("다른 기간을 보다가 현황의 오늘 비용을 누르면 오늘로 연다", async () => {
  mockOperations("viewer", (path) => path === "usage?period=month" ? json(usage) : undefined);
  fireEvent.change(await openCost(), { target: { value: "month" } });
  fireEvent.click(screen.getByRole("button", { name: "현황" }));
  fireEvent.click(await screen.findByRole("button", { name: /^오늘 AI 추정 비용/ }));
  expect((await screen.findByLabelText<HTMLSelectElement>("조회 기간", { selector: "select" })).value).toBe("today");
});

const costing = (calls: number, running: number, krw: number, unpriced: number) => json({
  ...noCalls, total: { ...noCalls.total, calls, running, cost: { usd: krw / 1334.8, krw, unpriced } },
});
it.each([
  ["1원 미만", costing(1, 0, 0.4, 0), /비용1원 미만\$0\.0003 · 미산정 0건$/, "확인분1원 미만 $0.0003"],
  ["호출 없음", json(noCalls), /비용0원\$0\.00 · 미산정 0건$/, "확인분0원 $0.00"],
  ["모두 미산정", costing(2, 0, 0, 2), /비용미산정미산정 2건$/, "확인분미산정"],
  ["모두 진행 중", costing(2, 2, 0, 0), /비용진행 중미산정 0건$/, "확인분진행 중"],
  ["수집 전", json({ ...noCalls, since: usage.end }), /비용–수집 전$/, "확인분수집 전"],
  ["조회 실패", { ok: false, status: 503 }, /비용–조회 실패$/, undefined],
])("추정 비용은 %s을 구분한다", async (_, response, today, confirmed) => {
  mockOperations("viewer", (path) => path === "usage?period=today" ? response : undefined);
  expect((await screen.findByRole("button", { name: /^오늘 AI 추정 비용/ })).textContent).toMatch(today);
  await openCost();
  if (confirmed) {
    await screen.findByText("확인분");
    expect(pair("확인분")).toBe(confirmed);
  } else {
    await screen.findByRole("alert");
    expect(screen.queryByText("확인분")).toBeNull();
  }
});

const aws = {
  ...noAws, enabled: true, lastSuccess: "2026-12-31T00:00:10Z", queried: { start: "2026-11-01", end: "2026-12-31" },
  covered: { first: "2026-12-01", last: "2026-12-30", days: 30 }, uncollectedDays: 0,
  totals: {
    direct: 10, services: [{ service: "Amazon Elastic Compute Cloud - Compute", usd: 12 }, { service: "Amazon CloudFront", usd: -2 }],
    shared: 6, untagged: 1.5, estimated: true,
  },
};
const awsPairs = () => ["직접 귀속", "공유 전체", "태그 누락"]
  .map((name) => screen.getByText(name, { selector: "span" }).parentElement?.textContent?.slice(name.length));
const openAws = async (response: unknown) => {
  mockOperations("viewer", (path) => path === "aws-costs?period=today" ? response : undefined);
  await openCost();
  await screen.findByText("태그 누락");
};

it("AWS 비용은 직접, 공유, 태그 누락을 나누고 AI 추정 비용과 더하지 않는다", async () => {
  await openAws(json(aws));
  expect(awsPairs()).toEqual(["$10.00", "$6.00 · GRiGO 몫 미산정", "$1.50 · 귀속 확인 필요"]);
  expect(cells("서비스별 직접 귀속 비용")).toEqual([
    ["Amazon Elastic Compute Cloud - Compute", "$12.00"], ["Amazon CloudFront", "-$2.00"],
  ]);
  expect(pair("포함 기간(UTC)")).toBe("포함 기간(UTC)2026-12-01 ~ 2026-12-30 · 30일");
  expect(pair("AWS 집계 상태")).toBe("AWS 집계 상태잠정");
  expect(pair("마지막 수집")).toContain("KST");
  expect(screen.getByText(/조회 범위 2026-11-01 ~ 2026-12-30/).textContent).toContain("KST가 아닌 UTC 기준");
  expect(screen.queryByText("갱신 실패")).toBeNull();
  await screen.findByText("확인분");
  expect(pair("확인분")).toBe("확인분20원 $0.01495");
});

const zeroAws = { direct: 0, services: [], shared: 0, untagged: 0, estimated: false };
const same = (value: string) => [value, value, value];
it.each([
  ["꺼짐", noAws, same("수집 전"), [/수집을 꺼 두었어요/]],
  ["첫 수집 전", { ...noAws, enabled: true }, same("수집 전"), []],
  ["첫 조회 실패", { ...noAws, enabled: true, failed: true }, same("조회 불가"), [/아직 불러오지 못했어요/]],
  ["실제 0", { ...aws, totals: zeroAws }, ["$0.00", "$0.00 · GRiGO 몫 미산정", "$0.00"], []],
  ["미반영", { ...aws, covered: null, totals: null, pendingDays: 1 }, same("미반영"), [/1일은 비용이 아직/]],
  ["수집 범위 전", { ...aws, covered: null, totals: null, uncollectedDays: 2 }, same("수집 전"), [/2일은 수집한 적이/]],
  ["갱신 실패", { ...aws, failed: true }, ["$10.00", "$6.00 · GRiGO 몫 미산정", "$1.50 · 귀속 확인 필요"], [/마지막으로 모은 값/]],
  ["모은 뒤 꺼짐", { ...aws, enabled: false, failed: true }, ["$10.00", "$6.00 · GRiGO 몫 미산정", "$1.50 · 귀속 확인 필요"], [/끄기 전에 모은 값/]],
])("AWS 비용은 %s을 구분한다", async (name, body, values, notes) => {
  await openAws(json(body));
  expect(awsPairs()).toEqual(values);
  expect(screen.queryAllByText(/꺼 두었어요|불러오지 못했어요|합계에 없어요|마지막으로 모은/)).toHaveLength(notes.length);
  for (const note of notes) expect(screen.getByText(note)).toBeTruthy();
  expect(screen.queryAllByText("갱신 실패")).toHaveLength(name === "갱신 실패" ? 1 : 0);
});

it("AWS 비용 조회가 실패해도 AI 사용량은 보이고 이 카드만 다시 조회한다", async () => {
  let failing = true;
  const fetchMock = mockOperations("viewer", (path) => path === "aws-costs?period=month" || path === "usage?period=month"
    ? path.startsWith("usage") ? json(usage) : failing ? { ok: false, status: 503 } : json(aws) : undefined);
  fireEvent.change(await openCost(), { target: { value: "month" } });
  expect((await screen.findByRole("alert")).textContent).toBe("AWS 비용을 불러오지 못했어요.");
  expect(await screen.findByRole("heading", { name: "종류별 사용량" })).toBeTruthy();
  expect(screen.queryByText("직접 귀속")).toBeNull();
  failing = false;
  fetchMock.mockClear();
  fireEvent.click(screen.getByRole("button", { name: "AWS 비용 다시 조회" }));
  await screen.findByText("태그 누락");
  expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(["/v1/admin/aws-costs?period=month"]);
});

it("집계를 시작한 달은 날마다 수집 전, 0건, 사용량을 나누고 오지 않은 날은 뺀다", async () => {
  mockOperations("admin", (path) => path === "usage?period=month" ? json({
    ...usage, start: "2026-12-28T00:00:00+09:00", end: "2027-01-28T00:00:00+09:00", since: "2026-12-29T03:00:00Z",
  }) : undefined);
  fireEvent.change(await openCost(), { target: { value: "month" } });
  await screen.findByRole("heading", { name: "날짜별 사용량" });
  expect(cells("날짜별 사용량").map((line) => line.slice(0, 3))).toEqual([
    ["2026-12-28", "수집 전"], ["2026-12-29", "0", "0"], ["2026-12-30", "0", "0"], ["2026-12-31", "1", "3"],
  ]);
  expect(screen.getByText(/그 전은 수집 전이라 합계에 없어요/)).toBeTruthy();
});

it("직접 지정은 두 날짜를 정한 뒤 조회하고 실패를 0으로 바꾸지 않으며 다시 시도한다", async () => {
  let failing = true;
  const custom = "usage?period=custom&start=2026-11-01&end=2026-12-01";
  const fetchMock = mockOperations("admin", (path) => {
    if (path === custom) return failing ? { ok: false, status: 503 } : json({
      ...noCalls, start: "2026-11-01T00:00:00+09:00", end: "2026-12-01T00:00:00+09:00",
    });
  });
  const select = await openCost();
  await screen.findByRole("heading", { name: "종류별 사용량" });
  fireEvent.change(select, { target: { value: "custom" } });
  expect(screen.queryByText("2,000")).toBeNull();
  fireEvent.change(screen.getByLabelText("시작일"), { target: { value: "2026-11-01" } });
  const end = screen.getByLabelText<HTMLInputElement>("종료일(제외)");
  expect([end.min, end.max]).toEqual(["2026-11-02", "2026-12-02"]);
  fireEvent.change(end, { target: { value: "2026-12-01" } });
  expect(fetchMock.mock.calls.some(([url]) => url.includes("custom"))).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "조회" }));
  expect((await screen.findByRole("alert")).textContent).toBe("AI 사용량을 불러오지 못했어요.");
  expect(screen.getByText("조회 실패")).toBeTruthy();
  expect(screen.queryByText("확인된 토큰")).toBeNull();
  failing = false;
  fireEvent.click(screen.getByRole("button", { name: "다시 시도" }));
  expect(await screen.findByText(/그 전 기간의 사용량은 알 수 없어요/)).toBeTruthy();
  expect(screen.queryByText("확인된 토큰")).toBeNull();
});

it("같은 날짜로 다시 조회하면 새로 불러오고 늦게 온 이전 응답과 이전 합계는 쓰지 않는다", async () => {
  const withTotal = (total: number) => json({ ...usage, total: { ...totals, tokens: { ...totals.tokens, total } } });
  const waiting: ((value: unknown) => void)[] = [];
  mockOperations("admin", (path) => path === "usage?period=month" || path.startsWith("usage?period=custom")
    ? new Promise((resolve) => waiting.push(resolve)) : undefined);
  const select = await openCost();
  const shown = () => screen.queryByText("확인된 토큰")?.parentElement?.textContent ?? null;
  await waitFor(() => expect(shown()).toContain("2,000"));
  fireEvent.change(select, { target: { value: "month" } });
  fireEvent.change(select, { target: { value: "custom" } });
  fireEvent.change(screen.getByLabelText("시작일"), { target: { value: "2026-12-01" } });
  fireEvent.change(screen.getByLabelText("종료일(제외)"), { target: { value: "2026-12-31" } });
  fireEvent.click(screen.getByRole("button", { name: "조회" }));
  await waitFor(() => expect(waiting).toHaveLength(2));
  await act(async () => waiting[1](withTotal(7001)));
  await act(async () => waiting[0](withTotal(6001)));
  expect(shown()).toContain("7,001");
  fireEvent.click(screen.getByRole("button", { name: "조회" }));
  await waitFor(() => expect(waiting).toHaveLength(3));
  expect(shown()).toBeNull();
  await act(async () => waiting[2](withTotal(8001)));
  expect(shown()).toContain("8,001");
});

it("사용량 조회가 403이면 세션 역할을 다시 확인한다", async () => {
  let denied = false;
  mockOperations("admin", (path) => {
    if (path === "me" && denied) return json({ role: "viewer", userId: "operator-a" });
    if (path === "usage?period=month" && !denied) {
      denied = true;
      return { ok: false, status: 403 };
    }
    if (path === "usage?period=month") return json(usage);
  });
  fireEvent.change(await openCost(), { target: { value: "month" } });
  expect(await screen.findByText("조회 전용")).toBeTruthy();
  expect(await screen.findByRole("heading", { name: "종류별 사용량" })).toBeTruthy();
});

const openVisits = async (response: unknown = json(conversions), views: unknown = json(traffic)) => {
  mockOperations("viewer", (path) => path === "conversions?period=today" ? response : path === "traffic?period=today" ? views : undefined);
  fireEvent.click(await screen.findByRole("button", { name: "방문 및 전환율" }));
  await screen.findByRole("heading", { name: "첫 생성 관찰" });
  await waitFor(() => expect(screen.queryByText("불러오는 중")).toBeNull());
};
const views = "1,234회정상 수집12. 31. 09:00까지";
// 숫자 카드 네 개의 글자
const visitKpis = () => ["랜딩 조회", "로그인 시작", "로그인 완료율", "첫 생성 접수 전환율"]
  .map((name) => screen.getByText(name, { selector: "span" }).parentElement?.textContent?.slice(name.length));
const observed = () => ["최초 적격 계정", "168시간 내 접수", "관찰 중", "168시간 지남", "기존 이력 미확인"]
  .map((name) => pair(name)?.slice(name.length));

it("전환율은 잠정값을 확정값과 구분하고 랜딩 조회를 날짜별로 보인다", async () => {
  await openVisits();
  expect(visitKpis()).toEqual([
    views, "1,200회성공 800 · 진행 중 0 · 미완료 400", "66.7%성공 800 / 시작 1,200", "50%접수 4 / 적격 8집계 중",
  ]);
  expect(observed()).toEqual(["8", "4", "3", "1", "2"]);
  expect(screen.queryByText("기록 꺼짐")).toBeNull();
  expect(screen.queryByText(/KST부터 집계했어요/)).toBeNull();
  expect(cells("날짜별 랜딩 조회")).toEqual([["2026-12-31", "1,234", "없음"]]);
});

const empty = { landing: null, days: [], covered: null, collectedAt: null, updatedAt: null, services: service(null, null, null, null) };
it.each([
  ["실제 0건", json({ ...traffic, landing: 0 }), /^0회정상 수집/, null],
  ["꺼짐", json({ ...traffic, ...empty, status: "off", since: null }), /^–수집 꺼짐$/, /꺼 두었어요/],
  ["수집 전", json({ ...traffic, ...empty, status: "waiting", since: usage.end }), /^–수집 전$/, null],
  ["첫 집계 전", json({ ...traffic, ...empty, status: "waiting" }), /^–집계 중$/, null],
  ["반영 지연", json({ ...traffic, status: "delayed" }), /^1,234회반영 지연/, /까지 모은 값이에요/],
  ["수집 확인 실패", json({ ...traffic, status: "failed" }), /^1,234회수집 확인 실패/, /확인이 필요해요/],
  ["갱신 실패", json({ ...traffic, status: "stale" }), /^1,234회갱신 실패/, /조회한 값을 보여 드려요/],
  ["조회 불가", json({ ...traffic, ...empty, status: "unavailable" }), /^–조회 불가$/, /0건이라는 뜻은 아니에요/],
  ["데이터 누락", json({ ...traffic, missingMinutes: 65 }), /^1,234회정상 수집데이터 누락/, /1시간 5분 동안의 값은 모으지 못해/],
  ["요청 실패", { ok: false, status: 503 }, /^–조회 실패$/, null],
])("랜딩 조회는 %s을 구분하고 전환율에 영향을 주지 않는다", async (_, response, kpi, notice) => {
  await openVisits(undefined, response);
  expect(visitKpis()[0]).toMatch(kpi);
  expect(visitKpis()[1]).toMatch(/^1,200회/);
  if (notice) expect(screen.getByText(notice)).toBeTruthy();
});

it("현황은 서비스별 API 요청을 보이고 조회 실패는 그 카드에만 표시한다", async () => {
  mockOperations("viewer");
  expect(await screen.findByText("1,230건")).toBeTruthy();
  expect(["관리 API 요청", "공개 API 요청", "로그인 요청", "운영자 API 요청"].map(pair))
    .toEqual(["관리 API 요청1,000건", "공개 API 요청200건", "로그인 요청0건", "운영자 API 요청30건"]);
  cleanup();
  mockOperations("viewer", (path) => path === "traffic?period=today" ? { ok: false, status: 503 } : undefined);
  await waitFor(() => expect(pair("수집 상태")).toBe("수집 상태조회 실패"));
  expect(pair("오늘 합계")).toBe("오늘 합계–");
  expect(pair("로그인 요청")).toBe("로그인 요청–");
  expect(screen.getByRole("button", { name: /^오늘 AI 작업/ })).toBeTruthy();
});

it("API 요청은 5분마다 운영자 활동으로 치지 않는 요청으로 다시 불러온다", async () => {
  vi.useFakeTimers();
  try {
    let requests = 0;
    const fetchMock = mockOperations("viewer", (path) =>
      path === "traffic?period=today" ? json({ ...traffic, services: [{ service: "login", requests: ++requests }] }) : undefined);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(pair("로그인 요청")).toBe("로그인 요청1건");
    await act(() => vi.advanceTimersByTimeAsync(5 * 60_000));
    expect(pair("로그인 요청")).toBe("로그인 요청2건");
    expect(fetchMock.mock.calls.filter(([url]) => url.includes("/traffic")).at(-1)![1].headers).toEqual({ "X-GRIGO-Background": "1" });
  } finally {
    vi.useRealTimers();
  }
});

const nobody = {
  ...conversions,
  login: { started: 0, succeeded: 0, pending: 0, rate: null, status: "none" },
  firstGenerationAccepted: { accounts: 0, accepted: 0, observing: 0, expired: 0, unknown: 0, rate: null, status: "none" },
};
const zeros = [views, "0회성공 0 · 진행 중 0 · 미완료 0", "산출 불가성공 0 / 시작 0", "산출 불가접수 0 / 적격 0"];
const missing = [views, ...Array(3).fill("–수집 전")];
const offNow = "지금은 서버에서 기록을 꺼 두었어요. 꺼져 있는 동안의 로그인과 첫 생성은 수치에 없고, 끄기 전에 시작한 로그인은 끝났어도 미완료로 보일 수 있어요.";
it.each([
  ["분모 0", {}, zeros, []],
  ["기록한 적 없음", { recording: false, since: null }, missing, ["서버에서 기록을 꺼 두어 로그인과 첫 생성을 모은 적이 없어요."]],
  ["지금만 꺼짐", { recording: false }, zeros, [offNow]],
  ["기간이 집계 시작 전", { since: usage.end }, missing, [/그 전 기간의 로그인과 첫 생성은 알 수 없어요/]],
  ["기간 중 집계 시작", { since: time }, zeros, [/그 전은 수집 전이라 수치에 없어요/]],
])("전환율은 %s을 실제 값과 구분한다", async (_, change, kpis, notices) => {
  await openVisits(json({ ...nobody, ...change }));
  expect(visitKpis()).toEqual(kpis);
  expect(observed()).toEqual(Array(5).fill(kpis === missing ? "수집 전" : "0"));
  expect(screen.queryAllByText("기록 꺼짐")).toHaveLength("recording" in change ? 1 : 0);
  expect(screen.queryAllByText(/모은 적이 없어요|수치에 없[어고]|알 수 없어요/)).toHaveLength(notices.length);
  for (const notice of notices) expect(screen.getByText(notice)).toBeTruthy();
});

it("전환율 조회 실패는 0으로 보이지 않고 다시 시도하며 403이면 세션 역할을 다시 확인한다", async () => {
  let status = 503;
  mockOperations("admin", (path) => {
    if (path === "me" && status === 200) return json({ role: "viewer", userId: "operator-a" });
    if (path !== "conversions?period=today" || status === 200) return;
    const response = { ok: false, status };
    status = status === 503 ? 403 : 200;
    return response;
  });
  fireEvent.click(await screen.findByRole("button", { name: "방문 및 전환율" }));
  expect((await screen.findByRole("alert")).textContent).toBe("전환율을 불러오지 못했어요.");
  expect(screen.getByText("조회 실패")).toBeTruthy();
  expect(screen.queryByText("로그인 완료율")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "다시 시도" }));
  expect(await screen.findByText("조회 전용")).toBeTruthy();
  expect(await screen.findByText("로그인 완료율")).toBeTruthy();
});

const job = "a".repeat(32);
const call = {
  attemptId: "1", order: 1, siteId: "site-a", kind: "generate", model: "fake", startedAt: time, status: "confirmed", result: "ok",
  input: 700, cacheRead: 200, cacheWrite: null, output: 300, latencyMs: 1500, cost: null as { usd: number; krw: number } | null,
};
async function openTask(since: string, calls: unknown[], task = {}, cost = { usd: 0, krw: 0, unpriced: calls.length }) {
  const fetchMock = mockOperations("viewer", (path) => {
    if (path === "tasks") return json([{ kind: "job", id: job, type: "generate", siteId: "site-a", createdAt: time, outcome: "succeeded", ...task }]);
    if (path === "usage/calls?taskId=" + job) return json({ since, calls, cost, basis });
  });
  fireEvent.click(await screen.findByRole("button", { name: "작업 기록" }));
  fireEvent.click(await screen.findByRole("button", { name: "작업 상세 " + job }));
  return fetchMock;
}

it("작업 상세는 호출을 차례대로 보이고 모르는 토큰을 0으로 바꾸지 않는다", async () => {
  await openTask(usage.since, [call, {
    ...call, attemptId: "2", order: 2, status: "unknown", result: null, input: null, cacheRead: null, output: null, latencyMs: null,
  }]);
  await screen.findByRole("region", { name: "AI 호출 내역" });
  const rows = cells("AI 호출 내역").map((line) => [line[0], ...line.slice(3, 11)]);
  expect(rows).toEqual([
    ["1", "완료", "확인", "700", "200", "모름", "300", "미산정", "1.5초"],
    ["2", "모름", "미확인", "모름", "모름", "모름", "모름", "미산정", "모름"],
  ]);
  expect(pair("AI 호출 2회 · 미확인 1건 · 진행 중 0건")).toContain("확인된 토큰 1,000");
});

it("작업 상세는 호출별 추정 비용과 합계를 보이고 미산정과 진행 중을 나눈다", async () => {
  await openTask(usage.since, [
    { ...call, cost: { usd: 0.01495, krw: 19.95526 } },
    { ...call, attemptId: "2", order: 2 },
    { ...call, attemptId: "3", order: 3, status: "running", result: null },
  ], {}, { usd: 0.01495, krw: 19.95526, unpriced: 1 });
  await screen.findByRole("region", { name: "AI 호출 내역" });
  expect(cells("AI 호출 내역").map((line) => line[9])).toEqual(["20원", "미산정", "진행 중"]);
  expect(pair("추정 비용 · 미산정 1건")).toBe("추정 비용 · 미산정 1건20원 $0.01495");
});

it.each([
  [0, "확인된 토큰 0"],
  [null, "확인된 토큰 모름"],
])("일부만 확인한 호출의 출력이 %s이면 %s으로 합친다", async (output, expected) => {
  await openTask(usage.since, [{ ...call, status: "partial", input: null, cacheRead: null, output }]);
  await screen.findByRole("region", { name: "AI 호출 내역" });
  expect(pair("AI 호출 1회 · 미확인 1건 · 진행 중 0건")).toContain(expected);
});

it.each([
  ["수집 전 작업", "2026-12-31T01:00:00Z", /^AI 호출수집 전$/],
  ["호출이 없던 작업", usage.since, /^기록된 AI 호출이 없어요\.$/],
])("호출 기록이 없으면 %s을 구분한다", async (_, since, expected) => {
  await openTask(since, []);
  expect(await screen.findByText((_text, element) => expected.test(element?.textContent ?? "") && element?.tagName !== "SPAN")).toBeTruthy();
});

it("게시 기록은 AI 호출을 조회하지 않는다", async () => {
  const fetchMock = await openTask(usage.since, [], { kind: "release", type: "publish" });
  expect(screen.getByRole("region", { name: "작업 상세" })).toBeTruthy();
  expect(fetchMock.mock.calls.some(([url]) => url.includes("usage/calls"))).toBe(false);
});
