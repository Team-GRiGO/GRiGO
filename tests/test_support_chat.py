import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from support_chat import (
    SupportChatResponse,
    get_support_responder,
    rate_limiter,
    router,
)


def create_test_app() -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    return app


@pytest.fixture(autouse=True)
def clear_rate_limiter():
    rate_limiter.reset()
    yield
    rate_limiter.reset()


def test_support_chat_fallback_keyword_match():
    app = create_test_app()
    client = TestClient(app)

    res = client.post(
        "/v1/support/chat",
        json={"message": "공개 내리기 어떻게 하나요?", "history": []},
    )

    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "fallback"
    assert "관리 화면" in body["reply"]


def test_support_chat_rejects_blank_message():
    app = create_test_app()
    client = TestClient(app)

    res = client.post(
        "/v1/support/chat",
        json={"message": "   ", "history": []},
    )

    assert res.status_code == 422


def test_support_chat_supports_custom_llm_responder_override():
    class FakeLLMResponder:
        async def reply(self, message, history):
            return SupportChatResponse(
                reply=f"LLM 응답: {message}",
                source="llm",
            )

    app = create_test_app()
    app.dependency_overrides[get_support_responder] = lambda: FakeLLMResponder()
    client = TestClient(app)

    res = client.post(
        "/v1/support/chat",
        json={
            "message": "커스텀 질문",
            "history": [{"role": "bot", "text": "안녕하세요"}],
        },
    )

    assert res.status_code == 200
    assert res.json() == {"reply": "LLM 응답: 커스텀 질문", "source": "llm"}


def test_support_chat_rate_limit():
    app = create_test_app()
    client = TestClient(app)

    original_limit = rate_limiter.max_requests
    rate_limiter.max_requests = 2
    try:
        assert (
            client.post("/v1/support/chat", json={"message": "문의 1"}).status_code
            == 200
        )
        assert (
            client.post("/v1/support/chat", json={"message": "문의 2"}).status_code
            == 200
        )
        res = client.post("/v1/support/chat", json={"message": "문의 3"})
        assert res.status_code == 429
    finally:
        rate_limiter.max_requests = original_limit
