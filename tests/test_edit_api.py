import json

import pytest
from fastapi.testclient import TestClient
from main import app
from packages.local import db, put
from packages.sitespec import A, GenerationTimeout, InvalidOutput
from workers.ai.provider import SETTINGS

control = TestClient(app)
a = "/v1/sites/founder-a/"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")


def post(path, key, body, owner="a"):
    headers = {"Authorization": f"Bearer dev-{owner}", "Idempotency-Key": key}
    return control.post(path, headers=headers, json=body)


def read(job):
    return control.get(
        a + "generations/" + job, headers={"Authorization": "Bearer dev-a"}
    ).json()


@pytest.fixture
def draft():
    return read(
        post(a + "generations", "draft", {"prompt": A["prompt"]}).json()["jobId"]
    )


def edit(draft, key="edit", owner="a", **changes):
    body = {"revision": draft["revision"], "spec": draft["spec"], "request": "짧게"}
    path = a + "generations/" + draft["jobId"] + "/edits"
    return post(path, key, {**body, **changes}, owner)


def publish(job, key):
    body = {k: job[k] for k in ("jobId", "revision", "spec")}
    return post(a + "releases", key, body)


def fake(monkeypatch, result=None, error=None):
    calls = []

    def run(**kwargs):
        calls.append(kwargs)
        if error:
            raise error
        return result or {"spec": kwargs["spec"], "reason": None}

    monkeypatch.setattr("workers.ai.edit.edit", run)
    return calls


def test_edit_is_a_new_job(draft):
    # An edit made with the mouse exists only in the browser until it is sent.
    draft["spec"]["blocks"][2]["text"] = "마우스로 고침"
    first = edit(draft, selected="title")
    assert first.status_code == 202
    done = read(first.json()["jobId"])
    assert done["jobId"] != draft["jobId"]
    # No internal fields, and no reason when everything was done.
    assert set(done) == {"jobId", "status", "spec", "revision"}
    assert [b["text"] for b in done["spec"]["blocks"]] == [
        "짧게",
        "수업 내용 보기",
        "마우스로 고침",
    ]
    assert read(draft["jobId"])["spec"] == A["spec"]


def test_edit_can_rename_the_site(draft, monkeypatch):
    spec = {**draft["spec"], "siteName": "옛 이름"}
    fake(monkeypatch, {"spec": {**spec, "siteName": "새 이름"}, "reason": None})
    made = read(edit(draft, spec=spec).json()["jobId"])
    assert made["spec"]["siteName"] == "새 이름"
    # An edit that leaves the name alone keeps it.
    fake(monkeypatch)
    kept = read(edit(draft, key="keep", spec=spec).json()["jobId"])
    assert kept["spec"]["siteName"] == "옛 이름"


def test_added_block_can_be_published_and_edited_again(draft, monkeypatch):
    added = {"id": "b-1", "type": "text", "text": "추가"}
    page = {**draft["spec"], "blocks": [*draft["spec"]["blocks"], added]}
    calls = fake(monkeypatch, {"spec": page, "reason": "색은 바꿀 수 없어요."})
    done = read(edit(draft).json()["jobId"])
    assert done["reason"] == "색은 바꿀 수 없어요."
    # Publishing it on the source job would be an unexpected edit.
    assert publish({**done, "jobId": draft["jobId"]}, "old").status_code == 422
    assert publish(done, "new").status_code == 202
    published = read(done["jobId"])
    assert published["revision"] == 2
    again = read(edit(published, "again").json()["jobId"])
    assert publish(again, "newer").status_code == 202
    assert [c["prompt"] for c in calls] == [A["prompt"]] * 2


def test_same_key_calls_the_model_once(draft, monkeypatch):
    calls = fake(monkeypatch)
    first = edit(draft)
    assert publish(draft, "publish").status_code == 202
    # A resent request gets its first answer even though the draft moved on.
    assert edit(draft).json() == first.json()
    assert len(calls) == 1
    assert edit(draft, request="다른 요청").status_code == 409
    assert edit({**draft, "jobId": "other"}).status_code == 409


def test_stale_or_unfinished_source(draft, monkeypatch):
    calls = fake(monkeypatch)
    assert edit({**draft, "jobId": "missing"}, "missing").status_code == 404
    other = read(post(a + "generations", "other", {"prompt": "x"}).json()["jobId"])
    assert publish(draft, "publish").status_code == 202
    assert edit(draft, "old revision").status_code == 409
    assert edit(other, "other published").status_code == 409
    failed = post(a + "generations", "failed", {"prompt": "mock:fail"}).json()["jobId"]
    assert edit({**draft, "jobId": failed}, "failed").status_code == 409
    with db() as c:
        running = dict(jobId="run", status="running", startedAt=9e9)
        put(c, "founder-a", "job", "run", running)
    assert edit({**draft, "jobId": "run"}, "running").status_code == 409
    assert calls == []


def test_publish_during_an_edit_makes_the_result_stale(draft, monkeypatch):
    def run(spec, **kwargs):
        assert publish(draft, "meanwhile").status_code == 202
        return {"spec": spec, "reason": None}

    monkeypatch.setattr("workers.ai.edit.edit", run)
    done = read(edit(draft).json()["jobId"])
    assert done["status"] == "succeeded"
    assert publish(done, "late").status_code == 409


def test_owner_and_input(draft, monkeypatch):
    calls = fake(monkeypatch)
    assert edit(draft, owner="b").status_code == 403
    path = "/v1/sites/founder-b/generations/" + draft["jobId"] + "/edits"
    body = {"revision": 1, "spec": draft["spec"], "request": "짧게"}
    assert post(path, "b", body, "b").status_code == 403
    extra = {"id": "mine", "type": "text", "text": "직접 추가"}
    added = {**draft["spec"], "blocks": [*draft["spec"]["blocks"], extra]}
    for changes in (
        {"request": "  "},
        {"request": "가" * 2001},
        {"selected": "missing"},
        {"spec": added},
        {"spec": {**draft["spec"], "blocks": []}},
        {"unknown": 1},
    ):
        assert edit(draft, **changes).status_code == 422, changes
    assert calls == []


@pytest.mark.parametrize(
    "error, code",
    [
        (InvalidOutput("x"), "INVALID_OUTPUT"),
        (GenerationTimeout("x"), "GENERATION_TIMEOUT"),
        (RuntimeError("x"), "GENERATION_FAILED"),
    ],
)
def test_failed_edit_keeps_the_source(draft, monkeypatch, error, code):
    fake(monkeypatch, error=error)
    job = edit(draft).json()["jobId"]
    assert read(job) == {"jobId": job, "status": "failed", "errorCode": code}
    assert publish(draft, "publish").status_code == 202


def test_draft_saved_before_this_api(draft, monkeypatch):
    calls = fake(monkeypatch)
    with db() as c:
        c.execute("DELETE FROM records WHERE kind = 'job-prompt'")
    assert read(edit(draft).json()["jobId"])["status"] == "succeeded"
    assert calls[0]["prompt"] == ""


def test_real_mode_uses_the_page_and_first_request(draft, monkeypatch):
    sent = []

    def send(request, seconds):
        sent.append(json.loads(request.data))
        text = json.dumps(
            {"changes": [{"op": "remove", "id": "details"}], "reason": None}
        )
        content = {"message": {"content": [{"text": text}]}}
        reply = {"stopReason": "end_turn", "output": content}
        return json.dumps(reply).encode()

    monkeypatch.setenv("GRIGO_AI_MODE", "real")
    for name in SETTINGS:
        monkeypatch.setenv(name, "test")
    monkeypatch.setattr("workers.ai.provider.send", send)
    done = read(edit(draft, selected="title").json()["jobId"])
    assert [b["id"] for b in done["spec"]["blocks"]] == ["title", "course"]
    message = json.loads(sent[0]["messages"][0]["content"][0]["text"])
    assert message == {
        "firstRequest": A["prompt"],
        "page": draft["spec"]["blocks"],
        "selected": "title",
        "request": "짧게",
    }
    assert len(sent) == 1


def test_be1_alone_never_calls_the_model(draft, monkeypatch):
    calls = fake(monkeypatch)
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    done = read(edit(draft).json()["jobId"])
    assert done["spec"] == draft["spec"] and done["reason"]
    failed = read(edit(draft, "fail", request="mock:fail").json()["jobId"])
    assert failed["errorCode"] == "GENERATION_FAILED"
    assert calls == []


def test_other_tab_must_confirm_latest_release(draft):
    other = read(edit(draft).json()["jobId"])
    assert publish(other, "other").status_code == 202
    assert publish(draft, "stale").status_code == 409
    assert edit(draft, "stale-edit").status_code == 409
    path = a + "releases"
    latest = control.get(path, headers={"Authorization": "Bearer dev-a"}).json()[0]
    assert latest["jobId"] == other["jobId"]
    assert read(latest["jobId"])["revision"] == 2
    base = latest["releaseId"]
    assert read(draft["jobId"])["conflict"] == {
        "jobId": other["jobId"],
        "releaseId": base,
    }
    assert "conflict" not in read(other["jobId"])
    chosen = {k: draft[k] for k in ("jobId", "revision", "spec")}
    chosen["baseRelease"] = base
    assert edit(draft, "bad-rev", revision=9, baseRelease=base).status_code == 409
    assert post(path, "bad-rev", {**chosen, "revision": 9}).status_code == 409
    changed = json.loads(json.dumps(draft["spec"]))
    changed["blocks"][0]["id"] = "forbidden"
    assert edit(draft, "bad", spec=changed, baseRelease=base).status_code == 422
    assert post(path, "bad", {**chosen, "spec": changed}).status_code == 422
    result = edit(draft, "confirmed", baseRelease=base)
    assert result.status_code == 202
    pending_draft = read(result.json()["jobId"])
    response = post(path, "confirmed", chosen)
    assert response.status_code == 202
    assert post(path, "confirmed", chosen).json() == response.json()
    assert publish(pending_draft, "changed-again").status_code == 409
    newer = read(draft["jobId"])
    assert edit(newer, "late", baseRelease=base).status_code == 409
    assert (
        post(path, "late", {**chosen, "revision": newer["revision"]}).status_code == 409
    )
