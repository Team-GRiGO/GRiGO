import { afterEach, expect, it, vi } from "vitest";
import { setOpen, setTakesForms, siteModules } from "./api";

afterEach(() => vi.unstubAllGlobals());

it.each([
  ["신청", () => setTakesForms("a", true), 200],
  ["예약", () => setOpen("a", "booking", true), 200],
  ["실패한 예약", () => setOpen("a", "booking", true), 503],
])("%s 전환이 끝난 뒤에 필요한 기능을 조회한다", async (_, toggle, status) => {
  let finish!: (response: Response) => void;
  const fetch = vi.fn((url: string, _init?: RequestInit) =>
    String(url).endsWith("/modules")
      ? Promise.resolve(Response.json([]))
      : new Promise<Response>((resolve) => { finish = resolve; }));
  vi.stubGlobal("fetch", fetch);
  const toggled = toggle().catch(() => {});
  const modules = siteModules("a");
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(fetch).toHaveBeenCalledOnce();
  finish(Response.json({ open: true }, { status }));
  await toggled;
  expect(await modules).toEqual([]);
  expect(fetch).toHaveBeenCalledTimes(2);
});
