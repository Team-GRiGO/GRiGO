"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  ERROR_MESSAGE,
  FALLBACK_MESSAGE,
  ROOT_OPTION_IDS,
  SUPPORT_FAQ_TREE,
  WELCOME_MESSAGE,
  matchFaqByKeyword,
} from "./supportFaq";
import type { ChatMessage, SupportChatWidgetProps } from "./types";
import styles from "./SupportChatWidget.module.css";

let messageSeq = 0;

function createMessageId(): string {
  messageSeq += 1;
  return `grigo-msg-${Date.now()}-${messageSeq}`;
}

function formatTime(date = new Date()): string {
  return date.toLocaleTimeString("ko-KR", {
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  });
}

function createWelcomeMessage(): ChatMessage {
  return {
    id: createMessageId(),
    role: "bot",
    text: WELCOME_MESSAGE,
    timestamp: formatTime(),
  };
}

export default function SupportChatWidget({
  title = "GRiGO 도우미",
  onSendMessage,
}: SupportChatWidgetProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>(() => [
    createWelcomeMessage(),
  ]);
  const [activeOptionIds, setActiveOptionIds] =
    useState<readonly string[]>(ROOT_OPTION_IDS);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);

  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const launcherRef = useRef<HTMLButtonElement | null>(null);
  const isComposingRef = useRef(false);
  const requestIdRef = useRef(0);
  const abortControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    messagesEndRef.current?.scrollIntoView?.({
      behavior: window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches
        ? "instant"
        : "smooth",
    });
  }, [isOpen, messages, isLoading, activeOptionIds]);

  useEffect(() => {
    if (isOpen) {
      inputRef.current?.focus();
    }
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setIsOpen(false);
        launcherRef.current?.focus();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen]);

  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
    };
  }, []);

  const appendMessage = (role: ChatMessage["role"], text: string) => {
    const next: ChatMessage = {
      id: createMessageId(),
      role,
      text,
      timestamp: formatTime(),
    };
    setMessages((prev) => [...prev, next]);
    return next;
  };

  const handleReset = () => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    requestIdRef.current += 1;
    setIsLoading(false);
    setInput("");
    setMessages([createWelcomeMessage()]);
    setActiveOptionIds(ROOT_OPTION_IDS);
  };

  const handleSelectOption = (nodeId: string) => {
    if (isLoading) return;
    const node = SUPPORT_FAQ_TREE[nodeId];
    if (!node) return;

    appendMessage("user", node.label);
    appendMessage("bot", node.answer);
    setActiveOptionIds(node.nextIds ?? []);
  };

  const submitMessage = async () => {
    const trimmed = input.trim();
    if (!trimmed || isLoading) return;

    appendMessage("user", trimmed);
    setInput("");

    if (onSendMessage) {
      abortControllerRef.current?.abort();
      const controller = new AbortController();
      abortControllerRef.current = controller;

      const currentRequestId = requestIdRef.current + 1;
      requestIdRef.current = currentRequestId;
      setIsLoading(true);
      setActiveOptionIds([]);

      try {
        const reply = await onSendMessage(trimmed, {
          history: messages,
          signal: controller.signal,
        });
        if (
          controller.signal.aborted ||
          requestIdRef.current !== currentRequestId
        ) {
          return;
        }
        appendMessage("bot", reply.trim() || FALLBACK_MESSAGE);
      } catch (err) {
        if (
          controller.signal.aborted ||
          requestIdRef.current !== currentRequestId ||
          (err instanceof DOMException && err.name === "AbortError")
        ) {
          return;
        }
        appendMessage("bot", ERROR_MESSAGE);
      } finally {
        if (requestIdRef.current === currentRequestId) {
          setIsLoading(false);
          abortControllerRef.current = null;
        }
      }
      return;
    }

    const matched = matchFaqByKeyword(trimmed);
    if (matched) {
      appendMessage("bot", matched.answer);
      setActiveOptionIds(matched.nextIds ?? []);
    } else {
      appendMessage("bot", FALLBACK_MESSAGE);
      setActiveOptionIds([]);
    }
  };

  const handleFormSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (isComposingRef.current) return;
    void submitMessage();
  };

  const handleInputKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (
      isComposingRef.current ||
      e.nativeEvent.isComposing ||
      e.keyCode === 229
    ) {
      return;
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void submitMessage();
    }
  };

  const isRootState = messages.length === 1;

  return (
    <div className={styles.root} data-testid="support-chat-root">
      {isOpen && (
        <section
          className={styles.panel}
          role="dialog"
          aria-label={title}
          aria-modal="false"
          data-testid="support-chat-panel"
        >
          <header className={styles.header}>
            <div className={styles.brand}>
              <span className={styles.avatar} aria-hidden="true">
                <img src="/grigo-chatbot-icon.png" alt="" />
              </span>
              <span className={styles.title}>{title}</span>
            </div>
            <div className={styles.headerActions}>
              <button
                type="button"
                className={styles.iconBtn}
                onClick={handleReset}
                title="처음으로"
                aria-label="대화 초기화"
                data-testid="support-chat-reset"
              >
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
                  <path d="M3 3v5h5" />
                </svg>
              </button>
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => {
                  setIsOpen(false);
                  launcherRef.current?.focus();
                }}
                title="닫기"
                aria-label="챗봇 닫기"
                data-testid="support-chat-close"
              >
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <line x1="18" y1="6" x2="6" y2="18" />
                  <line x1="6" y1="6" x2="18" y2="18" />
                </svg>
              </button>
            </div>
          </header>

          <div
            className={styles.messages}
            aria-live="polite"
            data-testid="support-chat-messages"
          >
            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`${styles.row} ${
                  msg.role === "bot" ? styles.rowBot : styles.rowUser
                }`}
                data-role={msg.role}
              >
                <div
                  className={`${styles.bubble} ${
                    msg.role === "bot" ? styles.bubbleBot : styles.bubbleUser
                  }`}
                >
                  {msg.text}
                </div>
                <span className={styles.time}>{msg.timestamp}</span>
              </div>
            ))}

            {isLoading && (
              <div
                className={`${styles.row} ${styles.rowBot}`}
                data-testid="support-chat-loading"
              >
                <div
                  className={`${styles.bubble} ${styles.bubbleBot} ${styles.typing}`}
                  aria-label="답변 작성 중"
                >
                  <span />
                  <span />
                  <span />
                </div>
              </div>
            )}

            {!isLoading && (activeOptionIds.length > 0 || !isRootState) && (
              <div
                className={styles.options}
                data-testid="support-chat-options"
              >
                {activeOptionIds.map((id) => {
                  const node = SUPPORT_FAQ_TREE[id];
                  if (!node) return null;
                  return (
                    <button
                      key={node.id}
                      type="button"
                      className={styles.optionBtn}
                      onClick={() => handleSelectOption(node.id)}
                    >
                      {node.label}
                    </button>
                  );
                })}
                {!isRootState && (
                  <button
                    type="button"
                    className={`${styles.optionBtn} ${styles.optionBtnGhost}`}
                    onClick={handleReset}
                  >
                    처음으로
                  </button>
                )}
              </div>
            )}

            <div ref={messagesEndRef} />
          </div>

          <form className={styles.inputBar} onSubmit={handleFormSubmit}>
            <input
              ref={inputRef}
              type="text"
              className={styles.input}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onCompositionStart={() => {
                isComposingRef.current = true;
              }}
              onCompositionEnd={() => {
                isComposingRef.current = false;
              }}
              onKeyDown={handleInputKeyDown}
              placeholder="궁금한 내용을 입력해 주세요"
              aria-label="문의 내용 입력"
              disabled={isLoading}
              maxLength={1000}
              data-testid="support-chat-input"
            />
            <button
              type="submit"
              className={styles.sendBtn}
              disabled={!input.trim() || isLoading}
              aria-label="전송"
              data-testid="support-chat-send"
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <line x1="12" y1="19" x2="12" y2="5" />
                <polyline points="5 12 12 5 19 12" />
              </svg>
            </button>
          </form>
        </section>
      )}

      <button
        ref={launcherRef}
        type="button"
        className={styles.launcher}
        onClick={() => setIsOpen((prev) => !prev)}
        aria-label={isOpen ? "챗봇 닫기" : "챗봇 열기"}
        aria-expanded={isOpen}
        data-testid="support-chat-launcher"
      >
        {isOpen ? (
          <svg
            width="22"
            height="22"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <line x1="18" y1="6" x2="6" y2="18" />
            <line x1="6" y1="6" x2="18" y2="18" />
          </svg>
        ) : (
          <img src="/grigo-chatbot-icon.png" alt="" />
        )}
      </button>
    </div>
  );
}
