import type { Part } from "@grigo/renderer";
import { PAGE_LINKS_PAUSED } from "./api";
import { LIMIT } from "./questions";
import { imageMessages, stockPhotoMessages } from "./api";
import { Message, STEPS } from "./studio";

// 만들고 고치는 동안 채팅에 남기는 말
export const opening = (text: string): Message[] => [
  ...(text ? [{ who: "me" as const, text }] : []),
  {
    who: "ai",
    text: "좋아요, 사이트를 그려볼게요.",
    steps: STEPS,
  },
];
export const ready: Message = {
  who: "ai",
  card: true,
  text: "첫 화면이 완성됐어요. 바꾸고 싶은 점이 있으면 편하게 말해주세요.",
};
// 채팅으로 보낸 수정 요청. 끝나지 않으면 보낸 그대로 입력창에 돌려놓는다.
export type Fix = {
  text: string;
  // 미리보기에서 고른 요소. 없으면 페이지 전체를 고친다.
  id?: string;
  // 섹션 안에서 고른 부분들
  parts?: Part[];
  kind?: string;
  about?: string;
  // 질문에 답한 내용을 모아 보낸 것이면 그 개수
  answers?: number;
  // 함께 첨부한 파일. 업로드 뒤 fileIds로 보낸다.
  files?: File[];
};
export const fixOpening = ({
  text,
  kind = "페이지",
  about,
  answers,
}: Fix): Message[] => {
  if (answers)
    return [
      {
        who: "ai",
        text: "네, 답한 내용을 넣어볼게요.",
        steps: ["답한 내용 넣기"],
      },
    ];
  return [
    { who: "me", text, about },
    {
      who: "ai",
      text: "네, " + objectOf(kind) + " 고쳐볼게요.",
      steps: [kind + " 고치기"],
    },
  ];
};
export const MAKE_STOPPED =
  "만들기를 멈췄어요. 내용을 고쳐서 다시 보내주세요.";
// 한 사이트나 서비스 전체에서 동시에 만들 수 있는 수를 넘었을 때(429). 새로 만들 때와 고칠 때 같이 쓴다.
export const BUSY =
  "지금 만들고 있는 작업이 많아요. 잠시 뒤 다시 보내주세요.";
export const DRAINING =
  "취소한 작업이 아직 AI 응답을 기다리고 있어요. 호출 시작 후 최대 5분 안에 정리되면 다시 보낼 수 있어요.";
// 받침에 맞춘 목적격 조사
export const objectOf = (word: string) => {
  const c = word.charCodeAt(word.length - 1) - 0xac00;
  if (c < 0 || c > 11171) return `${word}을(를)`;
  return word + (c % 28 ? "을" : "를");
};
// 마지막 단계 목록을 끝까지 마친 것으로 표시한다. 뒤에 다른 요청이 와도 그대로 남는다.
export const finish = (messages: Message[]) => {
  const last = messages.findLastIndex((m) => m.steps);
  return messages.map((m, i) => (i === last ? { ...m, done: true } : m));
};
// 새로 만들지 못한 이유. 서버의 실패 코드로 찾고, 없으면 failed()의 기본 문구를 쓴다.
export const MAKE_REASONS: Record<string, string> = {
  ...stockPhotoMessages,
  NOT_PAGE_REQUEST:
    "저는 페이지를 만드는 일을 도와드려요. 어떤 페이지를 만들고 싶은지 알려주세요. 예: 토요일 요가 수업 소개 페이지",
  403: "이 계정으로는 사이트를 만들 수 없어요. 로그인한 계정을 확인해주세요.",
};
// 그대로 다시 보내도 또 실패할 수 있는 경우에는 할 일을 알려준다. 서버의 상태 코드나 실패 코드로 찾는다.
export const FIX_REASONS: Record<string, string> = {
  ...stockPhotoMessages,
  INVALID_OUTPUT:
    "AI가 요청을 제대로 이해하지 못했어요. 조금 더 자세히 적어서 보내주세요.",
  GENERATION_TIMEOUT:
    "시간이 너무 오래 걸려서 고치지 못했어요. 한 번에 한 가지씩 나눠서 보내주세요.",
  403: "로그인한 계정이 바뀌어서 고치지 못했어요. 새로고침한 뒤 계정을 확인해주세요.",
  409: "이 페이지는 최신 상태가 아니에요. 새로고침한 뒤 다시 보내주세요.",
  422: "지금 페이지에 고칠 수 없는 내용이 있어요. 되돌리기를 누른 뒤 다시 보내주세요.",
  429: BUSY,
};
// 다른 창에서 공개했고 새로고침하면 두 내용 중에서 고를 수 있을 때 409 대신 쓴다.
export const FIX_CHOICE =
  "다른 창에서 공개한 내용이 있어요. 새로고침하면 어떤 내용으로 이어서 고칠지 고를 수 있어요.";
// 보내기 전에 다른 탭이 먼저 저장한 것을 알았을 때. 고르는 팝업이 함께 뜬다.
export const SAVED_ELSEWHERE =
  "다른 창에서 고친 내용이 있어서 아직 보내지 않았어요. 어떤 내용을 쓸지 고른 뒤 다시 보내주세요.";
export const FIX_FAILED =
  "잠시 문제가 생겨서 고치지 못했어요. 다시 한번 보내주세요.";
export const TOO_LONG = `글이 너무 길어요. ${LIMIT}자 안으로 줄여서 다시 보내주세요.`;
export const NO_SITE =
  "이 계정의 사이트를 확인하지 못했어요. 다른 계정으로 로그인하거나 담당자에게 문의해주세요.";
// 채팅에 첨부한 파일은 자동으로 업로드하지 않는다.
export const FILES_UNSENT =
  "첨부한 파일은 아직 전달되지 않아요. 필요한 내용은 글로 적어주세요. 섹션 사진은 편집기의 ‘색과 사진 바꾸기’에서 올릴 수 있어요.";
// 공개하지 못한 이유. 서버의 상태 코드로 찾는다.
export const PUBLISH_REASONS: Record<string, string> = {
  403: "로그인한 계정이 바뀌어서 공개하지 못했어요.\n새로고침한 뒤 계정을 확인해주세요.",
  409: "다른 창에서 이미 공개했어요.\n새로고침해도 안 되면 새로 만들어주세요.",
  422: "지금 페이지에 공개할 수 없는 내용이 있어요.\n내용을 고친 뒤 다시 공개해주세요.",
};
// 서버가 공개 전에 기능을 검사해 막은 이유(apps/control-api/releases.py의 publish).
export const PUBLISH_BLOCKS: Record<string, string> = {
  PAGE_LINKS_NOT_ENABLED: PAGE_LINKS_PAUSED,
  PAGE_NOT_FOUND: "연결한 페이지를 찾지 못했어요. 페이지 설정에서 버튼이 갈 곳을 다시 골라 주세요.",
  SECTION_NOT_FOUND: "연결한 섹션이 없어요. 페이지 설정에서 다른 섹션을 골라 주세요.",
  DETAIL_NOT_FOUND: "상세 페이지를 찾지 못했어요. 버튼이 갈 상세 페이지를 선택해 주세요.",
  DUPLICATE_DETAIL_TEMPLATE: "상세 페이지는 여러 항목이 함께 사용해요. 한 개만 남겨 주세요.",
  FEATURE_UNAVAILABLE: "연결한 신청 또는 예약 기능이 꺼져 있어요. 기능을 켜거나 연결을 해제해 주세요.",
  MODULE_NOT_READY: "이 템플릿에 필요한 기능이 아직 준비되지 않아 공개하지 못했어요.\n신청 받기와 예약 받기에서 필요한 설정을 확인해 주세요.",
  ITEM_NOT_FOUND: "버튼에 연결한 항목을 확인할 수 없어요. 항목 ID와 판매 상태를 확인해 주세요.",
  ITEM_CATALOG_UNAVAILABLE: "상품·서비스 목록을 확인할 수 없어 공개하지 못했어요.",
  INCOMPATIBLE_PAGE_LAYOUT: "공통 메뉴와 추가 페이지의 구성을 함께 쓸 수 없어요. 페이지 구성을 확인해 주세요.",
  ...imageMessages,
  UNKNOWN_FEATURE: "아직 지원하지 않는 기능으로 가는 버튼이 있어 공개하지 못했어요.\n채팅으로 그 버튼을 바꿔 달라고 하거나 페이지를 새로 만들어주세요.",
};
export const PUBLISH_CHOICE =
  "다른 창에서 이미 공개했어요.\n새로고침하면 어떤 내용을 공개할지 고를 수 있어요.";
// 답을 받지 못했으면 이미 공개됐을 수도 있다. 다시 누르면 같은 요청으로 이어진다.
export const PUBLISH_UNSURE =
  "공개됐는지 확인하지 못했어요.\n공개하기를 다시 눌러 확인해주세요.";
