import pytest
from fastapi.testclient import TestClient
import jobs
from main import app
from packages.sitespec import A, InvalidOutput, NotPageRequest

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


FIRST = [
    dict(id="q1", label="대상", text="누구에게 강의하나요?", options=["직장인"], type="text")
]


@pytest.fixture
def model(monkeypatch):
    """The model's questions, and what it was asked."""
    calls, answers = [], [FIRST]

    def ask_first(prompt):
        calls.append(prompt)
        if isinstance(answers[-1], Exception):
            raise answers[-1]
        return answers[-1]

    monkeypatch.setattr("workers.ai.questions.ask_first", ask_first)
    return calls, answers


def test_questions_before_page(monkeypatch, model):
    calls, _ = model
    reply = post("questions", "ask", {"prompt": "원데이 클래스"})
    assert reply.status_code == 200 and reply.json() == {"questions": FIRST}
    assert calls == ["원데이 클래스"]
    # 모의 모드의 페이지는 정해진 예시라 묻지 않고 모델도 부르지 않는다.
    monkeypatch.setenv("GRIGO_AI_MODE", "mock")
    assert post("questions", "ask", {"prompt": "꽃집"}).json() == {"questions": []}
    assert len(calls) == 1


def test_asked_page_does_not_ask_again():
    # 만들기 전에 물었으면 만든 뒤에 같은 것을 또 묻지 않는다.
    body = {"prompt": A["prompt"], "asked": True}
    assert set(read(post("generations", "asked", body))) == {"jobId", "status", "spec", "revision"}
    assert "questions" in generate()


def test_first_questions_failures(model):
    _, answers = model
    answers.append(NotPageRequest("test"))
    reply = post("questions", "ask", {"prompt": "안녕"})
    assert reply.json() == {"questions": [], "errorCode": "NOT_PAGE_REQUEST"}
    answers.append(RuntimeError("비밀 요청"))
    reply = post("questions", "ask", {"prompt": "꽃집"})
    assert reply.status_code == 502 and "비밀" not in reply.text
    # 실패해도 자리가 남아 있지 않다.
    answers.append(FIRST)
    assert post("questions", "ask", {"prompt": "꽃집"}).status_code == 200


def test_first_questions_limits(monkeypatch, model):
    calls, _ = model
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    assert post("questions", "ask", {"prompt": "꽃집"}).status_code == 200
    assert post("questions", "ask", {"prompt": "꽃집"}).status_code == 429
    # 질문은 따로 세어 페이지를 만들 횟수를 쓰지 않는다.
    assert generate()["status"] == "succeeded"
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT")
    monkeypatch.setattr("jobs.ASKING", ["founder-a", "founder-a"])
    assert post("questions", "ask", {"prompt": "꽃집"}).status_code == 429
    assert len(calls) == 1


def test_first_questions_owner(model):
    calls, _ = model
    headers = {"Authorization": "Bearer dev-b", "Idempotency-Key": "ask"}
    reply = control.post(SITE + "questions", headers=headers, json={"prompt": "꽃집"})
    assert reply.status_code == 403 and not calls


def test_first_questions_leave_threads_for_public_pages(monkeypatch, model):
    calls, _ = model
    # 다른 사이트들의 질문만으로 서비스 전체 자리가 찼다.
    others = [f"founder-{i}" for i in range(jobs.QUESTIONS)]
    monkeypatch.setattr(jobs, "ASKING", others)
    assert post("questions", "ask", {"prompt": "꽃집"}).status_code == 429 and not calls
    others.pop()
    assert post("questions", "ask", {"prompt": "꽃집"}).status_code == 200
    assert len(others) == jobs.QUESTIONS - 1
