// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ExtraPage } from "./api";
import { usePages } from "./workspaces";

vi.mock("./api", async (original) => ({
  ...await original<typeof import("./api")>(),
  domainPublishing: true,
}));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function pages(image: string, title = "안내"): ExtraPage[] {
  return [{
    path: "about", title, spec: {
      schemaVersion: 2,
      blocks: [{ id: "cover", type: "Cards", text: "", props: { image } }],
    },
  }];
}
const prior = pages("asset_stock_old");
const edited = pages("asset_stock_old", "새 제목");
const replaced = pages("asset_stock_approved", "새 제목");
const saved = (version: number, pages: ExtraPage[]) => Response.json({ version, pages, changed: true });
const lost = () => new TypeError("response lost");
const unavailable = () => Response.json({ detail: "STOCK_PHOTO_UNAVAILABLE:about:1" }, { status: 409 });
const checkFailed = () => Response.json({ detail: "STOCK_PHOTO_CHECK_FAILED" }, { status: 503 });
const conflict = () => Response.json({ detail: "PAGES_CHANGED" }, { status: 409 });

async function setup() {
  const requests: unknown[] = [];
  const replies: (Response | Error)[] = [saved(3, [])];
  vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
    requests.push(init.body ? JSON.parse(String(init.body)) : "GET");
    const reply = replies.shift();
    if (reply instanceof Error) throw reply;
    return reply;
  });
  const { result } = renderHook(() => usePages("a", 1, false, vi.fn()));
  await waitFor(() => expect(result.current.ready).toBe(true));
  async function save(batch: ExtraPage[], ...responses: (Response | Error)[]) {
    replies.push(...responses);
    let accepted = false;
    await act(async () => {
      result.current.save(batch);
      accepted = await result.current.saved();
    });
    return accepted;
  }
  return { result, requests, save };
}

it("응답 유실 뒤 사진 확인이 실패하면 저장이 확인될 때까지 같은 묶음과 버전으로 재시도한다", async () => {
  const { result, requests, save } = await setup();
  expect(await save(prior, lost())).toBe(false);
  expect(await save(edited, checkFailed())).toBe(false);
  expect(result.current.error).toContain("공용 사진을 확인하지 못했어요");
  expect(result.current.pages).toEqual(edited);
  expect(result.current.ready).toBe(false);
  expect(await save(replaced, saved(4, prior), saved(5, replaced))).toBe(true);
  const before = { pages: prior, version: 3 };
  expect(requests).toEqual(["GET", before, before, before, { pages: replaced, version: 4 }]);
  expect(result.current.version).toBe(5);
  expect(result.current.ready).toBe(true);
});

it("유실한 저장을 다시 확인할 때 다른 창에서 수정했으면 새 편집을 보내지 않는다", async () => {
  const { result, requests, save } = await setup();
  await save(prior, lost());
  await save(edited, checkFailed());
  expect(await save(replaced, conflict())).toBe(false);
  expect(requests.at(-1)).toEqual({ pages: prior, version: 3 });
  expect(result.current.error).toContain("다른 창");
  expect(result.current.pages).toEqual(replaced);
  expect(result.current.version).toBe(3);
});

it("처음부터 미승인인 사진은 재전송하지 않고 승인 사진으로 바로 교체한다", async () => {
  const { result, requests, save } = await setup();
  expect(await save(prior, unavailable())).toBe(false);
  expect(result.current.error).toContain("/about의 1번째 섹션");
  expect(await save(replaced, saved(4, replaced))).toBe(true);
  expect(requests).toEqual(["GET", { pages: prior, version: 3 }, { pages: replaced, version: 3 }]);
});

it.each([3, 4])("유실 후 승인 해제 시 서버 버전 %s에서 교체 사진으로 저장한다", async (version) => {
  const { result, requests, save } = await setup();
  await save(prior, lost());
  const stored = version === 3 ? [] : [{ spec: prior[0].spec, title: prior[0].title, path: prior[0].path }];
  expect(await save(replaced, unavailable(), saved(version, stored), saved(version + 1, replaced))).toBe(true);
  expect(requests.slice(-2)).toEqual(["GET", { pages: replaced, version }]);
  expect(result.current.error).toBe("");
});

it("같은 내용을 다시 저장하다가 승인이 해제되면 사진 교체에 확인한 버전을 쓴다", async () => {
  const { result, requests, save } = await setup();
  await save(prior, lost());
  expect(await save(result.current.pages, checkFailed())).toBe(false);
  expect(await save(result.current.pages, unavailable(), saved(4, prior))).toBe(false);
  expect(result.current.error).toContain("/about의 1번째 섹션");
  expect(result.current.version).toBe(4);
  expect(await save(replaced, saved(5, replaced))).toBe(true);
  expect(requests.slice(-2)).toEqual(["GET", { pages: replaced, version: 4 }]);
  expect(result.current.ready).toBe(true);
});

it.each([
  [4, pages("asset_stock_old", "다른 창에서 고침")],
  [5, prior],
] as const)("재전송 거절 뒤 다른 탭의 저장이 확인되면 서버 버전 %s을 덮어쓰지 않는다", async (version, other) => {
  const { result, requests, save } = await setup();
  await save(prior, lost());
  expect(await save(replaced, unavailable(), saved(version, other))).toBe(false);
  expect(requests.at(-1)).toBe("GET");
  expect(result.current.pages).toEqual(replaced);
  expect(result.current.error).toContain("다른 창");
  expect(result.current.version).toBe(3);
});
