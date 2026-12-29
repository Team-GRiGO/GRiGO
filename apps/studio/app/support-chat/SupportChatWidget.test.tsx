// @vitest-environment jsdom
import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import SupportChatWidget from "./SupportChatWidget";
import {
  ERROR_MESSAGE,
  FALLBACK_MESSAGE,
  SUPPORT_FAQ_TREE,
  matchFaqByKeyword,
} from "./supportFaq";

afterEach(cleanup);

describe("matchFaqByKeyword", () => {
  it("상위 카테고리보다 구체적인 하위 FAQ를 우선 매칭한다", () => {
    expect(matchFaqByKeyword("공개 내리기 어떻게 해요?")?.id).toBe(
      "publish_toggle",
    );
    expect(matchFaqByKeyword("로그인이 안 돼요")?.id).toBe("account_login");
    expect(matchFaqByKeyword("개인 도메인 연결 가능한가요?")?.id).toBe(
      "publish_domain",
    );
  });

  it("매칭 키워드가 없으면 null을 반환한다", () => {
    expect(matchFaqByKeyword("점심 메뉴 추천해줘")).toBeNull();
  });
});

describe("SupportChatWidget", () => {
  it("런처 클릭 시 즉시 단일 채팅창과 1단계 버튼이 열린다(설정/언어 탭 없음)", () => {
    render(<SupportChatWidget />);

    expect(screen.queryByTestId("support-chat-panel")).toBeNull();

    fireEvent.click(screen.getByTestId("support-chat-launcher"));

    expect(screen.getByTestId("support-chat-panel")).toBeTruthy();
    expect(screen.getByText("GRiGO는 처음이에요")).toBeTruthy();
    expect(screen.queryByText("설정")).toBeNull();
    expect(screen.queryByText("언어")).toBeNull();
  });

  it("1단계 -> 2단계 FAQ 선택 후 처음으로 버튼으로 초기화된다", () => {
    render(<SupportChatWidget />);
    fireEvent.click(screen.getByTestId("support-chat-launcher"));

    fireEvent.click(screen.getByRole("button", { name: "공개·도메인·관리" }));
    expect(screen.getByText(SUPPORT_FAQ_TREE.publish.answer)).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", { name: "공개 / 공개 내리기 방법" }),
    );
    expect(
      screen.getByText(SUPPORT_FAQ_TREE.publish_toggle.answer),
    ).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "처음으로" }));
    expect(screen.getByText("GRiGO는 처음이에요")).toBeTruthy();
    expect(
      screen.queryByText(SUPPORT_FAQ_TREE.publish_toggle.answer),
    ).toBeNull();
  });

  it("Escape 키를 누르면 패널이 닫힌다", () => {
    render(<SupportChatWidget />);
    fireEvent.click(screen.getByTestId("support-chat-launcher"));
    expect(screen.getByTestId("support-chat-panel")).toBeTruthy();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("support-chat-panel")).toBeNull();
  });

  it("한글 IME 조합 중 Enter 키는 메시지를 조기 전송하지 않는다", () => {
    const onSendMessage = vi.fn().mockResolvedValue("응답");
    render(<SupportChatWidget onSendMessage={onSendMessage} />);
    fireEvent.click(screen.getByTestId("support-chat-launcher"));

    const input = screen.getByTestId("support-chat-input");
    fireEvent.compositionStart(input);
    fireEvent.change(input, { target: { value: "도메인" } });
    fireEvent.keyDown(input, { key: "Enter" });

    expect(onSendMessage).not.toHaveBeenCalled();

    fireEvent.compositionEnd(input);
    fireEvent.keyDown(input, { key: "Enter" });

    expect(onSendMessage).toHaveBeenCalledTimes(1);
  });

  it("onSendMessage 미연결 시 로컬 키워드 매칭 또는 폴백 문구를 응답한다", () => {
    render(<SupportChatWidget />);
    fireEvent.click(screen.getByTestId("support-chat-launcher"));

    const input = screen.getByTestId("support-chat-input");
    fireEvent.change(input, { target: { value: "공개 내리기 알려줘" } });
    fireEvent.click(screen.getByTestId("support-chat-send"));
    expect(
      screen.getByText(SUPPORT_FAQ_TREE.publish_toggle.answer),
    ).toBeTruthy();

    fireEvent.change(input, { target: { value: "아무 상관없는 질문" } });
    fireEvent.click(screen.getByTestId("support-chat-send"));
    expect(screen.getByText(FALLBACK_MESSAGE.replace(/\s+/g, " "))).toBeTruthy();
  });

  it("onSendMessage 요청 중 초기화하면 이전 응답을 무시하고 abort를 호출한다", async () => {
    let resolvePending!: (value: string) => void;
    let capturedSignal!: AbortSignal;

    const onSendMessage = vi.fn(
      (_msg: string, ctx: { signal: AbortSignal }) => {
        capturedSignal = ctx.signal;
        return new Promise<string>((resolve) => {
          resolvePending = resolve;
        });
      },
    );

    render(<SupportChatWidget onSendMessage={onSendMessage} />);
    fireEvent.click(screen.getByTestId("support-chat-launcher"));

    const input = screen.getByTestId("support-chat-input");
    fireEvent.change(input, { target: { value: "요금 알려줘" } });
    fireEvent.click(screen.getByTestId("support-chat-send"));

    expect(screen.getByTestId("support-chat-loading")).toBeTruthy();

    fireEvent.click(screen.getByTestId("support-chat-reset"));
    expect(capturedSignal.aborted).toBe(true);

    resolvePending("지연된 예전 답변");
    await waitFor(() => {
      expect(screen.queryByText("지연된 예전 답변")).toBeNull();
    });
  });

  it("onSendMessage 에러 발생 시 오류 안내 메시지를 출력한다", async () => {
    const onSendMessage = vi.fn().mockRejectedValue(new Error("network error"));
    render(<SupportChatWidget onSendMessage={onSendMessage} />);
    fireEvent.click(screen.getByTestId("support-chat-launcher"));

    const input = screen.getByTestId("support-chat-input");
    fireEvent.change(input, { target: { value: "오류 테스트" } });
    fireEvent.click(screen.getByTestId("support-chat-send"));

    await waitFor(() => {
      expect(screen.getByText(ERROR_MESSAGE)).toBeTruthy();
    });
  });
});
