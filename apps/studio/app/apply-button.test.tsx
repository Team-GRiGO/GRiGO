// @vitest-environment jsdom
import React from "react";
import type { Block, FormConfig, Spec } from "@grigo/renderer";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import shared from "../../../fixtures/apply-buttons.json";
import { hasApply, WORDS } from "./apply-button";
import { FormSetup } from "./forms";
import { PublishCheck } from "./publish";

const api = vi.hoisted(() => ({ isOpen: vi.fn(), takesForms: vi.fn() }));
vi.mock("./api", async (original) => ({ ...(await original<typeof import("./api")>()), ...api }));

beforeEach(() => {
  vi.stubGlobal("React", React);
  HTMLElement.prototype.scrollIntoView = vi.fn();
  api.isOpen.mockResolvedValue(false);
  api.takesForms.mockResolvedValue(true);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// 서버의 packages/visits.py도 tests/test_visits.py에서 같은 예시로 시험한다.
it.each(shared.cases)("서버와 같게 신청 버튼을 찾는다: $name", ({ props, hidden, button }) => {
  expect(hasApply({ id: "a", type: "Cards", props, hidden } as unknown as Block)).toBe(button);
});
it("서버와 같은 칸을 글로 본다", () => expect([...WORDS].sort()).toEqual(shared.words));

const button = { label: "신청", action: "open-apply" };
const form: FormConfig = {
  title: "문의하기", purpose: "문의 확인", submitLabel: "보내기", doneMessage: "받았어요.",
  fields: [{ id: "phone", type: "phone", label: "연락처", required: true }],
};
const page = (first: string[], last: string[], withForm = false) =>
  ({
    schemaVersion: 2, title: "안내",
    blocks: [
      { id: "hero", type: "Hero", variant: "basic", props: { title: "처음", button }, hidden: first },
      { id: "cta", type: "Cta", variant: "basic", props: { title: "마지막", button }, hidden: last },
    ],
    ...(withForm ? { form } : {}),
  }) as unknown as Spec;
const GONE = ["button.label"];
const noop = () => {};

it.each([
  ["마지막 신청 버튼까지 빼면 알린다", GONE, true],
  ["신청 버튼이 하나라도 남으면 알리지 않는다", [], false],
])("신청 폼 화면 · %s", async (_, last, told) => {
  render(
    <FormSetup site="s" spec={page(GONE, last, true)} onForm={noop} request="" onAsked={noop}
      locked={false} onSave={noop} onBack={noop} onExpired={noop} />,
  );
  await waitFor(() => expect(api.takesForms).toHaveBeenCalled());
  expect(!!screen.queryByText(/페이지에 신청 버튼이 없어요/)).toBe(told);
});

it.each([
  ["신청 버튼을 모두 빼면 폼이 없다고 알리지 않는다", GONE, false],
  ["신청 버튼이 하나라도 남으면 폼이 없다고 알린다", [], true],
])("공개 확인 화면 · %s", async (_, last, told) => {
  render(
    <PublishCheck site="s" pages={[]} spec={page(GONE, last)} address="" release="edited" busy={false}
      notice="" collect={false} onCollect={noop} saving={false} onPublish={noop} onForm={noop} onBooking={noop}
      onBack={noop} onTakeDown={noop} />,
  );
  await waitFor(() => expect(api.isOpen).toHaveBeenCalled());
  expect(!!screen.queryByText(/신청 폼이 없어요/)).toBe(told);
});
