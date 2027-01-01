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
  sessionStorage.removeItem(TAB.version);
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
