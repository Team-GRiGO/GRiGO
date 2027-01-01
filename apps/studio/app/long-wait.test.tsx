// @vitest-environment jsdom
import React from "react";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LongWait } from "./studio";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("shows a long-running notice after two minutes and clears it on completion", () => {
  vi.stubGlobal("React", React);
  vi.useFakeTimers();
  const { rerender, container } = render(<LongWait active />);
  container.scrollTo = vi.fn();
  act(() => vi.advanceTimersByTime(119_999));
  expect(screen.queryByRole("status")).toBeNull();
  act(() => vi.advanceTimersByTime(1));
  expect(screen.getByRole("status").textContent).toContain("계속 작업 중");
  expect(container.scrollTo).toHaveBeenCalledOnce();
  rerender(<LongWait active={false} />);
  expect(screen.queryByRole("status")).toBeNull();
  rerender(<LongWait active />);
  expect(screen.queryByRole("status")).toBeNull();
});
