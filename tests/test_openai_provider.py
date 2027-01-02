import json
import logging
import sys
from types import ModuleType
from unittest.mock import Mock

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
    assert first["max_output_tokens"] == 8192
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
        first("rules", ["hello"], 2, {})
        second("rules", ["hello"], 2, {})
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


@pytest.fixture
def model_send(openai_env, monkeypatch, caplog):
    monkeypatch.delenv("GRIGO_OPENAI_SECRET_ARN", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "PRIVATE_KEY")
    caplog.set_level(logging.WARNING, logger=provider.log.name)
    send = Mock(return_value=openai_reply("PRIVATE_OUTPUT"))
    monkeypatch.setattr(provider, "send", send)
    return send


@pytest.fixture
def secret_client(monkeypatch):
    client = Mock()
    config = ModuleType("botocore.config")
    config.Config = Mock()
    core = ModuleType("botocore")
    core.config = config
    boto3 = ModuleType("boto3")
    boto3.client = Mock(return_value=client)
    for module in (boto3, core, config):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv("GRIGO_OPENAI_SECRET_ARN", "arn:example:PRIVATE_SECRET")
    provider.openai_secret.cache_clear()
    try:
        yield client
    finally:
        provider.openai_secret.cache_clear()


def check_failure(caplog, send, warning, expected=RuntimeError, calls=0):
    with pytest.raises(RuntimeError) as failure:
        provider.generate("PRIVATE_PROMPT")
    assert type(failure.value) is expected
    assert send.call_count == calls
    assert "PRIVATE_" not in caplog.text
    assert "PRIVATE_" not in str(failure.value)
    assert "PRIVATE_" not in str(failure.value.__cause__)
    assert [r.getMessage() for r in caplog.records
            if r.name == provider.log.name and r.levelno == logging.WARNING] == [warning]


# O1·O6 누락된 설정 이름만 경고하고 모델을 호출하지 않는다.
@pytest.mark.parametrize("missing", [
    "OPENAI_API_KEY", "GRIGO_AI_MODEL", "OPENAI_API_KEY, GRIGO_AI_MODEL",
])
def test_openai_missing_settings(model_send, monkeypatch, caplog, missing):
    if "OPENAI_API_KEY" in missing:
        monkeypatch.delenv("OPENAI_API_KEY")
    if "GRIGO_AI_MODEL" in missing:
        monkeypatch.setenv("GRIGO_AI_MODEL", "")
    check_failure(caplog, model_send, f"provider not configured: {missing}")


# O2·O6 비밀 조회 실패 시 오류 종류만 남기고 환경 키로 우회하지 않는다.
@pytest.mark.parametrize("kind", ["AccessDeniedException", "ValueError", "KeyError"])
def test_openai_secret_error(model_send, secret_client, caplog, kind):
    lookup = secret_client.get_secret_value
    if kind == "KeyError":
        lookup.return_value = {"SecretString": json.dumps({"other": "PRIVATE_VALUE"})}
    else:
        error = ValueError("PRIVATE_EXCEPTION")
        if kind == "AccessDeniedException":
            error.response = {"Error": {"Code": "AccessDeniedException PRIVATE_CODE",
                                        "Message": "PRIVATE_AWS"}}
        lookup.side_effect = error
    check_failure(caplog, model_send, f"provider not configured: GRIGO_OPENAI_SECRET_ARN {kind}")
    lookup.assert_called_once()


# O3·O6 실패와 미완료를 구분하고 민감한 접미사를 제거한다.
@pytest.mark.parametrize("status,code,reason", [
    ("failed", "server_error", None),
    ("incomplete", None, "max_output_tokens"),
    ("incomplete", None, "content_filter"),
    ("failed PRIVATE_STATUS", "server_error", "limit PRIVATE_REASON"),
])
def test_openai_response_error(model_send, caplog, status, code, reason):
    reply = json.loads(openai_reply("PRIVATE_OUTPUT", status))
    reply["error"] = {"code": f"{code} PRIVATE_CODE", "message": "PRIVATE_ERROR"} if code else None
    reply["incomplete_details"] = {"reason": reason}
    if "PRIVATE_" in status:
        reply["usage"] = {"input_tokens": "12 PRIVATE_INPUT", "output_tokens": "6 PRIVATE_COUNT"}
    model_send.return_value = json.dumps(reply).encode()
    warning = (f"provider response {status.split()[0]}: code={code or 'unknown'} "
               f"reason={(reason or 'unknown').split()[0]} tokens input=12 output=6")
    expected = InvalidOutput if status == "incomplete" else provider.ProviderCallFailed
    check_failure(caplog, model_send, warning, expected, 1)


# O7 세부 정보가 빠지거나 null이어도 상태별 예외와 호출 횟수를 유지한다.
@pytest.mark.parametrize("status,expected", [("failed", provider.ProviderCallFailed), ("incomplete", InvalidOutput)])
@pytest.mark.parametrize("details", [{}, {"usage": None, "error": None, "incomplete_details": None}])
def test_openai_missing_details(model_send, caplog, status, expected, details):
    reply = json.loads(openai_reply("PRIVATE_OUTPUT", status))
    del reply["usage"]
    model_send.return_value = json.dumps({**reply, **details}).encode()
    warning = (f"provider response {status}: code=unknown reason=unknown "
               "tokens input=unknown output=unknown")
    check_failure(caplog, model_send, warning, expected, 1)


@pytest.fixture
def flower_page():
    return {"schemaVersion": 1, "pageType": "landing",
            "blocks": [{"id": "title", "type": "heading", "text": "꽃집"}]}


def split_reply(answer):
    text = json.dumps(answer, ensure_ascii=False)
    reply = json.loads(openai_reply(text[:10]))
    reply["output"][-1]["content"].append({"type": "output_text", "text": text[10:]})
    return json.dumps(reply).encode()


# O4 마지막 메시지만 읽고 그 안의 텍스트 조각을 순서대로 합친다.
@pytest.mark.parametrize("intro", [True, False])
def test_openai_last_message(model_send, flower_page, intro):
    if intro:
        reply = json.loads(openai_reply(json.dumps(flower_page)))
        reply["output"].insert(1, json.loads(openai_reply("안내"))["output"][-1])
        model_send.return_value = json.dumps(reply).encode()
    else:
        model_send.return_value = split_reply(flower_page)
    assert provider.generate("꽃집") == flower_page
    model_send.assert_called_once()


# O5 메시지나 텍스트가 없거나 JSON이 아니면 한 번만 다시 요청한다.
@pytest.mark.parametrize("output", [
    [], [{"type": "message", "content": []}], json.loads(openai_reply("not json"))["output"],
])
@pytest.mark.parametrize("recover", [True, False])
def test_openai_empty_retry(model_send, flower_page, output, recover):
    bad = json.dumps({"status": "completed", "output": output}).encode()
    model_send.side_effect = [bad, openai_reply(json.dumps(flower_page)) if recover else bad]
    if recover:
        assert provider.generate("꽃집") == flower_page
    else:
        with pytest.raises(InvalidOutput):
            provider.generate("꽃집")
    assert model_send.call_count == 2


# O8 채팅 수정도 나뉜 텍스트를 합쳐 적용한다.
def test_openai_split_edit(model_send, flower_page):
    model_send.return_value = split_reply({
        "changes": [{"op": "text", "id": "title", "text": "봄꽃"}], "reason": None,
    })
    result = edit.edit(flower_page, "제목을 봄꽃으로 바꿔줘")
    assert result["spec"]["blocks"][0]["text"] == "봄꽃"
    model_send.assert_called_once()


# 거절되거나 끊긴 답도 토큰이 남고, OpenAI의 입력에는 캐시가 이미 들어 있다.
@pytest.mark.parametrize("status,part,result", [
    ("completed", None, "ok"),
    ("completed", {"type": "refusal", "refusal": "PRIVATE_REFUSAL"}, "refused"),
    ("completed", {"type": "output_text"}, "invalid"),
    ("incomplete", None, "incomplete"),
    ("failed", None, "error"),
])
def test_openai_token_log(model_send, flower_page, caplog, status, part, result):
    caplog.set_level(logging.INFO, logger=provider.log.name)
    reply = json.loads(openai_reply(json.dumps(flower_page), status))
    reply["usage"] = {"input_tokens": 2000, "output_tokens": 30,
                      "input_tokens_details": {"cached_tokens": 1024, "cache_write_tokens": 900}}
    if part:
        reply["output"][-1]["content"] = [part]
    model_send.return_value = json.dumps(reply).encode()
    if result == "ok":
        provider.generate("PRIVATE_PROMPT")
    else:
        with pytest.raises(RuntimeError):
            provider.generate("PRIVATE_PROMPT")
    [line] = [r.getMessage() for r in caplog.records if r.getMessage().startswith("tokens call=")]
    assert (f" kind=generate try=1 model=gpt-6.1-terra result={result} "
            "input=2000 cached=1024 cache_write=900 output=30 latency_ms=") in line
    assert " usage_status=confirmed" in line
    assert "PRIVATE_" not in caplog.text and "꽃집" not in caplog.text


def test_openai_inconsistent_cache_is_partial(model_send, flower_page, caplog):
    caplog.set_level(logging.INFO, logger=provider.log.name)
    reply = json.loads(openai_reply(json.dumps(flower_page)))
    reply["usage"]["input_tokens_details"] = {"cached_tokens": 13}
    model_send.return_value = json.dumps(reply).encode()
    assert provider.generate("꽃집") == flower_page
    [line] = [r.getMessage() for r in caplog.records if r.getMessage().startswith("tokens call=")]
    assert " input=12 cached=unknown cache_write=unknown output=6 " in line
    assert " usage_status=partial" in line
