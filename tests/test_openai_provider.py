import json

import pytest

from packages.sitespec import InvalidOutput
from workers.ai import edit, provider


@pytest.fixture
def openai_env(monkeypatch):
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setenv("GRIGO_AI_MODEL", "gpt-6.1-terra")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-key")


def openai_reply(text, status="completed"):
    return json.dumps({
        "status": status,
        "output": [
            {"type": "reasoning", "summary": []},
            {"type": "message", "content": [{"type": "output_text", "text": text}]},
        ],
        "usage": {"input_tokens": 12, "output_tokens": 6},
    }).encode()


def test_openai_generation_and_retry(openai_env, monkeypatch):
    page = {"schemaVersion": 1, "pageType": "landing",
            "blocks": [{"id": "title", "type": "heading", "text": "꽃집"}]}
    replies = [openai_reply("not json"), openai_reply(json.dumps(page, ensure_ascii=False))]
    requests = []

    def fake(request, seconds):
        requests.append((request, seconds))
        return replies.pop(0)

    monkeypatch.setattr(provider, "send", fake)
    assert provider.generate("꽃집") == page
    assert len(requests) == 2
    first = json.loads(requests[0][0].data)
    second = json.loads(requests[1][0].data)
    assert requests[0][0].full_url == "https://api.openai.com/v1/responses"
    assert first["model"] == "gpt-6.1-terra"
    assert first["store"] is False
    assert first["max_output_tokens"] == 4096
    assert "이전 응답" in second["input"]
    assert "synthetic-key" not in json.dumps(first)


def test_openai_edit_uses_existing_validation(openai_env, monkeypatch):
    page = {"schemaVersion": 1, "pageType": "landing",
            "blocks": [{"id": "title", "type": "heading", "text": "꽃집"}]}
    answer = json.dumps({"changes": [{"op": "text", "id": "title", "text": "봄꽃"}],
                         "reason": None}, ensure_ascii=False)
    monkeypatch.setattr(provider, "send", lambda request, seconds: openai_reply(answer))
    result = edit.edit(page, "제목을 봄꽃으로 바꿔줘")
    assert result["spec"]["blocks"][0]["text"] == "봄꽃"


@pytest.mark.parametrize("reply", [
    openai_reply("{}", "incomplete"),
    json.dumps({"status": "completed", "output": [{"type": "message", "content": [
        {"type": "refusal", "refusal": "private"}]}]}).encode(),
])
def test_incomplete_and_refusal_do_not_repeat_calls(openai_env, monkeypatch, reply):
    calls = []

    def fake(request, seconds):
        calls.append(request)
        return reply

    monkeypatch.setattr(provider, "send", fake)
    with pytest.raises(InvalidOutput):
        provider.generate("꽃집")
    assert len(calls) == 1


def test_missing_key_fails_without_call(openai_env, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.setattr(provider, "send", lambda *args: pytest.fail("unexpected request"))
    with pytest.raises(RuntimeError, match="provider not configured"):
        provider.generate("꽃집")


def test_secrets_manager_key_used_and_cached(openai_env, monkeypatch):
    import boto3

    calls = []
    class Client:
        def get_secret_value(self, **kwargs):
            calls.append(kwargs)
            return {"SecretString": json.dumps({"OPENAI_API_KEY": "secret-test-value"})}
    monkeypatch.setattr(boto3, "client", lambda *args, **kwargs: Client())
    monkeypatch.setenv("GRIGO_OPENAI_SECRET_ARN", "arn:example")
    monkeypatch.setenv("AWS_REGION", "ap-northeast-2")
    provider.openai_secret.cache_clear()
    try:
        first = provider.openai()
        second = provider.openai()
        requests = []
        monkeypatch.setattr(provider, "send", lambda request, seconds:
                            requests.append(request) or openai_reply("{}"))
        first("rules", ["hello"], 2)
        second("rules", ["hello"], 2)
        assert calls == [{"SecretId": "arn:example"}]
        assert all(req.get_header("Authorization") == "Bearer secret-test-value" for req in requests)
    finally:
        provider.openai_secret.cache_clear()


def test_secret_failure_never_falls_back_or_leaks(openai_env, monkeypatch):
    import boto3

    class Client:
        def get_secret_value(self, **kwargs):
            raise RuntimeError("sensitive-error")
    monkeypatch.setattr(boto3, "client", lambda *args, **kwargs: Client())
    monkeypatch.setenv("GRIGO_OPENAI_SECRET_ARN", "arn:example")
    provider.openai_secret.cache_clear()
    with pytest.raises(RuntimeError, match="unable to load OpenAI secret") as failure:
        provider.openai()
    assert "sensitive-error" not in str(failure.value)
    assert failure.value.__cause__ is None
