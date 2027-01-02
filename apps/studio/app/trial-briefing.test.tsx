// @vitest-environment jsdom
import React from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TrialBriefing } from "./trial-briefing";

vi.mock("./api", () => ({ control: () => "http://127.0.0.1:8000" }));

const options = {
  industry: ["교육"],
  region: ["가온시"],
  topic: ["예약 안내"],
};
const profile = {
  industry: "교육",
  region: "가온시",
  staff: null,
  interests: ["예약 안내"],
  exclusions: [],
  frequency: "manual",
};
const source = {
  id: "class",
  title: "가상 공고",
  status: "active",
  history: [],
  summary: "가상 공고의 조건",
  deadline: "2030-01-01",
  url: "https://notices.example.invalid/class",
};
const card = {
  id: source.id,
  choice: "show",
  topic: "예약 안내",
  next: "다음 단계",
};
const saved = {
  version: 1,
  profile,
  options,
  cards: [card],
  sources: [source],
};
const reply = (data: unknown) => ({ ok: true, json: async () => data });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("사업 조건을 보완한 뒤에만 시안을 만들 수 있고 공개 기능은 제공하지 않는다", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(
      reply({ version: 0, options, profile: null, cards: [], sources: [] }),
    )
    .mockResolvedValueOnce(
      reply({
        ...saved,
        cards: [{ ...card, question: "직원 수를 알려주세요." }],
      }),
    )
    .mockResolvedValueOnce(
      reply({ ...saved, version: 2, profile: { ...profile, staff: 3 } }),
    )
    .mockResolvedValueOnce(
      reply({
        ...saved,
        version: 3,
        cards: [{ ...card, preview: "검토할 안내 문구" }],
      }),
    );
  vi.stubGlobal("fetch", fetchMock);
  render(<TrialBriefing site="founder-a" />);
  fireEvent.change(await screen.findByLabelText("예약 안내"), {
    target: { value: "include" },
  });
  fireEvent.click(screen.getByRole("button", { name: "사업 조건 저장" }));
  await screen.findByText(/자격 확인 보류/);
  expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({
    version: 0,
    profile,
  });
  expect(screen.queryByRole("button", { name: "시안 만들기" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "조건 보완" }));
  fireEvent.change(screen.getByLabelText("직원 수"), {
    target: { value: "3" },
  });
  fireEvent.click(screen.getByRole("button", { name: "사업 조건 저장" }));
  const article = within(
    await screen.findByRole("article", { name: source.title }),
  );
  fireEvent.click(article.getByText("자세히 보기"));
  expect(article.getByText(/notices.example.invalid/)).toBeDefined();
  fireEvent.click(article.getByRole("button", { name: "시안 만들기" }));
  await screen.findByText("검토할 안내 문구");
  expect(JSON.parse(fetchMock.mock.calls[3][1].body)).toEqual({
    version: 2,
    action: "preview",
    noticeId: "class",
  });
  expect(screen.queryByRole("button", { name: /공개|적용/ })).toBeNull();
  expect(
    fetchMock.mock.calls.every(([url]) =>
      url.startsWith("http://127.0.0.1:8000/v1/sites/founder-a/trial/briefing"),
    ),
  ).toBe(true);
});

it("이전 공고에서 누른 동작이 거절되면 저장본을 다시 읽고 종료된 추천을 숨긴다", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(reply(saved))
    .mockResolvedValueOnce({ ok: false, status: 409 })
    .mockResolvedValueOnce(
      reply({
        ...saved,
        version: 2,
        cards: [],
        sources: [{ ...source, status: "withdrawn" }],
      }),
    );
  vi.stubGlobal("fetch", fetchMock);
  render(<TrialBriefing site="founder-a" />);
  fireEvent.click(await screen.findByRole("button", { name: "나중에 보기" }));
  await screen.findByRole("alert");
  expect(screen.queryByRole("button", { name: "시안 만들기" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "다시 불러오기" }));
  await screen.findByText(/새 공고가 없어요/);
  expect(screen.queryByRole("button", { name: "관심 없음" })).toBeNull();
});

const review = {
  price: { before: "기존 가격", after: "새 가격" },
  refund: { before: "기존 환불", after: "새 환불" },
  terms: { before: "기존 약관", after: "새 약관" },
};
const originalCopy = {
  price: review.price.before,
  refund: review.refund.before,
  terms: review.terms.before,
};
function withCopy(version: number, trialCopy = originalCopy) {
  return reply({
    ...saved,
    version,
    cards: [{ ...card, preview: "가상 시안", trialCopy, review }],
  });
}

it.each([
  ["price", "가격"],
  ["refund", "환불"],
  ["terms", "약관"],
] as const)("%s 문구를 따로 승인하고 시험 사본에서 되돌린다", async (field, title) => {
  const pair = review[field];
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(withCopy(3))
    .mockResolvedValueOnce(withCopy(4, { ...originalCopy, [field]: pair.after }))
    .mockResolvedValueOnce(withCopy(5));
  vi.stubGlobal("fetch", fetchMock);
  render(<TrialBriefing site="founder-a" />);
  const open = title + " 문구 · 검토하기";
  fireEvent.click(await screen.findByText(open));
  expect(screen.getByText(pair.before)).toBeDefined();
  expect(screen.getByText(pair.after)).toBeDefined();
  const approve = screen.getByRole("button", { name: "시험 사본의 " + title + " 변경 승인" });
  fireEvent.click(approve);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByLabelText(title + " 문구의 변경 전후를 확인했어요"));
  fireEvent.click(approve);
  fireEvent.click(await screen.findByText(title + " 문구 · 사본에 반영됨"));
  expect(screen.getByText("현재 시험 사본 · " + pair.after)).toBeDefined();
  const payload = { noticeId: card.id, field, ...pair, confirmed: true };
  expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({
    ...payload, version: 3, action: "approve",
  });
  fireEvent.click(screen.getByRole("button", { name: title + " 문구 되돌리기" }));
  fireEvent.click(await screen.findByText(open));
  expect(screen.getByText("현재 시험 사본 · " + pair.before)).toBeDefined();
  expect(JSON.parse(fetchMock.mock.calls[2][1].body)).toEqual({
    ...payload, version: 4, action: "undo",
  });
  expect(fetchMock.mock.calls.slice(1).every(([url]) =>
    url.endsWith("/v1/sites/founder-a/trial/briefing/copy"),
  )).toBe(true);
});

it("확인 중 근거가 바뀌면 승인 버튼을 숨기고 저장본을 다시 불러온다", async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(withCopy(3))
    .mockResolvedValueOnce({ ok: false, status: 409 })
    .mockResolvedValueOnce(reply({ ...saved, version: 4, cards: [] }));
  vi.stubGlobal("fetch", fetchMock);
  render(<TrialBriefing site="founder-a" />);
  fireEvent.click(await screen.findByText("가격 문구 · 검토하기"));
  fireEvent.click(screen.getByLabelText("가격 문구의 변경 전후를 확인했어요"));
  fireEvent.click(screen.getByRole("button", { name: "시험 사본의 가격 변경 승인" }));
  await screen.findByRole("alert");
  expect(screen.queryByText("새 가격")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "다시 불러오기" }));
  await screen.findByText(/새 공고가 없어요/);
  expect(fetchMock).toHaveBeenCalledTimes(3);
});
