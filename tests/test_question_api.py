import pytest
from fastapi.testclient import TestClient
from main import app
from packages.sitespec import A, InvalidOutput

control = TestClient(app)
SITE = "/v1/sites/founder-a/"
TOLD = "서울 공방에서 매주 토요일에 여는 꽃다발, 꽃바구니, 화환 수업. 5만 원. 후기는 넣지 마."


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    monkeypatch.delenv("GRIGO_ROLE", raising=False)
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT", raising=False)
    monkeypatch.setattr("workers.ai.provider.generate", lambda *_, **__: A["spec"])


def post(path, key, body):
    headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": key}
    return control.post(SITE + path, headers=headers, json=body)


def read(created):
    assert created.status_code == 202
    path = SITE + "generations/" + created.json()["jobId"]
    return control.get(path, headers={"Authorization": "Bearer dev-a"}).json()


def generate(prompt=A["prompt"]):
    return read(post("generations", "new", {"prompt": prompt}))


@pytest.mark.parametrize("mode", ["real", "cli", "openai"])
def test_new_page_asks_what_is_missing(monkeypatch, mode):
    monkeypatch.setenv("GRIGO_AI_MODE", mode)
    job = generate()
    assert job["status"] == "succeeded"
    assert [q["id"] for q in job["questions"]] == ["content", "place", "price"]
    for question in job["questions"]:
        assert set(question) == {"id", "label", "text", "example", "type"}


def test_nothing_missing_adds_nothing():
    assert set(generate(TOLD)) == {"jobId", "status", "spec", "revision"}


def test_mock_mode_does_not_ask(monkeypatch):
    # 모의 모드의 페이지는 요청과 상관없는 예시다.
    monkeypatch.setenv("GRIGO_AI_MODE", "mock")
    assert set(generate()) == {"jobId", "status", "spec", "revision"}


def test_failed_job_does_not_ask(monkeypatch):
    def broken(*_, **__):
        raise InvalidOutput("test")

    monkeypatch.setattr("workers.ai.provider.generate", broken)
    assert set(generate()) == {"jobId", "status", "errorCode"}


def test_answers_go_through_edit_and_publish(monkeypatch):
    calls = []

    def answered(**kwargs):
        calls.append(kwargs)
        return {"spec": kwargs["spec"], "reason": None}

    monkeypatch.setattr("workers.ai.edit.edit", answered)
    job = generate()
    request = "아래 답한 내용을 페이지에 넣어줘.\n- 장소: 성수동 2층 작업실"
    body = {"revision": job["revision"], "spec": job["spec"], "request": request}
    edited = read(post(f"generations/{job['jobId']}/edits", "answer", body))
    assert edited["status"] == "succeeded" and "questions" not in edited
    assert calls[0]["request"] == request and calls[0]["prompt"] == A["prompt"]
    # 답하지 않고 처음 만든 페이지를 그대로 공개할 수도 있다.
    draft = {k: job[k] for k in ("jobId", "revision", "spec")}
    assert post("releases", "publish", draft).status_code == 202
