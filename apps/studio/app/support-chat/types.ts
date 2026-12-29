export interface FaqNode {
  id: string;
  label: string;
  answer: string;
  nextIds?: string[];
  keywords?: string[];
}

export type MessageRole = "bot" | "user";

export interface ChatMessage {
  id: string;
  role: MessageRole;
  text: string;
  timestamp: string;
}

export interface SendMessageContext {
  history: ChatMessage[];
  signal: AbortSignal;
}

export interface SupportChatWidgetProps {
  /** 챗봇 상단 헤더 제목 */
  title?: string;
  /** 자유 텍스트 질문 시 호출할 API 핸들러 (미전달 시 로컬 키워드 매칭 폴백) */
  onSendMessage?: (
    message: string,
    context: SendMessageContext,
  ) => Promise<string>;
}
