// @vitest-environment jsdom
import React from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CreatorReview } from "../admin/creator-review";
import { CreatorCenter } from "./creator";
import {
  MarketError,
  marketRequest,
  submitOnce,
  type CreatorItem,
} from "./market-api";

vi.mock("./market-api", async (original) => ({
  ...(await original<typeof import("./market-api")>()),
  marketRequest: vi.fn(),
  submitOnce: vi.fn(),
}));

const founder = {
  userId: "creator",
  provider: "google" as const,
  name: null,
  profileImageUrl: null,
  siteId: null,
};
const fields = {
  title: "운영 안내",
  description: "사이트 운영을 안내합니다.",
  source: "직접 작성",
  license: "CC-BY-4.0",
  price: 0,
  content: "고객에게 사이트를 소개하세요.",
};
const item: CreatorItem = {
  ...fields,
  id: "creator_test",
  kind: "article",
  creatorId: founder.userId,
  author: "제작자",
  currentVersion: 1,
  status: "pending",
  updatedAt: "2027-01-02T00:00:00Z",
  appeals: [],
  versions: [
    {
      ...fields,
      version: 1,
      status: "pending",
      submittedAt: "2027-01-02T00:00:00Z",
    },
  ],
};

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it("제작자가 콘텐츠 유형·출처·라이선스와 본문을 제출할 수 있다", async () => {
  vi.stubGlobal("React", React);
  vi.mocked(marketRequest).mockResolvedValue({ items: [] });
  vi.mocked(submitOnce).mockResolvedValue(item);
  render(<CreatorCenter founder={founder} />);
  await screen.findByText(
    "아직 제출한 콘텐츠가 없어요. 새 콘텐츠를 제출해 보세요.",
  );
  fireEvent.click(screen.getByRole("button", { name: "새 콘텐츠 제출" }));
  fireEvent.change(screen.getByLabelText("콘텐츠 유형"), {
    target: { value: "article" },
  });
  fireEvent.change(screen.getByLabelText("제작자 이름"), {
    target: { value: item.author },
  });
  fireEvent.change(screen.getByLabelText("제목", { exact: true }), {
    target: { value: fields.title },
  });
  fireEvent.change(screen.getByLabelText("소개"), {
    target: { value: fields.description },
  });
  fireEvent.change(screen.getByLabelText("출처"), {
    target: { value: fields.source },
  });
  fireEvent.change(screen.getByLabelText("사용 범위"), {
    target: { value: fields.license },
  });
  fireEvent.change(screen.getByLabelText("글 본문"), {
    target: { value: fields.content },
  });
  fireEvent.click(screen.getByRole("button", { name: "심사 요청하기" }));
  await screen.findByText(
    "심사를 요청했어요. 결과는 이곳에서 확인할 수 있어요.",
  );
  expect(submitOnce).toHaveBeenCalledWith(
    founder.userId,
    "/creator/submissions",
    { ...fields, kind: "article", author: item.author },
  );
  vi.unstubAllGlobals();
});

it("운영자는 명시적으로 심사를 결정해야 하며 자기 작품 승인 거절은 화면에서 안내한다", async () => {
  vi.stubGlobal("React", React);
  const onAccessError = vi.fn();
  vi.mocked(marketRequest).mockImplementation(async (path, body) => {
    if (body) throw new MarketError(403, "SELF_REVIEW_FORBIDDEN");
    return path === "/submissions/creator_test" ? item : { items: [item] };
  });
  render(<CreatorReview canEdit onAccessError={onAccessError} />);
  fireEvent.click(await screen.findByRole("button", { name: fields.title }));
  const save = await screen.findByRole("button", { name: "심사 결과 저장" });
  expect((save as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("결정"), {
    target: { value: "approved" },
  });
  fireEvent.click(save);
  await screen.findByText("본인 작품은 심사하거나 처리할 수 없어요.");
  expect(onAccessError).not.toHaveBeenCalled();
  await waitFor(() =>
    expect(marketRequest).toHaveBeenCalledWith(
      "/submissions/creator_test/versions/1/review",
      { decision: "approved", note: "" },
      undefined,
      true,
    ),
  );
  vi.unstubAllGlobals();
});
