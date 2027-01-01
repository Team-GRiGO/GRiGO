// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { type ExtraPage, saveDraft, sitePages } from "./api";
import { useDraftSave } from "./save";
import { TAB } from "./tab";
import { usePages } from "./workspaces";

vi.mock("./api", async (original) => ({
  ...await original<typeof import("./api")>(), domainPublishing: true,
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStorage.removeItem(TAB.unsaved);
});

const page: ExtraPage = {
  title: "안내", path: "info",
  spec: { schemaVersion: 1, pageType: "landing", blocks: [{ id: "title", type: "heading", text: "첫 문구" }] },
};
const home = { jobId: "home", revision: 1, spec: page.spec };
const ok = (version: number) => Response.json({ pages: [page], version, changed: true });
function closeTab() {
  const event = new Event("beforeunload", { cancelable: true });
  act(() => { window.dispatchEvent(event); });
  return event.defaultPrevented;
}
async function open(post: () => Promise<Response>) {
  const fetcher = vi.fn(async (_url: string, init: RequestInit) =>
    init.method === "POST" ? post() : ok(1));
  vi.stubGlobal("fetch", fetcher);
  const { result } = renderHook(() => {
    const pages = usePages("a", 1, false, vi.fn());
    useDraftSave({
      site: "a", checking: false, draft: home, paused: false,
      onExpired: vi.fn(), canChoose: vi.fn(), hasUnsavedPages: pages.hasUnsavedPages,
    });
    return pages;
  });
  await waitFor(() => expect(result.current.ready).toBe(true));
  return { result, fetcher };
}

it("닫기 직전에 쓰던 추가 페이지 글을 마치고 저장한 뒤에만 닫기 경고를 푼다", async () => {
  let finish!: (response: Response) => void;
  const { result, fetcher } = await open(() => new Promise((resolve) => { finish = resolve; }));
  expect(result.current.changed).toBe(true);
  expect(closeTab()).toBe(false);
  const box = document.createElement("div");
  box.className = "edit-text";
  const input = document.createElement("textarea");
  box.append(input);
  document.body.append(box);
  try {
    input.addEventListener("blur", () => result.current.editor.editor.onText("title", input.value));
    input.focus();
    input.value = "마지막 편집";
    expect(closeTab()).toBe(true);
    await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
    const [url, request] = fetcher.mock.calls[1];
    expect(url).toMatch(/\/founder-a\/pages$/);
    expect(request.keepalive).toBe(true);
    expect(JSON.parse(String(request.body)).pages[0].spec.blocks[0].text).toBe("마지막 편집");
    expect(sessionStorage.getItem(TAB.unsaved)).toBeNull();
    await act(async () => { finish(ok(2)); await result.current.saved(); });
    expect(closeTab()).toBe(false);
  } finally {
    box.remove();
  }
});

it("이전 저장이 성공해도 최신 저장이 실패한 동안은 경고하고 다시 저장하면 묻지 않는다", async () => {
  const pending: ((response: Response) => void)[] = [];
  const { result } = await open(() => new Promise((resolve) => pending.push(resolve)));
  act(() => {
    result.current.save([{ ...page, title: "첫 변경" }]);
    result.current.save([{ ...page, title: "두 번째 변경" }]);
  });
  await waitFor(() => expect(pending).toHaveLength(1));
  await act(async () => { pending[0](ok(2)); });
  await waitFor(() => expect(pending).toHaveLength(2));
  expect(closeTab()).toBe(true);
  await act(async () => { pending[1](new Response("", { status: 503 })); await result.current.saved(); });
  expect(result.current.error).toContain("저장하지 못했어요");
  expect(closeTab()).toBe(true);
  act(() => result.current.save(result.current.pages));
  await waitFor(() => expect(pending).toHaveLength(3));
  await act(async () => { pending[2](ok(3)); await result.current.saved(); });
  expect(closeTab()).toBe(false);
});

it("조회와 큰 페이지는 일반 요청으로 보내고 작은 삭제 저장은 탭을 닫아도 이어 보낸다", async () => {
  const fetcher = vi.fn(async (_url: string, _init: RequestInit) => ok(1));
  vi.stubGlobal("fetch", fetcher);
  await sitePages("a");
  await sitePages("a", [{ ...page, title: "글".repeat(21000) }], 1);
  await sitePages("a", [], 2);
  expect(fetcher.mock.calls.map(([, init]) => init.keepalive)).toEqual([false, false, true]);
});

const fullPage: ExtraPage = {
  ...page,
  spec: { ...page.spec, blocks: Array.from({ length: 20 }, (_, i) =>
    ({ id: "copy" + i, type: "text", text: "이용안내".repeat(100) })) },
};
const twoPages = [fullPage, { ...fullPage, path: "map", title: "오시는 길" }];

it.each([true, false])("메인과 추가 페이지의 동시 저장은 전송 중인 본문만 합산한다 (메인 먼저 %s)", async (mainFirst) => {
  const main = () => saveDraft("a", { ...home, version: 1, spec: fullPage.spec });
  const extra = () => sitePages("a", twoPages, 1);
  const [first, second] = mainFirst ? [main, extra] : [extra, main];
  let finish!: () => void;
  // 응답 헤더를 받아도 본문을 다 읽기 전까지는 진행 중인 요청이다.
  const pending = new Response(new ReadableStream({
    start(controller) {
      finish = () => {
        controller.enqueue(new TextEncoder().encode('{"version":2}'));
        controller.close();
      };
    },
  }));
  const fetcher = vi.fn(async (_url: string, _init: RequestInit) => ok(2))
    .mockResolvedValueOnce(pending);
  vi.stubGlobal("fetch", fetcher);
  const saving = first();
  await second();
  // 한도를 넘긴 요청이 끝나도 먼저 보낸 요청의 몫은 남아 있다.
  await second();
  await sitePages("a", [], 1);
  finish();
  await saving;
  await second();
  const sizes = fetcher.mock.calls.slice(0, 2).map(([, init]) => new Blob([String(init.body)]).size);
  expect(sizes[0] + sizes[1]).toBeGreaterThan(65536);
  expect(fetcher.mock.calls.map(([, init]) => init.keepalive)).toEqual([true, false, false, true, true]);
});

it("저장 중 연결이 끊기면 다음 저장에 용량을 돌려준다", async () => {
  const fetcher = vi.fn(async (_url: string, _init: RequestInit) => ok(2))
    .mockRejectedValueOnce(new TypeError("network"));
  vi.stubGlobal("fetch", fetcher);
  const send = () => sitePages("a", twoPages, 1);
  await expect(send()).rejects.toThrow("network");
  await send();
  expect(fetcher.mock.calls.map(([, init]) => init.keepalive)).toEqual([true, true]);
});
