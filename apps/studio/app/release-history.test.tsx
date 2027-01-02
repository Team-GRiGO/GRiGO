// @vitest-environment jsdom
import React, { useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ReleaseHistory } from "./release-history";

const api = vi.hoisted(() => ({
  releaseHistory: vi.fn(), publication: vi.fn(), releasePreview: vi.fn(), publish: vi.fn(),
}));
vi.mock("./api", async (original) => ({
  ...await original<typeof import("./api")>(),
  ...api,
  imageMessages: {},
  DRAFT_CHANGED: "draft changed elsewhere",
  ownerUrl: (url: string) => url,
  PAGE_LINKS_PAUSED: "페이지 연결을 확인해 주세요.",
  statusOf: (error: { status?: number }) => error.status,
  detailOf: (error: { detail?: string }) => error.detail ?? "",
}));
vi.mock("@grigo/renderer", () => ({ Landing: () => null, offline: false }));

const draft = { jobId: "draft-1", revision: 7, version: 11 };
const history = [
  { generation: 2, releaseId: "r2", specHash: "hash2", restoredFrom: null },
  { generation: 1, releaseId: "r1", specHash: "hash1", restoredFrom: null },
];
const prepare = vi.fn();
const restored = vi.fn();

function Harness({ initiallyLocked = false }: { initiallyLocked?: boolean }) {
  const [locked, setLocked] = useState(initiallyLocked);
  return <>
    <button disabled={locked}>다른 편집</button>
    <ReleaseHistory site="a" locked={locked} onBusy={setLocked}
      onBack={vi.fn()} onExpired={vi.fn()} prepareDraft={prepare} onRestored={restored} />
  </>;
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal("React", React);
  api.releaseHistory.mockResolvedValue(history);
  api.publication.mockResolvedValue({ status: "live" });
  api.releasePreview.mockResolvedValue({ spec: {}, pages: [] });
  prepare.mockResolvedValue(draft);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function preview() {
  fireEvent.click(await screen.findByRole("button", { name: "1번 버전 미리보기" }));
  return await screen.findByRole("button", { name: "이 버전으로 복원" });
}

it.each(["pending", "lost", "unknown503"] as const)(
  "keeps other edits locked but retries the identical restore after %s",
  async outcome => {
    if (outcome === "pending") api.publish.mockResolvedValueOnce({ status: "pending" });
    else if (outcome === "unknown503") api.publish.mockRejectedValueOnce({ status: 503, detail: "unknown" });
    else api.publish.mockRejectedValueOnce(new TypeError("response lost"));
    let finish!: (result: object) => void;
    api.publish.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    render(<Harness />);
    fireEvent.click(await preview());
    fireEvent.click(screen.getByRole("button", { name: "복원 승인" }));
    const retry = await screen.findByRole("button", { name: "같은 요청 다시 확인" });
    await waitFor(() => expect((retry as HTMLButtonElement).disabled).toBe(false));
    expect((screen.getByRole("button", { name: "다른 편집" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "목록으로" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "취소" }) as HTMLButtonElement).disabled).toBe(true);
    const original = api.publish.mock.calls[0];
    expect(original[1]).toEqual({
      draft, expectedGeneration: 2, targetGeneration: 1, targetHash: "hash1",
    });
    expect(original[2]).toEqual(expect.any(String));
    fireEvent.click(retry);
    await waitFor(() => expect(api.publish).toHaveBeenCalledTimes(2));
    expect(api.publish.mock.calls[1]).toEqual(original);
    expect(prepare).toHaveBeenCalledTimes(1);
    expect((retry as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(retry);
    expect(api.publish).toHaveBeenCalledTimes(2);
    finish({ status: "live", publicUrl: "https://example.test/a", requestId: "restore-1" });
    await waitFor(() => expect(restored).toHaveBeenCalledWith(
      "https://example.test/a", "hash1", "restore-1",
    ));
    await waitFor(() => expect((screen.getByRole("button", { name: "다른 편집" }) as HTMLButtonElement).disabled).toBe(false));
  },
);

it.each([
  ["FEATURE_UNAVAILABLE", /신청 또는 예약 기능이 꺼져/],
  ["ITEM_NOT_FOUND", /판매 상태를 확인/],
  ["LINK_TARGET_CHANGED", /버튼이 연결된 곳을 확인/],
] as const)("explains why the previous version stays live for %s", async (code, message) => {
  if (code === "LINK_TARGET_CHANGED")
    api.publish.mockResolvedValueOnce({ status: "failed", errorCode: code, requestId: "restore-42" });
  else api.publish.mockRejectedValueOnce({ status: 422, detail: code });
  render(<Harness />);
  fireEvent.click(await preview());
  fireEvent.click(screen.getByRole("button", { name: "복원 승인" }));
  expect(await screen.findByText(message)).toBeTruthy();
  expect(restored).not.toHaveBeenCalled();
  expect(api.publish).toHaveBeenCalledTimes(1);
  expect(await screen.findByRole("button", { name: "1번 버전 미리보기" })).toBeTruthy();
});

it.each([
  [409, "STOCK_PHOTO_UNAVAILABLE", /사용할 수 없는 공용 사진.*승인된 사진/],
  [409, "STOCK_PHOTO_UNAVAILABLE:about:1,3", /\/about 페이지 1, 3번째 섹션.*사용할 수 없는 공용 사진/],
  [503, "STOCK_PHOTO_CHECK_FAILED", /공용 사진의 승인 상태.*복원하지 않았어요.*잠시 후/],
] as const)("사진 때문에 복원이 거절되면 %s %s 안내 후 편집 잠금을 푼다", async (status, detail, reason) => {
  api.publish.mockRejectedValueOnce({ status, detail });
  render(<Harness />);
  fireEvent.click(await preview());
  fireEvent.click(screen.getByRole("button", { name: "복원 승인" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(reason);
  expect(screen.queryByRole("button", { name: "같은 요청 다시 확인" })).toBeNull();
  expect((screen.getByRole("button", { name: "다른 편집" }) as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "목록으로" }));
  expect(await screen.findByRole("button", { name: "2번 버전 미리보기" })).toBeTruthy();
  expect(api.publish).toHaveBeenCalledOnce();
  expect(restored).not.toHaveBeenCalled();
});

it("does not start a new restore while another operation holds the lock", async () => {
  render(<Harness initiallyLocked />);
  const approve = await preview();
  expect((approve as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(approve);
  expect(api.publish).not.toHaveBeenCalled();
  expect(prepare).not.toHaveBeenCalled();
});

