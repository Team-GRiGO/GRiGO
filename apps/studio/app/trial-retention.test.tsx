// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TrialRetention } from "./trial-retention";

vi.mock("@grigo/renderer", () => ({ offline: false }));
vi.mock("./api", () => ({ control: () => process.env.NEXT_PUBLIC_CONTROL_API }));

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_TRIAL_RETENTION", "1");
  vi.stubEnv("NEXT_PUBLIC_AUTH_MODE", "mock");
  vi.stubEnv("NEXT_PUBLIC_FOUNDER_AUTH_MODE", "mock");
  vi.stubEnv("NEXT_PUBLIC_CONTROL_API", "http://127.0.0.1:8100");
  vi.stubGlobal("fetch", vi.fn());
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

const select = (name: string, value: string) =>
  fireEvent.change(screen.getByRole("combobox", { name }), { target: { value } });
const result = () => screen.getByRole("status").textContent!;
const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

it.each([
  ["NEXT_PUBLIC_TRIAL_RETENTION", ""], ["NEXT_PUBLIC_AUTH_MODE", ""],
  ["NEXT_PUBLIC_FOUNDER_AUTH_MODE", "oauth"], ["NEXT_PUBLIC_CONTROL_API", "https://public.invalid"],
])("%s 조건을 벗어나면 시안을 노출하지 않는다", (name, value) => {
  vi.stubEnv(name, value);
  expect(render(<TrialRetention />).container.childElementCount).toBe(0);
  expect(fetch).not.toHaveBeenCalled();
});

it("미정·기준 불일치는 보류하고 빈 상태에서 원문이나 저장소 없이 다시 연습한다", () => {
  const storage = (["getItem", "setItem", "removeItem", "clear"] as const).map((op) => vi.spyOn(Storage.prototype, op));
  render(<TrialRetention />);
  expect(screen.getByText(/정책 책임자와 보관 기간은 아직 미정/)).toBeTruthy();
  expect(result()).toContain("조회 보류 · 0건");
  select("시험 상황", "stale");
  expect(result()).toContain("조회 보류 · 0건");
  expect(screen.getByRole("alert").textContent).toContain("최신 시험 기준");
  click("최신 기준으로 다시 확인");
  expect(screen.queryByRole("alert")).toBeNull();
  const restored = result();
  for (const text of ["1건", "예약", "46개", "동의 철회 3개", "첨부 삭제 3개", "생성본 4개", "방문 만료 3개", "세션 4개"])
    expect(restored).toContain(text);
  select("시험 상황", "empty");
  expect(result()).toContain("비교할 자료가 없어요");
  click("복원 전 보기");
  expect(result()).toContain("신청 · 예약");
  click("가상 복원하기");
  expect(result()).toBe(restored);
  for (const spy of storage) expect(spy).not.toHaveBeenCalled();
  expect(fetch).not.toHaveBeenCalled();
});

// Reference counts from the two-site sample in infra/smoke/trial_privacy.py (#287).
it.each([
  ["owner", 2, 1, 0], ["second", 2, 2, 2], ["self", 7, 4, 0],
  ["operator", 1, 1, 0], ["viewer", 0, 0, 0], ["other", 0, 0, 0],
] as const)("%s의 가상 조회 범위가 복원 전후와 탈퇴 후에도 구분된다", (role, before, restored, closed) => {
  render(<TrialRetention />);
  select("시험 역할", role);
  click("복원 전 보기");
  expect(result()).toContain(before + "건");
  click("가상 복원하기");
  expect(result()).toContain(restored + "건");
  if (role === "operator") expect(result()).toBe("볼 수 있는 항목 · 1건상담");
  if (!restored) expect(result()).not.toMatch(/신청|예약|상담|회원|첨부/);
  select("시험 상황", "closed");
  expect(result()).toContain(closed + "건");
});

it("본인에게 만료 정각부터 방문 기록이 보이지 않고 다른 계정은 그 전에도 볼 수 없다", () => {
  render(<TrialRetention />);
  select("시험 역할", "self");
  select("시험 상황", "until");
  expect(result()).toContain("1건");
  click("방문 기록 만료 정각 보기");
  expect(result()).toContain("0건");
  click("방문 기록 만료 직전 보기");
  select("시험 역할", "other");
  expect(result()).toContain("0건");
});
