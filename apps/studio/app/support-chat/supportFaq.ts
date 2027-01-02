import type { FaqNode } from "./types";

export const WELCOME_MESSAGE =
  "안녕하세요, GRiGO 도우미입니다.\n웹페이지 제작·공개·계정 등 궁금한 항목을 선택하거나 아래 입력창에 바로 질문해 주세요.";

export const FALLBACK_MESSAGE =
  "입력하신 내용과 정확히 일치하는 안내를 찾지 못했어요.\n아래 [처음으로]를 눌러 항목을 고르시거나, 질문을 더 구체적으로 입력해 주세요.";

export const ERROR_MESSAGE =
  "일시적으로 답변을 불러오지 못했어요. 잠시 후 다시 시도해 주세요.";

export const ROOT_OPTION_IDS: readonly string[] = [
  "intro",
  "editor",
  "publish",
  "account",
  "issue",
];

export const SUPPORT_FAQ_TREE: Record<string, FaqNode> = {
  intro: {
    id: "intro",
    label: "GRiGO는 처음이에요",
    answer:
      "GRiGO는 코딩 없이 대화만으로 웹페이지를 만들고 공개·관리할 수 있는 서비스예요. 궁금한 내용을 선택해 주세요.",
    nextIds: ["intro_how", "intro_free"],
    keywords: ["처음", "소개", "어떤 서비스", "사용법", "시작"],
  },
  intro_how: {
    id: "intro_how",
    label: "페이지 만드는 순서",
    answer:
      "홈에서 만들고 싶은 페이지를 설명하고 로그인해 주세요. 생성된 페이지를 미리 본 뒤 공개하기를 눌러 주세요.",
    keywords: ["순서", "만드는 법", "만들기", "제작 방법", "어떻게 만들어"],
  },
  intro_free: {
    id: "intro_free",
    label: "무료 이용·요금 안내",
    answer: "무료 이용 범위와 요금제, 환불 기준은 아직 확정되지 않았어요.",
    keywords: ["무료", "요금", "가격", "결제", "유료", "환불", "플랜"],
  },
  editor: {
    id: "editor",
    label: "페이지 제작·수정",
    answer: "페이지 편집과 관련해 자주 묻는 내용이에요.",
    nextIds: ["editor_ai", "editor_image", "editor_mobile"],
    keywords: ["수정", "편집", "디자인", "문구", "색상", "레이아웃"],
  },
  editor_ai: {
    id: "editor_ai",
    label: "AI로 페이지 수정하는 법",
    answer:
      '편집 화면 채팅창에 "상단 제목을 바꿔줘", "문의 버튼 문구를 수정해줘"처럼 원하는 내용을 자연스럽게 입력하면 반영됩니다.',
    keywords: ["ai 수정", "ai로 수정", "채팅 수정", "자동 생성", "재생성"],
  },
  editor_image: {
    id: "editor_image",
    label: "이미지·로고 넣는 법",
    answer:
      "제작 채팅에서 파일을 선택한 뒤 메시지를 보내면 파일이 서버에 저장되고, 실제 AI 모드에서는 모델에도 전달돼요. 페이지에 이미지로 자동 반영되지는 않아요.",
    keywords: ["이미지", "사진", "로고", "업로드", "파일 첨부", "첨부"],
  },
  editor_mobile: {
    id: "editor_mobile",
    label: "모바일에서도 잘 보이나요?",
    answer:
      "생성된 페이지는 데스크톱과 모바일 화면 크기에 맞게 반응형으로 표시됩니다.",
    keywords: ["모바일", "핸드폰", "반응형", "태블릿"],
  },
  publish: {
    id: "publish",
    label: "공개·도메인·관리",
    answer: "사이트 공개와 주소 관리에 대해 안내해 드릴게요.",
    nextIds: ["publish_toggle", "publish_url", "publish_domain"],
    keywords: ["공개", "배포", "관리 화면"],
  },
  publish_toggle: {
    id: "publish_toggle",
    label: "공개 / 공개 내리기 방법",
    answer:
      "제작 화면 상단의 공개하기를 눌러 확인해 주세요. 공개 중인 페이지는 같은 관리 화면에서 공개 내리기를 눌러 확인할 수 있어요.",
    keywords: ["공개 내리기", "비공개", "내리기", "배포 중단", "내려"],
  },
  publish_url: {
    id: "publish_url",
    label: "공개 주소(URL) 확인",
    answer:
      "공개 완료 화면에서 링크를 확인해 주세요. 기본 주소는 공개 웹 주소 뒤에 /?site=사이트ID가 붙는 형식이에요.",
    keywords: ["공개 주소", "url", "링크", "주소 확인", "접속 주소"],
  },
  publish_domain: {
    id: "publish_domain",
    label: "개인 도메인 연결",
    answer:
      "현재는 GRiGO에서 제공하는 공개 주소를 사용해 주세요. 개인 도메인 연결 지원과 일정은 확정 전이에요.",
    keywords: ["개인 도메인", "도메인 연결", "도메인", "dns", "ssl"],
  },
  account: {
    id: "account",
    label: "계정·로그인 도움",
    answer: "로그인이나 페이지 조회에 문제가 있으신가요?",
    nextIds: ["account_login", "account_missing", "account_delete"],
    keywords: ["계정", "가입", "로그아웃", "본인인증"],
  },
  account_login: {
    id: "account_login",
    label: "로그인이 안 돼요",
    answer:
      "Google 또는 카카오로 로그인해 주세요. 네이버는 버튼이 표시될 때만 이용할 수 있어요. 동의를 취소했다면 다시 로그인해 주세요.",
    keywords: [
      "로그인이 안",
      "로그인 안",
      "로그인 오류",
      "로그인",
      "카카오",
      "팝업",
    ],
  },
  account_missing: {
    id: "account_missing",
    label: "페이지가 안 보여요",
    answer:
      "처음 사용한 로그인 수단과 계정이 맞는지 확인해 주세요. 공개 페이지는 공개 완료 화면에서 받은 주소로 열 수 있어요.",
    keywords: ["안 보여", "사라졌", "빈 목록", "페이지가 없", "내 페이지"],
  },
  account_delete: {
    id: "account_delete",
    label: "계정·데이터 삭제 문의",
    answer:
      "현재 Studio에서 회원탈퇴 신청은 비활성화돼 있어요. 데이터 삭제 절차는 확정 전이에요. 문의는 계정 화면에서 접수할 수 있어요.",
    keywords: ["계정 삭제", "데이터 삭제", "탈퇴", "초기화", "개인정보"],
  },
  issue: {
    id: "issue",
    label: "오류 제보·기타 문의",
    answer:
      "입력한 내용을 따로 복사한 뒤 새로고침해 주세요. 이 채팅은 사용법을 안내해요. 오류와 문의는 계정 화면에서 접수해 주세요.",
    keywords: [
      "오류",
      "버그",
      "에러",
      "멈춤",
      "느림",
      "문의",
      "제보",
      "고객센터",
    ],
  },
};

function normalizeText(value: string): string {
  return value.trim().toLowerCase().replace(/\s+/g, " ");
}

/**
 * 상위 카테고리보다 구체적 하위 항목(leaf)과 긴 키워드를 우선 매칭한다.
 */
export function matchFaqByKeyword(input: string): FaqNode | null {
  const normalized = normalizeText(input);
  if (!normalized) return null;

  let bestNode: FaqNode | null = null;
  let bestScore = 0;

  for (const node of Object.values(SUPPORT_FAQ_TREE)) {
    if (!node.keywords?.length) continue;

    let longestMatch = 0;
    let matchCount = 0;

    for (const rawKw of node.keywords) {
      const kw = normalizeText(rawKw);
      if (kw && normalized.includes(kw)) {
        matchCount += 1;
        if (kw.length > longestMatch) {
          longestMatch = kw.length;
        }
      }
    }

    if (matchCount === 0) continue;

    const isLeaf = !node.nextIds || node.nextIds.length === 0;
    const score = longestMatch * 10 + matchCount * 3 + (isLeaf ? 5 : 0);

    if (score > bestScore) {
      bestScore = score;
      bestNode = node;
    }
  }

  return bestNode;
}
