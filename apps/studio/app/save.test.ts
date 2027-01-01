// @vitest-environment jsdom
import { cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import * as api from "./api";
import { useDraftSave } from "./save";
import { TAB } from "./tab";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  sessionStorage.removeItem(TAB.version);
  sessionStorage.removeItem(TAB.saving);
  sessionStorage.removeItem(TAB.unsaved);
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
