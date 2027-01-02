// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import * as api from "./api";
import type { Draft } from "./editor";
import { SAVE_REJECTED, useDraftSave } from "./save";
import { TAB } from "./tab";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  for (const key of [TAB.version, TAB.unsaved, TAB.saving])
    sessionStorage.removeItem(key);
});

it("AI 요청이 거절돼도 이 탭과 같은 작업·내용이면 버전만 맞춘다", async () => {
  const draft = photoDraft("asset_stock_ready");
  vi.spyOn(api, "loadDraft").mockResolvedValue({ ...draft, version: 2 });
  const { result } = renderHook(() => useDraftSave({
    site: "a", checking: false, draft, paused: true, onExpired: vi.fn(), canChoose: vi.fn(),
  }));
  let conflict: boolean | undefined;
  await act(async () => { conflict = await result.current.changed("a", () => false); });
  expect(conflict).toBe(false);
  expect(result.current.version).toBe(2);
  expect(result.current.conflict).toBeUndefined();
  expect(result.current.isSaved()).toBe(true);
});

it("이 탭의 완료 작업과 예상 버전이 같을 때 동기화한다", async () => {
  const mine = photoDraft("asset_stock_ready");
  const shown = { ...mine, jobId: "published", version: 4 };
  vi.spyOn(api, "loadDraft").mockResolvedValue(shown);
  const { result } = renderHook(() => useDraftSave({
    site: "a", checking: false, draft: mine, paused: true, onExpired: vi.fn(), canChoose: vi.fn(),
  }));
  let conflict: boolean | undefined;
  await act(async () => {
    conflict = await result.current.changed("a", (server) => server.jobId === shown.jobId && server.version === 4);
  });
  expect(conflict).toBe(false);
  expect(result.current.version).toBe(4);
  expect(result.current.conflict).toBeUndefined();
});

it("알고 있는 작업 뒤에도 다른 저장이 이어졌으면 버전을 채우지 않고 묻는다", async () => {
  const mine = photoDraft("asset_stock_ready");
  const server = { ...mine, jobId: "completed", version: 4 };
  vi.spyOn(api, "loadDraft").mockResolvedValue(server);
  const { result } = renderHook(() => useDraftSave({
    site: "a", checking: false, draft: mine, paused: true, onExpired: vi.fn(), canChoose: vi.fn(),
  }));
  let conflict: boolean | undefined;
  await act(async () => {
    conflict = await result.current.changed("a", (saved) => saved.jobId === "completed" && saved.version === 2);
  });
  expect(conflict).toBe(true);
  expect(result.current.version).toBe(0);
  expect(result.current.conflict?.server).toEqual(server);
});

it("이전 API가 기준 공개본을 응답에서 생략해도 같은 초안은 한 번만 저장한다", async () => {
  const draft = {
    jobId: "job",
    revision: 1,
    spec: {
      schemaVersion: 1,
      blocks: [{ id: "title", type: "title", text: "첫 제목" }],
    },
  };
  const save = vi
    .spyOn(api, "saveDraft")
    .mockResolvedValueOnce({ ...draft, version: 1 })
    // 회귀가 생겨도 시험이 무한히 반복되지 않게 두 번째 요청은 실패시킨다.
    .mockRejectedValue(new Error("unexpected second save"));
  const { result } = renderHook(() =>
    useDraftSave({
      site: "founder-a",
      checking: false,
      draft: { ...draft, baseRelease: "v1" },
      paused: false,
      onExpired: vi.fn(),
      canChoose: async () => false,
    }),
  );

  expect(await result.current.flush()).toBe(false);
  expect(save).toHaveBeenCalledOnce();
  expect(save).toHaveBeenCalledWith("founder-a", {
    ...draft,
    baseRelease: "v1",
    version: 0,
  });
  expect(sessionStorage.getItem(TAB.version)).toBe("1");
  expect(result.current.isSaved()).toBe(true);
});

it.each(["수정 직후", "저장 재시도", "늦은 실패"])("%s에 AI 요청을 재전송하면 이전 초안의 저장을 멈추고 작업 종료 후 재개한다", async (scenario) => {
  vi.useFakeTimers();
  try {
    const draft = {
      jobId: "job",
      revision: 1,
      spec: { schemaVersion: 1, blocks: [{ id: "title", type: "title", text: "이전 제목" }] },
    };
    const save = vi.spyOn(api, "saveDraft");
    let fail!: () => void;
    const delayed = new Promise<never>((_, reject) => { fail = () => reject(new Error("503")); });
    if (scenario === "저장 재시도") save.mockRejectedValueOnce(new Error("503"));
    if (scenario === "늦은 실패") save.mockReturnValueOnce(delayed);
    save.mockResolvedValue({ ...draft, version: 1 });
    const { result, rerender } = renderHook(
      (paused) => useDraftSave({ site: "founder-a", checking: false, draft, paused, onExpired: vi.fn(), canChoose: async () => false }),
      { initialProps: false },
    );
    if (scenario === "저장 재시도") await act(async () => { await result.current.flush(); });
    if (scenario === "늦은 실패") await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    const attempts = scenario === "수정 직후" ? 0 : 1;
    expect(save).toHaveBeenCalledTimes(attempts);
    rerender(true);
    await act(async () => {
      if (scenario === "늦은 실패") fail();
      await vi.advanceTimersByTimeAsync(6_000);
    });
    expect(save).toHaveBeenCalledTimes(attempts);
    expect(result.current.currentVersion()).toBe(0);
    rerender(false);
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(save).toHaveBeenCalledTimes(attempts + 1);
    expect(result.current.currentVersion()).toBe(1);
  } finally {
    vi.useRealTimers();
  }
});

const photoDraft = (image: string) => ({
  jobId: "job",
  revision: 1,
  spec: {
    schemaVersion: 2,
    blocks: [{ id: "hero", type: "HeroFull", text: "", props: { backgroundImage: image } }],
  },
});

it("사진 확인이 늦게 실패해도 AI 작업 중에는 재저장하지 않고 작업 종료 뒤에만 버전을 올린다", async () => {
  vi.useFakeTimers();
  try {
    const draft = photoDraft("asset_stock_ready");
    let finish!: (response: Response) => void;
    const fetch = vi.spyOn(globalThis, "fetch")
      .mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }))
      .mockResolvedValueOnce(Response.json({ ...draft, version: 1 }));
    const { result, rerender } = renderHook(
      (paused) => useDraftSave({ site: "a", draft, checking: false, paused, onExpired: vi.fn(), canChoose: async () => false }),
      { initialProps: false },
    );
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(fetch).toHaveBeenCalledOnce();
    rerender(true);
    await act(async () => {
      finish(Response.json({ detail: "STOCK_PHOTO_CHECK_FAILED" }, { status: 503 }));
      await vi.advanceTimersByTimeAsync(6_000);
    });
    expect(fetch).toHaveBeenCalledOnce();
    expect(result.current.trouble).toContain("공용 사진을 확인하지 못했어요");
    expect(result.current.conflict).toBeUndefined();
    expect(await result.current.savedHereSince(draft, 0)).toBe(false);
    rerender(false);
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(await result.current.savedHereSince(draft, 0)).toBe(true);
    expect(result.current.trouble).toBe("");
  } finally {
    vi.useRealTimers();
  }
});

it("보류 사진은 공개 충돌로 처리하지 않고 교체한 뒤 자동 저장을 이어간다", async () => {
  const replacement = photoDraft("asset_stock_ready");
  const fetch = vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ detail: "STOCK_PHOTO_UNAVAILABLE" }, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ ...replacement, version: 1 }));
  const canChoose = vi.fn(async () => false);
  const { result, rerender } = renderHook(
    (draft) => useDraftSave({ site: "a", draft, checking: false, paused: false, onExpired: vi.fn(), canChoose }),
    { initialProps: photoDraft("asset_stock_held") },
  );
  await act(async () => { await result.current.flush(); });
  expect(result.current.trouble).toMatch(/공용 사진.*색과 사진 바꾸기.*적용/);
  expect(result.current.conflict).toBeUndefined();
  expect(canChoose).not.toHaveBeenCalled();
  await act(async () => { await result.current.flush(); });
  expect(fetch).toHaveBeenCalledOnce();
  rerender(replacement);
  await act(async () => { await result.current.flush(); });
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(result.current.isSaved()).toBe(true);
  expect(result.current.trouble).toBe("");
});

it("지원이 끝난 섹션은 AI 수정 재시도 대신 변환 방법과 한도 보존을 안내한다", async () => {
  const fetch = vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ detail: "RETIRED_SECTION_MIGRATION_REQUIRED" }, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ detail: "invalid job or revision" }, { status: 409 }));
  const send = () => api.edit("a", "job", {
    spec: photoDraft("asset_stock_ready").spec, revision: 1, request: "제목을 바꿔줘",
  }, "edit").catch((error) => error);
  const issue = api.editIssue(await send());
  expect(issue).toContain("관리자");
  expect(issue).toContain("섹션 변환");
  expect(issue).toContain("차감되지 않았어요");
  expect(issue).not.toMatch(/다시|새로고침|RETIRED/);
  expect(fetch).toHaveBeenCalledOnce();
  expect(api.editIssue(await send())).toBeUndefined();
});

it("공용 사진 수정이 필요한 섹션 번호를 보여 준다", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
    Response.json({ detail: "STOCK_PHOTO_REPLACE_FIRST:2,4" }, { status: 409 }),
  );
  const failure = await api.reopen("a", "test", "request").catch((e) => e);
  expect(api.stockPhotoIssue(failure)).toContain("2, 4번째 섹션");
  expect(api.editIssue(failure)).toContain("2, 4번째 섹션");
});

it("직접 고른 사진이 보류되면 같은 AI 요청을 반복하지 않고 직접 교체하는 방법을 안내한다", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
    Response.json({ detail: "STOCK_PHOTO_UNAVAILABLE" }, { status: 409 }),
  );
  const failure = await api.edit("a", "job", {
    spec: photoDraft("asset_stock_held").spec, revision: 1, request: "공용 사진을 모두 바꿔줘",
  }, "edit").catch((e) => e);
  expect(fetch).toHaveBeenCalledOnce();
  expect(api.editIssue(failure)).toMatch(/공용 사진.*색과 사진 바꾸기.*적용/);
  expect(api.editIssue(failure)).not.toMatch(/되돌리기|새로고침|모두 바꿔줘/);
});

it("추가 페이지 저장·공개·다시 열기에서 보류 위치를 보여 주고 삭제보다 사진 교체를 먼저 안내한다", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    Response.json({ detail: "STOCK_PHOTO_UNAVAILABLE:about-us:1,3" }, { status: 409 }));
  const publish = await api.publish("a", { slug: "test" }, "send").catch((error) => error);
  const reopen = await api.reopen("a", "test", "again").catch((error) => error);
  const save = await api.sitePages("a", [{
    path: "about-us", title: "안내", spec: photoDraft("asset_stock_held").spec,
  }], 1).catch((error) => error);
  for (const error of [save, publish, reopen]) {
    expect(api.heldPhotoPage(error)).toEqual({ path: "about-us", sections: "1, 3" });
    expect(api.stockPhotoIssue(error)).toMatch(/\/about-us의 1, 3번째 섹션.*색과 사진 바꾸기.*적용[\s\S]+먼저 복사[\s\S]+섹션을 삭제[\s\S]+다시 만들어/);
  }
  expect(fetch).toHaveBeenCalledTimes(3);
});

it("알 수 없는 사진 경로를 노출하거나 다시 열기 성공으로 오인하지 않는다", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(Response.json({
    detail: "STOCK_PHOTO_UNAVAILABLE:https://outside.invalid:1",
  }, { status: 409 }));
  const failure = await api.reopen("a", "test", "again").catch((error) => error);
  expect(api.heldPhotoPage(failure)).toBeUndefined();
  expect(api.stockPhotoIssue(failure)).toContain("공용 사진");
  expect(api.stockPhotoIssue(failure)).not.toContain("outside");
  expect(fetch).toHaveBeenCalledOnce();
});

it.each([
  [409, "STOCK_PHOTO_UNAVAILABLE", "다른 사진"],
  [503, "STOCK_PHOTO_CHECK_FAILED", "잠시 후"],
] as const)("공용 사진 %s 거절은 재공개 성공이나 진행 중으로 표시하지 않는다", async (status, detail, action) => {
  const fetch = vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ detail }, { status }));
  const failure = await api.reopen("a", "test", "request").catch((e) => e);
  const { MAKE_REASONS, FIX_REASONS } = await import("./talk");
  expect(api.stockPhotoIssue(failure)).toContain(action);
  expect(MAKE_REASONS[detail]).toBe(api.stockPhotoIssue(failure));
  expect(FIX_REASONS[detail]).toBe(api.stockPhotoIssue(failure));
  expect(fetch).toHaveBeenCalledOnce();
});

// 기준 공개본을 고른 저장이 답 없이 끊긴 뒤, 더 고친 내용의 저장이 거절된 상황
async function lateSave(serverBase: string) {
  const first = {
    jobId: "job",
    revision: 1,
    baseRelease: "v1",
    spec: {
      schemaVersion: 1,
      blocks: [{ id: "title", type: "title", text: "첫 제목" }],
    },
  };
  const next = {
    ...first,
    spec: {
      schemaVersion: 1,
      blocks: [{ id: "title", type: "title", text: "고친 제목" }],
    },
  };
  const server = { ...first, baseRelease: serverBase, version: 1 };
  // 실제 저장 요청이 다른 창의 저장으로 거절됐을 때의 오류. 탭을 닫아도 끝까지 보내는 요청인지도 본다.
  const sent = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValue(Response.json({ detail: api.DRAFT_CHANGED }, { status: 409 }));
  const refused = await api.saveDraft("founder-a", { ...next, version: 0 }).catch((e) => e);
  expect(api.detailOf(refused)).toBe(api.DRAFT_CHANGED);
  expect(sent.mock.calls[0][1]).toMatchObject({ keepalive: true });
  expect(JSON.parse(String(sent.mock.calls[0][1]?.body)).baseRelease).toBe("v1");
  const save = vi
    .spyOn(api, "saveDraft")
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockRejectedValueOnce(refused)
    .mockResolvedValueOnce({ ...next, version: 2 })
    .mockRejectedValue(new Error("unexpected save"));
  vi.spyOn(api, "loadDraft").mockResolvedValue(server);
  const { result, rerender } = renderHook(
    ({ draft }) =>
      useDraftSave({
        site: "founder-a",
        checking: false,
        draft,
        paused: false,
        onExpired: vi.fn(),
        canChoose: async () => false,
      }),
    { initialProps: { draft: first } },
  );
  await act(() => result.current.flush());
  rerender({ draft: next });
  let elsewhere;
  await act(async () => {
    elsewhere = await result.current.flush();
  });
  return { result, save, next, server, elsewhere };
}
// 닫기 전에 브라우저가 묻는지
const asks = () =>
  !window.dispatchEvent(new Event("beforeunload", { cancelable: true }));

it("늦게 닿은 내 저장은 기준 공개본까지 같으면 묻지 않고 이어서 저장한다", async () => {
  const { result, save, next, elsewhere } = await lateSave("v1");
  expect(elsewhere).toBe(false);
  expect(result.current.conflict).toBeUndefined();
  expect(save).toHaveBeenCalledTimes(3);
  expect(save).toHaveBeenLastCalledWith("founder-a", { ...next, version: 1 });
  expect(result.current.isSaved()).toBe(true);
  expect(asks()).toBe(false);
});

it("내용이 같아도 기준 공개본이 다르면 다른 창의 저장으로 보고 묻는다", async () => {
  const { result, save, server, elsewhere } = await lateSave("v2");
  expect(elsewhere).toBe(true);
  expect(result.current.conflict).toEqual({ server });
  expect(save).toHaveBeenCalledTimes(2);
  expect(asks()).toBe(true);
});

it("서버의 초안과 기준 공개본만 다르면 그 번호를 받아 한 번 저장한다", async () => {
  const draft = {
    jobId: "job",
    revision: 1,
    baseRelease: "v3",
    spec: {
      schemaVersion: 1,
      blocks: [{ id: "title", type: "title", text: "첫 제목" }],
    },
  };
  vi.spyOn(api, "loadDraft").mockResolvedValue({ ...draft, baseRelease: undefined, version: 4 });
  const save = vi
    .spyOn(api, "saveDraft")
    .mockResolvedValueOnce({ ...draft, version: 5 })
    .mockRejectedValue(new Error("unexpected second save"));
  const { result } = renderHook(() =>
    useDraftSave({
      site: "founder-a",
      checking: false,
      draft,
      paused: false,
      onExpired: vi.fn(),
      canChoose: async () => false,
    }),
  );
  await act(async () => {
    result.current.sync(draft);
    await result.current.flush();
  });
  expect(save).toHaveBeenCalledOnce();
  expect(save).toHaveBeenCalledWith("founder-a", { ...draft, version: 4 });
  expect(result.current.conflict).toBeUndefined();
  expect(result.current.isSaved()).toBe(true);
});

// 다른 창의 공개를 확인하고 기준 공개본을 고른 초안. 공개하면 서버가 revision을 올리고 기준 공개본을 지운다.
const pageOf = (text: string) => ({
  schemaVersion: 1,
  blocks: [{ id: "title", type: "title", text }],
});
const chosen = { jobId: "job", revision: 1, baseRelease: "v1", spec: pageOf("첫 제목") };
const shipped = { ...chosen, revision: 2, baseRelease: undefined };
function open(draft: Parameters<typeof useDraftSave>[0]["draft"]) {
  return renderHook(
    (props) =>
      useDraftSave({
        site: "founder-a",
        checking: false,
        draft: props.draft,
        paused: false,
        onExpired: vi.fn(),
        canChoose: async () => false,
      }),
    { initialProps: { draft } },
  );
}

it("공개 충돌에서 서버 초안이 없으면 새 생성에만 버전 0을 쓰고 이 창의 저장 기준은 유지한다", async () => {
  sessionStorage.setItem(TAB.version, "7");
  const request = vi.fn().mockResolvedValueOnce(new Response(null, { status: 404 }));
  vi.stubGlobal("fetch", request);
  const { result } = open(chosen);
  await expect(result.current.versionOfShown("a", [chosen])).resolves.toBe(0);
  expect(result.current.currentVersion()).toBe(7);
  expect(request).toHaveBeenCalledOnce();
  expect(request).toHaveBeenCalledWith(expect.stringMatching(/\/founder-a\/draft$/), expect.objectContaining({ method: "GET" }));
});

it.each([401, 403, 429, 503])("공개 충돌에서 초안 조회가 %i로 실패하면 초안이 없다고 간주하지 않는다", async (status) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(new Response(null, { status })));
  const { result } = open(chosen);
  await expect(result.current.versionOfShown("a", [chosen])).rejects.toMatchObject({ status });
});

it("재시도 중인 창의 자동 저장은 기다리되 같은 내용을 서버에서 읽은 버전은 채택하지 않는다", async () => {
  vi.useFakeTimers();
  try {
    sessionStorage.setItem(TAB.version, "4");
    let finish!: (value: api.SavedDraft) => void;
    const save = vi.spyOn(api, "saveDraft").mockReturnValueOnce(
      new Promise((resolve) => { finish = resolve; }),
    );
    const { result } = open(shipped);
    expect(await result.current.savedHereSince(shipped, 4)).toBe(false);
    expect(save).not.toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(save).toHaveBeenCalledOnce();
    const pending = result.current.savedHereSince(shipped, 4);
    await act(async () => {
      finish({ ...shipped, version: 5 });
      expect(await pending).toBe(true);
    });
    expect(await result.current.savedHereSince(shipped, 5)).toBe(false);
    vi.spyOn(api, "loadDraft").mockResolvedValueOnce({ ...shipped, version: 6 });
    await result.current.load("founder-a", () => true);
    expect(result.current.currentVersion()).toBe(6);
    expect(await result.current.savedHereSince(shipped, 4)).toBe(false);
    expect(save).toHaveBeenCalledOnce();
  } finally {
    vi.useRealTimers();
  }
});

it("저장한 초안을 공개해 기준 공개본이 지워져도 닫을 때 묻지 않고 다시 저장하지 않는다", async () => {
  const save = vi
    .spyOn(api, "saveDraft")
    .mockResolvedValueOnce({ ...chosen, version: 1 })
    .mockRejectedValue(new Error("unexpected second save"));
  const { result, rerender } = open(chosen);
  await act(() => result.current.flush());
  expect(asks()).toBe(false);
  rerender({ draft: shipped });
  expect(asks()).toBe(false);
  expect(result.current.isSaved()).toBe(true);
  await act(() => result.current.flush());
  expect(save).toHaveBeenCalledOnce();
});

it("공개 중에 보낸 저장의 답이 공개 뒤에 와도 닫을 때 묻지 않고 다시 저장하지 않는다", async () => {
  let answer = (_: api.SavedDraft) => {};
  const save = vi
    .spyOn(api, "saveDraft")
    .mockReturnValueOnce(new Promise((done) => (answer = done)))
    .mockRejectedValue(new Error("unexpected second save"));
  const { result, rerender } = open(chosen);
  const flushed = result.current.flush();
  await vi.waitFor(() => expect(save).toHaveBeenCalledOnce());
  rerender({ draft: shipped });
  // 답을 받기 전에는 서버에 있는지 모른다.
  expect(asks()).toBe(true);
  await act(async () => {
    answer({ ...chosen, version: 1 });
    await flushed;
  });
  expect(asks()).toBe(false);
  expect(save).toHaveBeenCalledOnce();
});

it.each([
  ["공개한 뒤 내용을 고쳤으면", { ...shipped, spec: pageOf("고친 제목") }],
  ["공개하지 않았는데 기준 공개본만 지워졌으면", { ...chosen, baseRelease: undefined }],
  ["공개 번호가 올라도 다른 기준 공개본을 골랐으면", { ...chosen, revision: 2, baseRelease: "v2" }],
])("%s 닫을 때 묻는다", async (_, next) => {
  vi.spyOn(api, "saveDraft")
    .mockResolvedValueOnce({ ...chosen, version: 1 })
    .mockRejectedValue(new TypeError("Failed to fetch"));
  const { result, rerender } = open(chosen);
  await act(() => result.current.flush());
  rerender({ draft: next });
  expect(result.current.isSaved()).toBe(false);
  expect(asks()).toBe(true);
});

it("저장하지 못한 채 공개했으면 닫을 때 계속 묻는다", async () => {
  vi.spyOn(api, "saveDraft").mockRejectedValue(new TypeError("Failed to fetch"));
  const { result, rerender } = open(chosen);
  await act(() => result.current.flush());
  rerender({ draft: shipped });
  expect(result.current.isSaved()).toBe(false);
  expect(asks()).toBe(true);
});

// 기준 공개본을 고른 저장의 답이 끊긴 채 공개하고, 더 고친 내용의 저장이 거절된 상황
async function lateAfterPublish(server: api.SavedDraft) {
  const next = { ...shipped, spec: pageOf("고친 제목") };
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    Response.json({ detail: api.DRAFT_CHANGED }, { status: 409 }),
  );
  const refused = await api.saveDraft("founder-a", { ...next, version: 0 }).catch((e) => e);
  const save = vi
    .spyOn(api, "saveDraft")
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockRejectedValueOnce(refused)
    .mockResolvedValueOnce({ ...next, version: 2 })
    .mockRejectedValue(new Error("unexpected save"));
  vi.spyOn(api, "loadDraft").mockResolvedValue(server);
  const { result, rerender } = open(chosen);
  await act(() => result.current.flush());
  rerender({ draft: next });
  await act(() => result.current.flush());
  return { result, save, next };
}

it("답을 못 받은 내 저장은 공개로 기준 공개본이 지워져도 묻지 않고 이어서 저장한다", async () => {
  const { result, save, next } = await lateAfterPublish({ ...shipped, version: 1 });
  expect(result.current.conflict).toBeUndefined();
  expect(save).toHaveBeenCalledTimes(3);
  expect(save).toHaveBeenLastCalledWith("founder-a", { ...next, version: 1 });
  expect(asks()).toBe(false);
});

it.each([
  ["다른 기준 공개본을 골랐으면", { ...shipped, baseRelease: "v2", version: 1 }],
  ["공개 없이 기준 공개본이 지워졌으면", { ...chosen, baseRelease: undefined, version: 1 }],
  ["그 뒤에 또 저장됐으면", { ...shipped, version: 2 }],
  ["내용이 다르면", { ...shipped, spec: pageOf("남의 제목"), version: 1 }],
])("공개를 거친 서버의 초안이 %s 다른 창의 저장으로 보고 묻는다", async (_, server) => {
  const { result, save } = await lateAfterPublish(server);
  expect(result.current.conflict).toEqual({ server });
  expect(save).toHaveBeenCalledTimes(2);
  expect(asks()).toBe(true);
});

const titled = (text: string, baseRelease?: string): Draft => ({
  jobId: "job",
  revision: 1,
  baseRelease,
  spec: { schemaVersion: 1, blocks: [{ id: "title", type: "title", text }] },
});

// 서버의 답을 차례로 정한다. 다 쓰면 연결이 끊긴 것으로 답해, 회귀가 생겨도 시험이 무한히 반복되지 않는다.
// 성공한 답은 이전 API처럼 기준 공개본을 생략한다.
function opened(draft: Draft, replies: (200 | 403 | 422 | 503 | "lost")[]) {
  const sent: [text: string | undefined, baseRelease: string | undefined][] = [];
  vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
    const { baseRelease, ...body } = JSON.parse(String(init.body));
    sent.push([body.spec.blocks[0].text, baseRelease]);
    const reply = replies.shift() ?? "lost";
    if (reply === "lost") throw new TypeError("Failed to fetch");
    return reply === 200
      ? Response.json({ ...body, version: sent.length })
      : Response.json({ detail: "unexpected edit" }, { status: reply });
  });
  const { result, rerender } = renderHook(
    (draft: Draft) =>
      useDraftSave({
        site: "founder-a",
        checking: false,
        draft,
        paused: false,
        onExpired: vi.fn(),
        canChoose: async () => false,
      }),
    { initialProps: draft },
  );
  return {
    result,
    sent,
    show: rerender,
    flush: () => act(() => result.current.flush()),
    leave: () => act(() => result.current.canLeave()),
  };
}

it("거절된 초안은 기준 공개본까지 같으면 다시 보내지 않고, 기준만 바뀌면 한 번만 더 보낸다", async () => {
  const { result, sent, show, flush } = opened(titled("거절될 제목", "v1"), [422, 422]);
  await flush();
  expect(result.current.trouble).toBe(SAVE_REJECTED);
  expect(result.current.isSaved()).toBe(false);

  show(titled("거절될 제목", "v1"));
  await flush();
  expect(sent).toEqual([["거절될 제목", "v1"]]);
  expect(result.current.trouble).toBe(SAVE_REJECTED);

  // 공개하거나 다른 창의 공개를 확인하면 본문은 그대로 두고 기준만 바뀐다.
  show(titled("거절될 제목"));
  await flush();
  await flush();
  expect(sent).toEqual([
    ["거절될 제목", "v1"],
    ["거절될 제목", undefined],
  ]);
  expect(result.current.trouble).toBe(SAVE_REJECTED);
  expect(result.current.isSaved()).toBe(false);
});

it("거절된 초안을 고치면 저장하고, 되돌리기와 다시 하기는 보내지 않고 안내만 맞춘다", async () => {
  const { result, sent, show, flush } = opened(titled("거절될 제목", "v1"), [422, 200]);
  await flush();
  show(titled("다시 고친 제목", "v1"));
  await flush();
  expect(result.current.trouble).toBe("");
  expect(result.current.isSaved()).toBe(true);

  show(titled("거절될 제목", "v1"));
  await flush();
  expect(result.current.trouble).toBe(SAVE_REJECTED);
  expect(result.current.isSaved()).toBe(false);

  show(titled("다시 고친 제목", "v1"));
  await flush();
  expect(result.current.trouble).toBe("");
  expect(result.current.isSaved()).toBe(true);
  expect(sent).toEqual([
    ["거절될 제목", "v1"],
    ["다시 고친 제목", "v1"],
  ]);
});

it("기준 공개본이 있는 초안도 저장 결과를 모르면 되돌린 내용을 다시 보낸다", async () => {
  const { result, sent, show, flush } = opened(titled("저장한 제목", "v1"), [200, "lost", 200]);
  await flush();
  show(titled("응답이 끊긴 제목", "v1"));
  await flush();
  show(titled("저장한 제목", "v1"));
  expect(result.current.isSaved()).toBe(false);
  await flush();
  expect(sent).toEqual([
    ["저장한 제목", "v1"],
    ["응답이 끊긴 제목", "v1"],
    ["저장한 제목", "v1"],
  ]);
  expect(result.current.isSaved()).toBe(true);
});

it("거절된 그대로면 사이트를 옮기지 않고, 다시 고쳤으면 안내가 남아 있어도 저장하고 옮긴다", async () => {
  const { result, sent, show, flush, leave } = opened(titled("거절될 제목"), [422, 200]);
  await flush();
  expect(await leave()).toBe(false);
  expect(sent).toHaveLength(1);

  show(titled("다시 고친 제목"));
  // 다시 고친 내용을 저장하기 전에는 앞선 안내가 남아 있다.
  expect(result.current.trouble).toBe(SAVE_REJECTED);
  expect(await leave()).toBe(true);
  expect(sent.map(([text]) => text)).toEqual(["거절될 제목", "다시 고친 제목"]);
  expect(result.current.isSaved()).toBe(true);
});

it.each([503, "lost", 422] as const)(
  "거절된 뒤 다시 고친 내용도 저장하지 못하면(%s) 사이트를 옮기지 않는다",
  async (reply) => {
    const { result, sent, show, flush, leave } = opened(titled("거절될 제목"), [422, reply]);
    await flush();
    show(titled("다시 고친 제목"));
    expect(await leave()).toBe(false);
    expect(sent.map(([text]) => text)).toEqual(["거절될 제목", "다시 고친 제목"]);
    expect(result.current.isSaved()).toBe(false);
  },
);

it("계정이 바뀌어 저장을 멈췄으면 저장된 내용으로 되돌려도 사이트를 옮기지 않는다", async () => {
  const { result, show, flush, leave } = opened(titled("저장한 제목"), [200, 403]);
  await flush();
  show(titled("고친 제목"));
  await flush();
  show(titled("저장한 제목"));
  expect(result.current.isSaved()).toBe(true);
  expect(await leave()).toBe(false);
});

it("사이트 이동은 응답을 잃은 자기 저장을 식별하고 최신 편집까지 저장한 뒤 허용한다", async () => {
  const first = titled("처음"), lost = titled("응답을 잃은 편집"), latest = titled("이동 직전 편집");
  vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ detail: api.DRAFT_CHANGED }, { status: 409 }));
  const refused = await api.saveDraft("founder-a", { ...latest, version: 1 }).catch((e) => e);
  const save = vi.spyOn(api, "saveDraft")
    .mockResolvedValueOnce({ ...first, version: 1 })
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockRejectedValueOnce(refused)
    .mockResolvedValueOnce({ ...latest, version: 3 });
  vi.spyOn(api, "loadDraft").mockResolvedValue({ ...lost, version: 2 });
  const { result, rerender } = renderHook((draft: Draft) => useDraftSave({
    site: "founder-a", checking: false, draft, paused: false,
    onExpired: vi.fn(), canChoose: async () => false,
  }), { initialProps: first });
  await act(async () => { await result.current.flush(); });
  rerender(lost);
  await act(async () => { await result.current.flush(); });
  rerender(latest);
  let canLeave = false;
  await act(async () => { canLeave = await result.current.canLeave(); });
  expect(canLeave).toBe(true);
  expect(save.mock.calls.map((call) => call[1].version)).toEqual([0, 1, 1, 2]);
  expect(result.current.version).toBe(3);
  expect(result.current.conflict).toBeUndefined();
  expect(result.current.isSaved()).toBe(true);
});

it("기존 충돌 호출은 같은 내용이어도 선택 팝업을 유지한다", async () => {
  const draft = photoDraft("asset_stock_ready");
  vi.spyOn(api, "loadDraft").mockResolvedValue({ ...draft, version: 2 });
  const { result } = renderHook(() => useDraftSave({
    site: "a", checking: false, draft, paused: true, onExpired: vi.fn(), canChoose: vi.fn(),
  }));
  await act(async () => { await result.current.changed("a"); });
  expect(result.current.version).toBe(0);
  expect(result.current.conflict?.server?.version).toBe(2);
});
