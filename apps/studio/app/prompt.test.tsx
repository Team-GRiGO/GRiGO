// @vitest-environment jsdom
import React from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { PromptBox } from "./prompt";
import { attachmentIdentity } from "./attachment-identity";

const scrollTo = HTMLElement.prototype.scrollTo;
beforeEach(() => {
  vi.stubGlobal("React", React);
  HTMLElement.prototype.scrollTo = vi.fn();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  HTMLElement.prototype.scrollTo = scrollTo;
});
const props = {
  label: "요청",
  placeholder: "요청",
  value: "수정",
  onChange: () => {},
  busy: false,
};
const file = (content: string) =>
  new File([content], "same.txt", { lastModified: 1 });
function pick(container: HTMLElement, files: File[]) {
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files },
  });
}
function chips() {
  return within(screen.getByRole("list", { name: "첨부한 파일" })).getAllByRole(
    "listitem",
  );
}

it("실패한 A와 대기 중 고른 B의 메타데이터가 같아도 두 첨부와 재시도 ID를 보존한다", () => {
  const a = file("A"),
    b = file("B");
  expect([a.name, a.size, a.lastModified]).toEqual([
    b.name,
    b.size,
    b.lastModified,
  ]);
  const key = attachmentIdentity(),
    uploaded = new Map<string, string>();
  const sent: File[][] = [],
    sentIds: string[][] = [];
  const onSend = (files: File[]) => {
    sent.push(files);
    sentIds.push(
      files.map((f) => {
        const id = key("site", f);
        if (!uploaded.has(id)) uploaded.set(id, `file-${uploaded.size + 1}`);
        return uploaded.get(id)!;
      }),
    );
    return true;
  };
  const error = vi.spyOn(console, "error");
  const { container, rerender } = render(
    <PromptBox {...props} onSend={onSend} />,
  );
  pick(container, [a]);
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  expect(sent[0]).toEqual([a]);
  rerender(<PromptBox {...props} onSend={onSend} busy />);
  pick(container, [b]);
  expect(chips()).toHaveLength(1);
  rerender(
    <PromptBox {...props} onSend={onSend} restored={{ seq: 1, files: [a] }} />,
  );
  expect(chips()).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  expect(sent[1]).toEqual([a, b]);
  expect(sentIds).toEqual([["file-1"], ["file-1", "file-2"]]);
  expect(error).not.toHaveBeenCalled();
});

it("같은 객체는 한 번만 추가하고 동일 메타데이터의 다른 파일은 개별 삭제한다", () => {
  const a = file("A"),
    b = file("B"),
    onSend = vi.fn(() => true);
  const { container, rerender } = render(
    <PromptBox {...props} onSend={onSend} />,
  );
  pick(container, [a, a, b]);
  pick(container, [a]);
  expect(chips()).toHaveLength(2);
  rerender(
    <PromptBox
      {...props}
      onSend={onSend}
      restored={{ seq: 1, files: [a, a] }}
    />,
  );
  expect(chips()).toHaveLength(2);
  fireEvent.click(
    within(chips()[0]).getByRole("button", { name: "same.txt 삭제" }),
  );
  expect(chips()).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  expect(onSend).toHaveBeenCalledWith([b]);
});
