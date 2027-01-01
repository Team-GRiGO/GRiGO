// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import * as api from "./api";
import { useDraftSave } from "./save";
import { TAB } from "./tab";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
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

const photoDraft = (image: string) => ({
  jobId: "job",
  revision: 1,
  spec: {
    schemaVersion: 2,
    blocks: [{ id: "hero", type: "HeroFull", text: "", props: { backgroundImage: image } }],
  },
});

it("보류 사진은 공개 충돌로 처리하지 않고 교체한 뒤 자동 저장을 이어간다", async () => {
  const replacement = photoDraft("asset_stock_ready");
  const fetch = vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ detail: "STOCK_PHOTO_UNAVAILABLE" }, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ ...replacement, version: 1 }));
  const canChoose = vi.fn(async () => false);
  const { result, rerender } = renderHook(
    (draft) => useDraftSave({ site: "a", draft, paused: false, onExpired: vi.fn(), canChoose }),
    { initialProps: photoDraft("asset_stock_held") },
  );
  await act(async () => { await result.current.flush(); });
  expect(result.current.trouble).toMatch(/공용 사진/);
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

it("공용 사진 수정이 필요한 섹션 번호를 보여 준다", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
    Response.json({ detail: "STOCK_PHOTO_REPLACE_FIRST:2,4" }, { status: 409 }),
  );
  const failure = await api.reopen("a", "test", "request").catch((e) => e);
  expect(api.stockPhotoIssue(failure)).toContain("2, 4번째 섹션");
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
