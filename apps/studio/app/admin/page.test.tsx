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
    name: "운영자 계정으로 로그인",
  });
  expect(login.getAttribute("href")).toBe("/v1/admin/cognito/start");
  expect(
    screen.getByText(
      /Cognito 로그인 화면에서 임시 비밀번호를 변경하고 인증 앱을 등록한 뒤.*6자리 코드/,
    ),
  ).toBeTruthy();
  expect(
    screen.getByText(
      /만료되면 다시 로그인.*접속할 수 없거나 인증 기기를 잃어버렸다면 지정 관리자/,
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
  ["failed", "인증을 완료하지 못했습니다. 다시 로그인해 주세요."],
  ["denied", "이 계정에 운영자 접근 권한이 없습니다."],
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
    "이 운영 화면에 접근할 권한이 없습니다.",
  );
  expect(screen.queryByRole("navigation", { name: "운영 메뉴" })).toBeNull();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith("/v1/admin/me", expect.any(Object));
});

it("서비스 오류 후 다시 시도하면 운영자 접근 권한을 다시 확인한다", async () => {
  const fetchMock = mockAdminResponse(401).mockResolvedValueOnce({
    ok: false,
    status: 503,
  });
  render(<AdminPage />);

  fireEvent.click(await screen.findByRole("button", { name: "다시 시도" }));
  expect(
    await screen.findByRole("link", { name: "운영자 계정으로 로그인" }),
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
    if (path === "overview") return json(summary);
    if (path === "support/requests") return json([row]);
    if (path === "controls?limit=20") return json([]);
    throw new Error("Unexpected request: " + path);
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<AdminPage />);
  return fetchMock;
}

it("현황에서 지원 목록을 열고 조회 전용에는 상세와 변경을 노출하지 않는다", async () => {
  const fetchMock = mockOperations("viewer");
  fireEvent.click(await screen.findByRole("button", { name: "지원 요청 미해결 1건" }));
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
    if (path === "overview" && applied) return json({
      ...summary,
      sites: [{ ...summary.sites[0], siteBlocked: { ai: false, publish: false } }],
    });
  });
  fireEvent.click(await screen.findByRole("button", { name: "작업 기록" }));
  fireEvent.click(await screen.findByRole("button", { name: "작업 상세 job-a" }));
  fireEvent.click(screen.getByRole("button", { name: "이 사이트 작업 제어" }));
  expect((await screen.findByLabelText<HTMLSelectElement>("적용 범위")).value).toBe("site-a");
  expect(screen.getByText("사이트 자체 설정 · 중지")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("변경 사유"), { target: { value: "점검 종료" } });
  fireEvent.click(screen.getByRole("button", { name: "AI 생성 재개 검토" }));
  const confirm = within(screen.getByRole("region", { name: "작업 제어 확인" }));
  expect(confirm.getByText("이 사이트의 자체 설정을 재개합니다. 전체 중지는 계속 적용됩니다.")).toBeTruthy();
  expect(confirm.getByText("범위 · site-a")).toBeTruthy();
  expect(confirm.getByText("사유 · 점검 종료")).toBeTruthy();
  fireEvent.click(confirm.getByRole("button", { name: "AI 생성 재개 실행" }));
  fireEvent.click(await screen.findByRole("button", { name: "같은 요청 다시 시도" }));
  expect(await screen.findByText("사이트 자체 설정 · 허용")).toBeTruthy();
  expect(screen.getByText("사이트에 적용 중 · 중지")).toBeTruthy();
  expect(screen.getByText("작업 제어를 적용했습니다.")).toBeTruthy();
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
    if (path === "overview" && posted) return json({ ...summary, blocked: { ai: true, publish: true } });
  });
  fireEvent.click(await screen.findByRole("button", { name: "작업 제어" }));
  fireEvent.change(await screen.findByLabelText("작업 종류"), { target: { value: "publish" } });
  fireEvent.change(screen.getByLabelText("변경 사유"), { target: { value: "전환 점검" } });
  fireEvent.click(screen.getByRole("button", { name: "게시 중지 검토" }));
  fireEvent.click(screen.getByRole("button", { name: "게시 중지 실행" }));
  expect(await screen.findByText("이미 중지된 상태라 바뀐 내용이 없습니다. 입력한 사유는 이력에 남지 않았습니다.")).toBeTruthy();
  expect(screen.queryByText("작업 제어를 적용했습니다.")).toBeNull();
  expect(await screen.findByRole("button", { name: "게시 재개 검토" })).toBeTruthy();
});

it("전체 게시 변경이 409이면 새 설정을 조회하고 같은 요청을 자동 전송하지 않는다", async () => {
  let conflict = false;
  const fetchMock = mockOperations("admin", (path) => {
    if (path === "controls") {
      conflict = true;
      return { ok: false, status: 409 };
    }
    if (path === "overview" && conflict) return json({
      ...summary,
      blocked: { ai: true, publish: true },
    });
  });
  fireEvent.click(await screen.findByRole("button", { name: "작업 제어" }));
  fireEvent.change(await screen.findByLabelText("작업 종류"), { target: { value: "publish" } });
  fireEvent.change(screen.getByLabelText("변경 사유"), { target: { value: "전환 점검" } });
  fireEvent.click(screen.getByRole("button", { name: "게시 중지 검토" }));
  expect(screen.getByText("범위 · 전체 사이트")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "게시 중지 실행" }));
  expect((await screen.findByRole("alert")).textContent).toContain("변경이 충돌했습니다");
  expect(await screen.findByRole("button", { name: "게시 재개 검토" })).toBeTruthy();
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
  expect((await screen.findByRole("alert")).textContent).toBe("변경 이력을 불러오지 못했습니다.");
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
  incidents: [recovered, incident],
};
const restorePath = "incidents/run-a/restore";

async function openIncidents() {
  fireEvent.click(await screen.findByRole("button", { name: "장애" }));
  return screen.findByRole("list", { name: "장애 기록" });
}

it("장애 이벤트를 최신순으로 섞어 보여 주고 승인에 버전과 키를 보낸다", async () => {
  const fetchMock = mockOperations("admin", (path) => {
    if (path === "incidents") return json(incidentFeed);
    if (path === restorePath) return json({ ...incident, status: "restoring", version: 5 });
  });
  const entries = within(await openIncidents()).getAllByRole("listitem");
  expect(entries.map((item) => item.querySelector("strong")?.textContent)).toEqual([
    "정상 복구 확인", "복원 승인 요청", "공개 페이지 확인 실패", "공개 페이지 확인 실패",
  ]);
  expect(entries[0].textContent).toContain("복구까지 1분 15초");
  expect(entries[1].textContent).toContain("현재 상태 · 승인 대기");
  expect(entries[3].textContent).toContain("페이지가 열리지 않음");
  expect(screen.getByText("승인 대기 1건 · 진행 중 1건")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 검토" }));
  expect(screen.getByText("버전 5 → 버전 3")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 승인" }));
  expect(await screen.findByText(/복원을 승인했습니다/)).toBeTruthy();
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
  expect(await screen.findByRole("list", { name: "장애 기록" })).toBeTruthy();
  expect(sessionStorage.length).toBe(0);
});

it("조회 전용에는 장애 기록만 보이고 복원 검토가 없다", async () => {
  mockOperations("viewer", (path) => path === "incidents" ? json(incidentFeed) : undefined);
  await openIncidents();
  expect(screen.getByText("복원할 버전 3 · release-3")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /복원/ })).toBeNull();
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
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 검토" }));
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 승인" }));
  expect((await screen.findByRole("alert")).textContent).toContain(message);
  expect(screen.queryByRole("region", { name: "site-a 복원 확인" })).toBeNull();
  await waitFor(() =>
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith("/incidents"))).toHaveLength(2));
});

it("복원 승인 결과를 모르면 같은 키로 다시 시도한다", async () => {
  let failed = false;
  const fetchMock = mockOperations("admin", (path) => {
    if (path === "incidents") return json(incidentFeed);
    if (path !== restorePath) return;
    if (failed) return json({ ...incident, status: "restoring", version: 5 });
    failed = true;
    return { ok: false, status: 500 };
  });
  await openIncidents();
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 검토" }));
  fireEvent.click(screen.getByRole("button", { name: "site-a 복원 승인" }));
  fireEvent.click(await screen.findByRole("button", { name: "site-a 같은 요청 다시 시도" }));
  expect(await screen.findByText(/복원을 승인했습니다/)).toBeTruthy();
  const posts = fetchMock.mock.calls.filter(([url]) => url.endsWith("/restore"));
  expect(posts).toHaveLength(2);
  expect(posts[0][1]).toEqual(posts[1][1]);
});

it("15초마다 배경 조회하고 확인 중에는 멈추며 실패하면 이전 목록을 유지한다", async () => {
  let failing = false;
  const fetchMock = mockOperations("admin", (path) => {
    if (path === "incidents") return failing ? { ok: false, status: 500 } : json(incidentFeed);
  });
  const feeds = () => fetchMock.mock.calls.filter(([url]) => url.endsWith("/incidents"));
  await screen.findByRole("button", { name: "장애" });
  vi.useFakeTimers();
  try {
    fireEvent.click(screen.getByRole("button", { name: "장애" }));
    await act(() => vi.advanceTimersByTimeAsync(0));
    failing = true;
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(feeds()).toHaveLength(2);
    expect(feeds()[1][1].headers).toEqual({ "X-GRIGO-Background": "1" });
    expect(screen.getByText(/이전 정보일 수 있습니다/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "site-a 복원 검토" }));
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(feeds()).toHaveLength(2);
  } finally {
    vi.useRealTimers();
  }
});
