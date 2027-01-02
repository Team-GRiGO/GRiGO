// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { detailOf, type ExtraPage, PAGE_LINKS_PAUSED, publish, reopen, sitePages } from "./api";
import { publishFailure } from "./release";
import { useDraftSave } from "./save";
import { PUBLISH_BLOCKS } from "./talk";
import { usePages } from "./workspaces";

vi.mock("./api", async (original) => ({
  ...await original<typeof import("./api")>(),
  domainPublishing: false,
  localPageLinks: true,
  sitePages: vi.fn(),
}));
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

const old: ExtraPage = {
  path: "old", title: "기록",
  spec: { schemaVersion: 2, theme: "light", blocks: [
    { id: "header", type: "SiteHeader", text: "이전 메뉴" },
    { id: "body", type: "Cards", text: "수업 안내" },
  ] },
};
const moved: ExtraPage = { ...old, path: "schedule", title: "신청 일정", pageId: "p_stable", kind: "list" };
const identified = { ...old, pageId: moved.pageId, kind: moved.kind };
const batch = (version: number, pages: ExtraPage[], changed = false) =>
  ({ version, pages, changed, linksEnabled: true as const });
const api = vi.mocked(sitePages);
const view = (site = "a") => renderHook(() => usePages(site, 1, false, vi.fn()));

it("쓰기가 중단되면 다른 탭의 변경으로 오인하지 않고 홈과 추가 페이지에 함께 알린다", async () => {
  const fetcher = vi.fn(async () =>
    Response.json({ detail: "PAGE_LINKS_NOT_ENABLED" }, { status: 409 }));
  vi.stubGlobal("fetch", fetcher);
  const canChoose = vi.fn();
  const draft = renderHook(() => useDraftSave({
    site: "a", checking: false, paused: false, onExpired: vi.fn(), canChoose,
    draft: { jobId: "job", revision: 1, spec: old.spec },
  }));
  await act(async () => { await draft.result.current.flush(); await draft.result.current.flush(); });
  expect(draft.result.current.trouble).toBe(PAGE_LINKS_PAUSED);
  expect(canChoose).not.toHaveBeenCalled();
  expect(fetcher).toHaveBeenCalledOnce();
  const real = await vi.importActual<typeof import("./api")>("./api");
  api.mockResolvedValueOnce(batch(1, [identified])).mockImplementationOnce(real.sitePages);
  const { result } = view();
  await waitFor(() => expect(result.current.ready).toBe(true));
  await act(async () => { result.current.save([moved]); await result.current.saved(); });
  expect(result.current.error).toBe(PAGE_LINKS_PAUSED);
  expect(result.current.readOnly).toBe(true);
});

it("페이지 연결 중단 응답이 늦어도 다른 초안에 안내를 남기지 않는다", async () => {
  let reply!: (response: Response) => void;
  const fetcher = vi.fn(() => new Promise<Response>((resolve) => { reply = resolve; }));
  vi.stubGlobal("fetch", fetcher);
  const d = { jobId: "earlier", revision: 1, spec: old.spec };
  const editor = renderHook((open: boolean) => useDraftSave({
    site: "a", checking: false, paused: false, onExpired: vi.fn(), canChoose: vi.fn(),
    draft: open ? d : undefined,
  }), { initialProps: true });
  let sent!: Promise<boolean>;
  await act(async () => { sent = editor.result.current.flush(); });
  await waitFor(() => expect(fetcher).toHaveBeenCalledOnce());
  editor.rerender(false);
  await act(async () => {
    reply(Response.json({ detail: "PAGE_LINKS_NOT_ENABLED" }, { status: 409 }));
    await sent;
  });
  expect(editor.result.current.trouble).toBe("");
  editor.rerender(true);
  expect(editor.result.current.trouble).toBe(PAGE_LINKS_PAUSED);
  expect(fetcher).toHaveBeenCalledOnce();
});

it("공개 접수 후 연결 대상이 달라지면 확인할 곳과 이전 화면 유지 여부, 접수 번호를 알린다", async () => {
  const requestId = "trial-request";
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ requestId, status: "pending" }))
    .mockResolvedValueOnce(Response.json({ requestId, status: "failed", errorCode: "LINK_TARGET_CHANGED" }));
  vi.stubGlobal("fetch", fetcher);
  const result = await publish("a", { jobId: "job" }, "trial");
  expect(fetcher).toHaveBeenCalledTimes(2);
  for (const own of [true, false]) {
    const message = publishFailure(result, own);
    expect(message).toContain("버튼이 연결된 곳을 확인");
    expect(message).toContain("다시 공개해 주세요");
    expect(message).toContain("방문자에게 보이는 화면은 바뀌지 않았어요");
    expect(message).toContain("접수 번호 " + requestId);
    expect(message).not.toContain("LINK_TARGET_CHANGED");
  }
  const unknown = { ...result, errorCode: "UNKNOWN" };
  expect(publishFailure(unknown, true)).toMatch(/^공개하지 못했어요\./);
  expect(publishFailure(unknown, false)).toBe("공개 실패 · 기존 공개본 유지 · " + requestId);
});

it.each(["PAGE_LINKS_NOT_ENABLED", "FEATURE_UNAVAILABLE", "ITEM_NOT_FOUND"])(
  "다시 열기가 %s로 거절되면 게시 진행 중과 구분해 안내한다", async (detail) => {
    const fetcher = vi.fn(async () =>
      Response.json({ detail }, { status: detail === "PAGE_LINKS_NOT_ENABLED" ? 409 : 422 }));
    vi.stubGlobal("fetch", fetcher);
    const reason = await reopen("a").catch(detailOf);
    expect(reason).toBe(detail);
    expect(PUBLISH_BLOCKS[reason]).toBeTruthy();
    expect(fetcher).toHaveBeenCalledOnce();
  },
);

it("구형 페이지는 기존 경로에서 ID 저장 성공을 확인한 뒤 새 경로와 버전을 보낸다", async () => {
  let accept!: () => void, move!: () => void;
  api.mockResolvedValueOnce(batch(4, [old]))
    .mockImplementationOnce(() => new Promise((resolve) => { accept = () => resolve(batch(5, [identified], true)); }))
    .mockImplementationOnce(() => new Promise((resolve) => { move = () => resolve(batch(6, [moved], true)); }));
  const { result } = view();
  await waitFor(() => expect(result.current.ready).toBe(true));
  act(() => {
    result.current.save([moved]);
    result.current.save([moved]);
  });
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  expect(api).toHaveBeenNthCalledWith(2, "a", [identified], 4);
  expect(result.current.ready).toBe(false);
  expect(result.current.readOnly).toBe(true);
  expect(result.current.hasUnsavedPages()).toBe(true);
  await act(async () => { accept(); });
  // ID만 저장된 동안 닫으면 새 주소를 잃으므로 계속 경고한다.
  await waitFor(() => expect(api).toHaveBeenCalledTimes(3));
  expect(result.current.hasUnsavedPages()).toBe(true);
  await act(async () => { move(); expect(await result.current.saved()).toBe(true); });
  expect(result.current.hasUnsavedPages()).toBe(false);
  expect(api).toHaveBeenNthCalledWith(3, "a", [moved], 5);
  expect(result.current.fieldsForPublish()).toEqual({ pages: [moved], pagesVersion: 6 });
});

it("ID 저장 실패 시 새 경로를 보내지 않고 명시적인 재시도에서만 동일 요청을 복구한다", async () => {
  api.mockResolvedValueOnce(batch(4, [old])).mockRejectedValueOnce(Error("response lost"))
    .mockResolvedValueOnce(batch(5, [identified], true))
    .mockResolvedValueOnce(batch(6, [moved], true));
  const { result } = view();
  await waitFor(() => expect(result.current.ready).toBe(true));
  await act(async () => { result.current.save([moved]); expect(await result.current.saved()).toBe(false); });
  expect(result.current.ready).toBe(false);
  expect(result.current.readOnly).toBe(true);
  act(() => { result.current.save([{ ...moved, title: "다른 편집" }]); });
  expect(api).toHaveBeenCalledTimes(2);
  await act(async () => { result.current.save(result.current.pages); await result.current.saved(); });
  expect(api).toHaveBeenNthCalledWith(3, "a", [identified], 4);
  expect(api).toHaveBeenNthCalledWith(4, "a", [moved], 5);
  expect(result.current.ready).toBe(true);
});

it("연결 기능이 꺼져 마지막 페이지 삭제를 저장하지 못하면 닫기 전에 경고한다", async () => {
  const real = await vi.importActual<typeof import("./api")>("./api");
  vi.stubGlobal("fetch", vi.fn(async () =>
    Response.json({ detail: "PAGE_LINKS_NOT_ENABLED" }, { status: 409 })));
  api.mockResolvedValueOnce(batch(1, [identified])).mockImplementationOnce(real.sitePages);
  const { result } = view();
  await waitFor(() => expect(result.current.ready).toBe(true));
  await act(async () => { result.current.save([]); await result.current.saved(); });
  expect(result.current.enabled).toBe(false);
  expect(result.current.hasUnsavedPages()).toBe(true);
});

it("게시 후 홈의 최신 공통 설정과 머리말을 다시 읽고 이전 테마의 기록을 비운다", async () => {
  const adjusted = { ...moved, spec: { ...moved.spec, siteName: "도서관" } };
  const merged = { ...adjusted, spec: { ...adjusted.spec, theme: "dark", blocks: [
    { ...old.spec.blocks[0], id: "new_header", text: "새 메뉴" }, old.spec.blocks[1],
  ] } };
  api.mockResolvedValueOnce(batch(6, [moved]))
    .mockResolvedValueOnce(batch(7, [adjusted], true))
    .mockResolvedValueOnce(batch(8, [merged]))
    .mockResolvedValueOnce(batch(9, [], true));
  const { result } = view();
  await waitFor(() => expect(result.current.ready).toBe(true));
  await act(async () => { result.current.editor.editor.change(adjusted.spec); await result.current.saved(); });
  expect(result.current.editor.canUndo).toBe(true);
  await act(async () => { await result.current.published(); });
  expect(result.current.editor.canUndo).toBe(false);
  expect(result.current.fieldsForPublish()).toEqual({ pages: [merged], pagesVersion: 8 });
  await act(async () => { result.current.save([]); await result.current.saved(); });
  expect(result.current.fieldsForPublish()).toEqual({ pages: [], pagesVersion: 9 });
});

it("B는 요청하지 않고 구버전 서버나 링크 없는 단일 홈에는 로컬 추가 필드를 쓰지 않는다", async () => {
  const basic = view("b");
  expect(basic.result.current.enabled).toBe(false);
  expect(api).not.toHaveBeenCalled();
  basic.unmount();
  api.mockResolvedValueOnce({ pages: [], changed: false, version: 0 });
  const older = view();
  await waitFor(() => expect(older.result.current.ready).toBe(true));
  act(() => older.result.current.save([moved]));
  expect(older.result.current.fieldsForPublish(undefined, true)).toEqual({});
  expect(api).toHaveBeenCalledOnce();
  older.unmount();
  api.mockResolvedValueOnce(batch(0, []));
  const local = view();
  await waitFor(() => expect(local.result.current.ready).toBe(true));
  expect(local.result.current.fieldsForPublish()).toEqual({});
  expect(local.result.current.fieldsForPublish(undefined, true)).toEqual({ pages: [], pagesVersion: 0 });
  expect(local.result.current.fieldsForPublish("mine")).toEqual({ slug: "mine", pages: [], pagesVersion: 0 });
});
