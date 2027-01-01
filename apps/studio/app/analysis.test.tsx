// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Analysis } from "./analysis";
import type { Report, ReportDetail } from "./api";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const REAL_REPORT: Report = {
  synthetic: false,
  reportId: "visits-founder-a",
  asOf: "2026-12-29",
  dailyVisitors: [0, 0, 0, 0, 1, 2, 3],
  siteName: "도예 공방",
  cta: { seen: 2, clicked: 1 },
  reach: [
    { name: "소개", seen: 3 },
    { name: "수업", seen: 1 },
  ],
  before: {
    cta: { seen: 2, clicked: 1 },
    reach: [
      { name: "소개", seen: 2 },
      { name: "수업", seen: 1 },
    ],
  },
};

const DETAIL_7: ReportDetail = {
  days: 7,
  asOf: "2026-12-29",
  timezone: "Asia/Seoul",
  baseRelease: "r2",
  totalVisitorDays: 12,
  hourlyVisitorDays: 10,
  dailyVisitors: [0, 0, 0, 0, 2, 4, 6],
  reach: [
    { name: "소개", seen: 5 },
    { name: "수업", seen: 2 },
  ],
  cta: { seen: 4, clicked: 2 },
  buttons: [
    { blockId: "menu", name: "상단 신청", seen: 4, clicked: 2 },
    { blockId: "bottom", name: "하단 문의", seen: 0, clicked: 0 },
  ],
  hourly: Array.from({ length: 24 }, (_, hour) => ({
    hour,
    visitors: hour === 14 ? 4 : hour === 20 ? 2 : 0,
  })),
  releases: [
    {
      releaseId: "r2",
      current: true,
      visitors: 4,
      clicked: 2,
      firstDay: "2026-12-28",
      lastDay: "2026-12-29",
    },
    {
      releaseId: "r1",
      current: false,
      visitors: 0,
      clicked: 0,
    },
  ],
};

it("loads 7-day and 30-day breakdown for real reports and handles zero denominators", async () => {
  vi.stubGlobal("React", React);
  const onDetail = vi.fn(async (days: 7 | 30) => ({ ...DETAIL_7, days }));

  render(
    <Analysis
      report={REAL_REPORT}
      proposing={false}
      onProposal={vi.fn()}
      onDetail={onDetail}
    />,
  );

  fireEvent.click(screen.getByRole("button", { name: "최근 7일" }));

  await waitFor(() => {
    expect(screen.getByText("최근 7일에는 오후 2시에 가장 많이 왔어요")).toBeTruthy();
  });
  expect(onDetail).toHaveBeenCalledWith(7);
  expect(screen.getByText("상단 신청")).toBeTruthy();
  expect(screen.getByText("하단 문의")).toBeTruthy();
  expect(screen.getAllByText("계산할 수 없어요").length).toBeGreaterThanOrEqual(2);
  expect(screen.getByText("현재 공개본")).toBeTruthy();
  expect(screen.getByText(/시간 정보가 없는 이전 기록 2명은 제외됐어요/)).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "최근 30일" }));
  await waitFor(() => {
    expect(onDetail).toHaveBeenCalledWith(30);
  });
});

it("avoids peak conclusion when hourly sample is small even if total visitors are high", async () => {
  vi.stubGlobal("React", React);
  const onDetail = vi.fn(async (days: 7 | 30) => ({
    ...DETAIL_7,
    days,
    totalVisitorDays: 501,
    hourlyVisitorDays: 1,
    hourly: Array.from({ length: 24 }, (_, hour) => ({
      hour,
      visitors: hour === 14 ? 1 : 0,
    })),
  }));

  render(
    <Analysis
      report={REAL_REPORT}
      proposing={false}
      onProposal={vi.fn()}
      onDetail={onDetail}
    />,
  );

  fireEvent.click(screen.getByRole("button", { name: "최근 30일" }));
  await waitFor(() => {
    expect(screen.getByText("최근 30일 시간대별 기록을 모으고 있어요")).toBeTruthy();
  });
  expect(screen.queryByText(/가장 많이 왔어요/)).toBeNull();
  expect(screen.getByText(/시간 정보가 없는 이전 기록 500명은 제외됐어요/)).toBeTruthy();
  expect(screen.getByText(/시간이 기록된 방문자가 적어 경향을 단정하기 어려워요/)).toBeTruthy();
});

it("allows opening 30-day detail even when last 7 days have zero visitors and uses period copy", async () => {
  vi.stubGlobal("React", React);
  const waitingReport: Report = {
    ...REAL_REPORT,
    dailyVisitors: [0, 0, 0, 0, 0, 0, 0],
    cta: { seen: 0, clicked: 0 },
    reach: [
      { name: "소개", seen: 0 },
      { name: "수업", seen: 0 },
    ],
    before: undefined,
  };
  const onDetail = vi.fn(async (days: 7 | 30) => ({
    ...DETAIL_7,
    days,
    cta: { seen: 0, clicked: 0 },
    reach: [
      { name: "소개", seen: 0 },
      { name: "수업", seen: 0 },
    ],
  }));

  render(
    <Analysis
      report={waitingReport}
      proposing={false}
      onProposal={vi.fn()}
      onDetail={onDetail}
    />,
  );

  fireEvent.click(screen.getByRole("button", { name: "최근 30일" }));
  await waitFor(() => {
    expect(screen.getByText("최근 30일에는 이 페이지를 본 기록이 없어요")).toBeTruthy();
  });
  expect(screen.getByText("최근 30일에는 버튼을 본 사람이 없었어요")).toBeTruthy();
});

it("shows retry button on detail failure and recovers on retry", async () => {
  vi.stubGlobal("React", React);
  const onDetail = vi
    .fn<(days: 7 | 30) => Promise<ReportDetail>>()
    .mockRejectedValueOnce(new TypeError("network"))
    .mockResolvedValueOnce(DETAIL_7);

  render(
    <Analysis
      report={REAL_REPORT}
      proposing={false}
      onProposal={vi.fn()}
      onDetail={onDetail}
    />,
  );

  fireEvent.click(screen.getByRole("button", { name: "최근 7일" }));
  await waitFor(() => {
    expect(
      screen.getAllByText("서버와 연결되지 않아 상세 기록을 확인하지 못했어요.").length,
    ).toBeGreaterThan(0);
  });

  fireEvent.click(screen.getAllByRole("button", { name: "다시 시도" })[0]);
  await waitFor(() => {
    expect(screen.getByText("최근 7일에는 오후 2시에 가장 많이 왔어요")).toBeTruthy();
  });
  expect(onDetail).toHaveBeenCalledTimes(2);
});

it("keeps 7-day and 30-day buttons disabled on synthetic demo reports", () => {
  vi.stubGlobal("React", React);
  render(
    <Analysis
      report={{ ...REAL_REPORT, synthetic: true }}
      proposing={false}
      onProposal={vi.fn()}
      onDetail={vi.fn()}
    />,
  );
  expect(
    (screen.getByRole("button", { name: "최근 7일" }) as HTMLButtonElement).disabled,
  ).toBe(true);
  expect(
    (screen.getByRole("button", { name: "최근 30일" }) as HTMLButtonElement).disabled,
  ).toBe(true);
});

it("refreshes selected period detail when a new report object arrives on the same day", async () => {
  vi.stubGlobal("React", React);
  const onDetail = vi
    .fn<(days: 7 | 30) => Promise<ReportDetail>>()
    .mockResolvedValueOnce(DETAIL_7)
    .mockResolvedValueOnce({
      ...DETAIL_7,
      baseRelease: "r3",
      releases: [
        {
          releaseId: "r3",
          current: true,
          visitors: 10,
          clicked: 5,
          firstDay: "2026-12-29",
          lastDay: "2026-12-29",
        },
      ],
    });

  const { rerender } = render(
    <Analysis
      report={REAL_REPORT}
      proposing={false}
      onProposal={vi.fn()}
      onDetail={onDetail}
    />,
  );

  fireEvent.click(screen.getByRole("button", { name: "최근 7일" }));
  await waitFor(() => {
    expect(screen.getByText("r2")).toBeTruthy();
  });
  expect(onDetail).toHaveBeenCalledTimes(1);

  // Same reportId and asOf, new report object (e.g., re-opening 분석 tab on the same day)
  rerender(
    <Analysis
      report={{ ...REAL_REPORT, dailyVisitors: [0, 0, 0, 0, 1, 2, 4] }}
      proposing={false}
      onProposal={vi.fn()}
      onDetail={onDetail}
    />,
  );

  await waitFor(() => {
    expect(screen.getByText("r3")).toBeTruthy();
  });
  expect(onDetail).toHaveBeenCalledTimes(2);
});
