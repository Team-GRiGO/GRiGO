// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useDraftSave } from "./save";
import { TAB } from "./tab";
import { PUBLISH_BLOCKS } from "./talk";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  sessionStorage.removeItem(TAB.version);
  sessionStorage.removeItem(TAB.unsaved);
});

const photo = (image: string) => ({
  jobId: "job",
  revision: 1,
  spec: { schemaVersion: 2, blocks: [{ type: "Cards", id: "card", text: "", props: { image } }] },
});

it("사진 50장 한도는 저장을 중단하지 않고 되돌리기와 대체 사진 저장을 허용한다", async () => {
  const saved = photo("asset_previous");
  const rejected = photo("asset_upload_" + "a".repeat(32));
  const next = photo("asset_another");
  const fetch = vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ ...saved, version: 1 }))
    .mockResolvedValueOnce(Response.json({ detail: "SITE_IMAGE_LIMIT" }, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ ...next, version: 2 }));
  const canChoose = vi.fn(async () => false);
  const { result, rerender } = renderHook((draft) => useDraftSave({
    site: "a", draft, checking: false, paused: false, onExpired: vi.fn(), canChoose,
  }), { initialProps: saved });
  const flush = () => act(async () => { await result.current.flush(); });
  await flush();
  rerender(rejected);
  await flush();
  expect(result.current.trouble).toContain("50장");
  expect(PUBLISH_BLOCKS.SITE_IMAGE_LIMIT).toContain("50장");
  expect(result.current.conflict).toBeUndefined();
  expect(canChoose).not.toHaveBeenCalled();
  await flush();
  expect(fetch).toHaveBeenCalledTimes(2);
  rerender(saved);
  expect(result.current.trouble).toBe("");
  expect(result.current.isSaved()).toBe(true);
  rerender(next);
  await flush();
  expect(result.current.isSaved()).toBe(true);
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(sessionStorage.getItem(TAB.version)).toBe("2");
});
