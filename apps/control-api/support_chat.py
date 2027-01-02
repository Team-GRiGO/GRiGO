from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Annotated, Literal, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator

router = APIRouter(prefix="/v1/support", tags=["support"])

SUPPORT_SYSTEM_PROMPT = (
    "너는 노코드 AI 웹빌더 서비스 'GRiGO'의 고객지원 챗봇이다.\n"
    "다음 안내만 근거로 답하고, 확인되지 않은 정책은 확정 전이라고 안내한다.\n"
    "홈에서 만들고 싶은 페이지를 설명하고 로그인해 주세요. 생성된 페이지를 미리 본 뒤 공개하기를 눌러 주세요.\n"
    "무료 이용 범위와 요금제, 환불 기준은 아직 확정되지 않았어요.\n"
    "제작 채팅에서 파일을 선택한 뒤 메시지를 보내면 파일이 서버에 저장되고, 실제 AI 모드에서는 모델에도 전달돼요. 페이지에 이미지로 자동 반영되지는 않아요.\n"
    "제작 화면 상단의 공개하기를 눌러 확인해 주세요. 공개 중인 페이지는 같은 관리 화면에서 공개 내리기를 눌러 확인할 수 있어요.\n"
    "공개 완료 화면에서 링크를 확인해 주세요. 기본 주소는 공개 웹 주소 뒤에 /?site=사이트ID가 붙는 형식이에요.\n"
    "현재는 GRiGO에서 제공하는 공개 주소를 사용해 주세요. 개인 도메인 연결 지원과 일정은 확정 전이에요.\n"
    "Google 또는 카카오로 로그인해 주세요. 네이버는 버튼이 표시될 때만 이용할 수 있어요. 동의를 취소했다면 다시 로그인해 주세요.\n"
    "처음 사용한 로그인 수단과 계정이 맞는지 확인해 주세요. 공개 페이지는 공개 완료 화면에서 받은 주소로 열 수 있어요.\n"
    "현재 Studio에서 회원탈퇴 신청은 비활성화돼 있어요. 데이터 삭제 절차는 확정 전이에요. 문의는 계정 화면에서 접수할 수 있어요.\n"
    "입력한 내용을 따로 복사한 뒤 새로고침해 주세요. 이 채팅은 사용법을 안내해요. 오류와 문의는 계정 화면에서 접수해 주세요.\n"
    "- 형식: 작은 채팅창에서 읽기 쉽게 3~5줄 이내로 정리한다."
)


class ChatHistoryItem(BaseModel):
    role: Literal["bot", "user"]
    text: str = Field(..., min_length=1, max_length=1000)


class SupportChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=1000)
    history: list[ChatHistoryItem] = Field(default_factory=list, max_length=20)

    @field_validator("message")
    @classmethod
    def validate_message_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("질문 내용을 입력해 주세요.")
        return stripped


class SupportChatResponse(BaseModel):
    reply: str
    source: Literal["llm", "fallback"]


class SupportResponder(Protocol):
    async def reply(
        self,
        message: str,
        history: list[ChatHistoryItem],
    ) -> SupportChatResponse: ...


class KeywordFallbackResponder:
    """LLM 연동 전에도 엔드포인트가 즉시 동작하도록 제공하는 기본 폴백 응답기."""

    _RULES: tuple[tuple[tuple[str, ...], str], ...] = (
        (
            ("공개 내리기", "비공개", "내리기", "공개하기", "공개"),
            "제작 화면 상단의 공개하기를 눌러 확인해 주세요. 공개 중인 페이지는 같은 관리 화면에서 공개 내리기를 눌러 확인할 수 있어요.",
        ),
        (
            ("개인 도메인", "도메인", "dns", "ssl"),
            "현재는 GRiGO에서 제공하는 공개 주소를 사용해 주세요. 개인 도메인 연결 지원과 일정은 확정 전이에요.",
        ),
        (
            ("로그인", "카카오", "구글", "네이버", "google", "계정"),
            "Google 또는 카카오로 로그인해 주세요. 네이버는 버튼이 표시될 때만 이용할 수 있어요. 동의를 취소했다면 다시 로그인해 주세요.",
        ),
        (
            ("요금", "가격", "무료", "유료", "환불", "결제"),
            "무료 이용 범위와 요금제, 환불 기준은 아직 확정되지 않았어요.",
        ),
        (
            ("이미지", "사진", "로고", "첨부", "업로드"),
            "제작 채팅에서 파일을 선택한 뒤 메시지를 보내면 파일이 서버에 저장되고, 실제 AI 모드에서는 모델에도 전달돼요. 페이지에 이미지로 자동 반영되지는 않아요.",
        ),
        (
            ("오류", "문의", "버그", "에러", "멈춤", "제보"),
            "입력한 내용을 따로 복사한 뒤 새로고침해 주세요. 이 채팅은 사용법을 안내해요. 오류와 문의는 계정 화면에서 접수해 주세요.",
        ),
        (
            ("공개 주소", "링크", "url", "주소"),
            "공개 완료 화면에서 링크를 확인해 주세요. 기본 주소는 공개 웹 주소 뒤에 /?site=사이트ID가 붙는 형식이에요.",
        ),
        (
            ("탈퇴", "삭제"),
            "현재 Studio에서 회원탈퇴 신청은 비활성화돼 있어요. 데이터 삭제 절차는 확정 전이에요. 문의는 계정 화면에서 접수할 수 있어요.",
        ),
        (
            ("만들기", "제작", "생성"),
            "홈에서 만들고 싶은 페이지를 설명하고 로그인해 주세요. 생성된 페이지를 미리 본 뒤 공개하기를 눌러 주세요.",
        ),
    )

    _DEFAULT_REPLY = (
        "입력하신 내용과 정확히 일치하는 안내를 찾지 못했어요. "
        "챗봇의 [처음으로] 버튼을 눌러 항목을 선택하거나, 질문을 더 구체적으로 입력해 주세요."
    )

    async def reply(
        self,
        message: str,
        history: list[ChatHistoryItem],
    ) -> SupportChatResponse:
        normalized = message.lower()
        best_reply: str | None = None
        best_score = 0

        for keywords, answer in self._RULES:
            for kw in keywords:
                if kw in normalized and len(kw) > best_score:
                    best_score = len(kw)
                    best_reply = answer

        return SupportChatResponse(
            reply=best_reply or self._DEFAULT_REPLY,
            source="fallback",
        )


class InMemoryRateLimiter:
    """단일 프로세스 개발/MVP용 슬라이딩 윈도우 레이트 리미터.
    멀티 워커 운영 환경에서는 Redis 기반으로 교체 권장.
    """

    def __init__(self, max_requests: int = 20, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        bucket = self._hits[key]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.",
            )
        bucket.append(now)

    def reset(self) -> None:
        self._hits.clear()


rate_limiter = InMemoryRateLimiter(max_requests=20, window_seconds=60)
_default_responder = KeywordFallbackResponder()


def get_support_responder() -> SupportResponder:
    return _default_responder


def _extract_client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/chat", response_model=SupportChatResponse)
async def post_support_chat(
    payload: SupportChatRequest,
    request: Request,
    responder: Annotated[SupportResponder, Depends(get_support_responder)],
) -> SupportChatResponse:
    rate_limiter.check(_extract_client_ip(request))
    return await responder.reply(payload.message, payload.history)
