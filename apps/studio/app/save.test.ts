// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import * as api from "./api";
import { useDraftSave } from "./save";
import { TAB } from "./tab";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  for (const key of [TAB.version, TAB.unsaved, TAB.saving])
    sessionStorage.removeItem(key);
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
