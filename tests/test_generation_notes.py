from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from pydantic import create_model

from main import app
from jobs import Done
from packages.generation import NOTES
from packages.local import db, get
from packages.sitespec import A, Strict

NOTE = {"id": "example", "title": "예시 내용을 확인해 주세요", "detail": "실제 안내와 맞는지 확인해 주세요.", "required": True}
BASE = "/v1/sites/founder-a/generations"
LegacyDone = create_model("LegacyDone", __base__=Strict, **{
    name: (field.annotation, deepcopy(field)) for name, field in Done.model_fields.items()
    if name != "notes"
})


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.setenv("GRIGO_AI_MODE", "real")
    return TestClient(app, headers={"Authorization": "Bearer dev-a", "Idempotency-Key": "notes"})


@pytest.mark.parametrize("notices", [None, [], [NOTE]])
@pytest.mark.parametrize("asked", [False, True])
def test_generation_notes_are_saved_outside_the_spec(client, monkeypatch, notices, asked):
    page = deepcopy(A["spec"])
    output = {**page, **({"notes": notices} if notices is not None else {})}
    monkeypatch.setattr("workers.ai.provider.generate", lambda *a, **k: output)
    job = client.post(BASE, json={"prompt": "새 사이트", "asked": asked}).json()
    result = client.get(BASE + "/" + job["jobId"]).json()
    assert result["status"] == "succeeded"
    assert result["spec"] == page
    assert result.get("notes", []) == (notices or [])
    assert ("questions" in result) == (not asked)
    assert client.post(BASE, json={"prompt": "새 사이트", "asked": asked}).json()["jobId"] == job["jobId"]
    with db() as c:
        saved = get(c, "founder-a", "job", job["jobId"])
        assert "notes" not in saved
        meta = get(c, "founder-a", "job-meta", job["jobId"])
        assert meta.get("notes", []) == (notices or [])
        assert meta["type"] == "generate" and meta["createdAt"] > 0
        saved.pop("baseRelease", None)
        assert LegacyDone.model_validate(saved).status == "succeeded"
        assert get(c, "founder-a", "draft", "current")["spec"] == page
    assert "notes" not in client.get("/v1/sites/founder-a/draft").json()["spec"]

    monkeypatch.setattr("workers.ai.edit.edit", lambda **k: {"spec": page, "reason": None})
    changed = client.post(BASE + "/" + job["jobId"] + "/edits", json={
        "spec": page, "revision": result["revision"], "request": "문구를 고쳐 주세요",
    }, headers={"Idempotency-Key": "edit"}).json()
    changed = client.get(BASE + "/" + changed["jobId"]).json()
    assert changed["status"] == "succeeded"
    assert "notes" not in changed and "questions" not in changed


@pytest.mark.parametrize("bad", [
    None, [NOTE] * 2, [NOTE] * 6, [{**NOTE, "title": "<script>"}],
    [{**NOTE, "detail": "x" * 501}], [{**NOTE, "required": "true"}],
    [{**NOTE, "id": "not valid"}], [{**NOTE, "extra": "hidden"}],
])
def test_invalid_notes_do_not_discard_a_valid_page(client, monkeypatch, bad):
    monkeypatch.setattr("workers.ai.provider.generate", lambda *a, **k: {**A["spec"], "notes": bad})
    job = client.post(BASE, json={"prompt": "새 사이트"}).json()
    result = client.get(BASE + "/" + job["jobId"]).json()
    assert result["status"] == "succeeded" and "notes" not in result
    assert client.get("/v1/sites/founder-a/draft").json()["spec"] == A["spec"]


def test_note_ids_are_unique():
    assert NOTES.validate_python([NOTE])[0].id == NOTE["id"]


def test_cancelled_generation_cannot_save_late_notes(client, monkeypatch):
    def generate(*args, **kwargs):
        with db() as c:
            [(job,)] = c.execute("SELECT id FROM records WHERE kind='job'").fetchall()
        assert client.post(BASE + "/" + job + "/cancel").json()["errorCode"] == "CANCELLED"
        return {**A["spec"], "notes": [NOTE]}

    monkeypatch.setattr("workers.ai.provider.generate", generate)
    job = client.post(BASE, json={"prompt": "새 사이트"}).json()
    assert client.get(BASE + "/" + job["jobId"]).json()["errorCode"] == "CANCELLED"
    with db() as c:
        assert "notes" not in get(c, "founder-a", "job-meta", job["jobId"])
