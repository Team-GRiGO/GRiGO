// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PAGES, ViewBar } from "./studio";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each([
  { added: [], names: ["메인 페이지"] },
  { added: ["수업 안내", "오시는 길"], names: ["메인 페이지", "수업 안내", "오시는 길"] },
])("lists the main page and only the added pages: $added", ({ added, names }) => {
  vi.stubGlobal("React", React);
  const { container } = render(
    <ViewBar
      siteName="도예 공방"
      renameLocked={false}
      onRename={vi.fn()}
      pages
      page={0}
      onPage={vi.fn()}
      formLocked={false}
      onForm={vi.fn()}
      onBooking={vi.fn()}
      pageNames={[...PAGES, ...added]}
      onTab={vi.fn()}
      locked={false}
      hasSite
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "도예 공방" }));
  expect([...container.querySelectorAll(".g-pages-list button")].map((item) => item.textContent)).toEqual(names);
});
