import type { SendMessageContext } from "./types";

export interface SupportChatApiResponse {
  reply: string;
  source?: "llm" | "fallback";
}

export interface SupportChatClientOptions {
  /** 기본값: '' (같은 오리진의 /v1/support/chat 호출) */
  baseUrl?: string;
  /** 기본값: '/v1/support/chat' */
  endpoint?: string;
  /** 추가 요청 헤더 (필요 시 인증 헤더 등 주입) */
  headers?: Record<string, string>;
}

export function createSupportChatSender(
  options: SupportChatClientOptions = {},
) {
  const baseUrl = (options.baseUrl ?? "").replace(/\/$/, "");
  const endpoint = options.endpoint ?? "/v1/support/chat";
  const url = `${baseUrl}${endpoint}`;

  return async (
    message: string,
    context: SendMessageContext,
  ): Promise<string> => {
    const response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...options.headers,
      },
      body: JSON.stringify({
        message,
        history: context.history.slice(-10).map((item) => ({
          role: item.role,
          text: item.text,
        })),
      }),
      signal: context.signal,
    });

    if (!response.ok) {
      throw new Error(`Support chat API failed: ${response.status}`);
    }

    const data = (await response.json()) as Partial<SupportChatApiResponse>;
    if (typeof data.reply !== "string") {
      throw new Error("Invalid support chat response payload");
    }

    return data.reply;
  };
}
