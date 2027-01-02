// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Spec } from "@grigo/renderer";
import type { ModuleState } from "./api";
import { PublishCheck } from "./publish";

const api = vi.hoisted(() => ({ siteModules: vi.fn(), isOpen: vi.fn(), me: vi.fn() }));
vi.mock("./api", async (original) => ({ ...await original<typeof import("./api")>(), ...api }));
vi.mock("@grigo/renderer", async (original) => ({
  ...await original<typeof import("@grigo/renderer")>(), Landing: () => null,
}));

const spec = {
  schemaVersion: 1, pageType: "landing", siteName: "사이트",
  blocks: [{ id: "go", type: "button", text: "신청", targetId: "open-apply" }],
} as unknown as Spec;
const onForm = vi.fn(), onBooking = vi.fn();
const check = (release: "edited" | "closed" = "edited", page = spec) => render(
  <PublishCheck site="a" pages={[]} spec={page} address="" release={release} busy={false} notice=""
    collect={false} onCollect={vi.fn()} saving={false} onPublish={vi.fn()} onForm={onForm}
    onBooking={onBooking} onBack={vi.fn()} onTakeDown={vi.fn()} />,
);
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal("React", React);
  api.isOpen.mockResolvedValue(false);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("필요한 기능이 꺼져 있으면 공개를 막고 설정 화면으로 보낸다", async () => {
  api.siteModules.mockResolvedValue([
    { id: "customers", state: "ready", missing: [] },
    { id: "booking", state: "setup", missing: ["open"] },
    { id: "forms", state: "setup", missing: ["form", "open"] },
  ] satisfies ModuleState[]);
  check();
  fireEvent.click(await screen.findByRole("button", { name: "예약 받기 설정하기" }));
  expect(onBooking).toHaveBeenCalledOnce();
  fireEvent.click(button("신청 받기 설정하기"));
  expect(onForm).toHaveBeenCalledOnce();
  expect(screen.getByText("신청 폼을 만들어 주세요")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "신청 폼 만들기" })).toBeNull();
  expect(button("다시 공개하기").disabled).toBe(true);
});

it("방금 넣은 신청 폼이 서버에 저장되기 전이어도 막지 않는다", async () => {
  api.siteModules.mockResolvedValue([
    { id: "forms", state: "setup", missing: ["form"] }, { id: "booking", state: "setup", missing: ["open"] },
  ] satisfies ModuleState[]);
  const withForm = { ...spec, form: { title: "신청", fields: [] } } as unknown as Spec;
  check("edited", withForm);
  await screen.findByRole("button", { name: "예약 받기 설정하기" });
  expect(screen.queryByRole("button", { name: "신청 받기 설정하기" })).toBeNull();
  cleanup();
  api.siteModules.mockResolvedValue([{ id: "forms", state: "setup", missing: ["form"] }]);
  check("edited", withForm);
  await waitFor(() => expect(api.siteModules).toHaveBeenCalledTimes(2));
  expect(button("다시 공개하기").disabled).toBe(false);
});

it("쓸 수 없는 기능은 설정 버튼 대신 다른 방법을 알려준다", async () => {
  api.siteModules.mockResolvedValue([{ id: "payments", state: "unsupported", missing: [] }]);
  check();
  expect(await screen.findByText(/다른 템플릿을 고르거나/)).toBeTruthy();
  expect(screen.getByText("아직 지원하지 않는 기능")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /설정하기/ })).toBeNull();
  expect(button("다시 공개하기").disabled).toBe(true);
});

it("준비됐거나 확인하지 못했거나 다시 여는 때에는 막지 않는다", async () => {
  api.siteModules.mockResolvedValueOnce([{ id: "booking", state: "ready", missing: [] }]);
  const first = check();
  await waitFor(() => expect(api.siteModules).toHaveBeenCalledOnce());
  expect(button("다시 공개하기").disabled).toBe(false);
  first.unmount();
  api.siteModules.mockRejectedValueOnce(new Error("offline"));
  const second = check();
  await waitFor(() => expect(api.siteModules).toHaveBeenCalledTimes(2));
  expect(button("다시 공개하기").disabled).toBe(false);
  second.unmount();
  api.siteModules.mockResolvedValueOnce([{ id: "booking", state: "setup", missing: ["open"] }]);
  check("closed");
  await waitFor(() => expect(api.siteModules).toHaveBeenCalledTimes(3));
  expect(button("다시 열기").disabled).toBe(false);
  expect(screen.queryByText("예약 받기")).toBeNull();
});
