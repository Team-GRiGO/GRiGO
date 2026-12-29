export { default as SupportChatWidget } from "./SupportChatWidget";
export { createSupportChatSender } from "./supportChatApi";
export {
  ERROR_MESSAGE,
  FALLBACK_MESSAGE,
  ROOT_OPTION_IDS,
  SUPPORT_FAQ_TREE,
  WELCOME_MESSAGE,
  matchFaqByKeyword,
} from "./supportFaq";
export type {
  ChatMessage,
  FaqNode,
  MessageRole,
  SendMessageContext,
  SupportChatWidgetProps,
} from "./types";
