from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from main import app
from packages.local import db, put
from packages.sitespec import PAGE, A

control = TestClient(app)
a = "/v1/sites/founder-a/"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")


def post(path, body, key="k", owner="a"):
    headers = {"Authorization": f"Bearer dev-{owner}", "Idempotency-Key": key}
    return control.post(path, headers=headers, json=body)


def load(owner="a", path=a):
    return control.get(path + "draft", headers={"Authorization": f"Bearer dev-{owner}"})


def make(key="first", prompt=A["prompt"]):
    return post(a + "generations", {"prompt": prompt}, key).json()["jobId"]


def reworded(draft, text):
    blocks = [dict(b) for b in draft["spec"]["blocks"]]
    blocks[0]["text"] = text
    return {**draft["spec"], "blocks": blocks}


def save(draft, **changes):
    body = {k: draft[k] for k in ("jobId", "revision", "spec", "version")}
    return post(a + "draft", {**body, **changes})


def publish(draft, key="publish"):
    body = {k: draft[k] for k in ("jobId", "revision", "spec")}
    assert post(a + "releases", body, key).status_code == 202


def current_release():
    headers = {"Authorization": "Bearer dev-a"}
    return control.get(a + "releases", headers=headers).json()[0]["releaseId"]


def test_save_after_choosing_own_draft_requires_current_release():
    from packages.local import get

    make()
    mine = load().json()
    make("other")
    publish(load().json())
    base = current_release()
    mine["version"] = load().json()["version"]
    assert save(mine).status_code == 409
    assert save(mine, baseRelease="stale").status_code == 409
    saved = save(mine, baseRelease=base)
    assert saved.status_code == 200
    assert saved.json()["jobId"] == mine["jobId"]
    assert saved.json()["baseRelease"] == base
    restored = load().json()
    assert restored == saved.json()
    with db() as c:
        stored = get(c, "founder-a", "draft", "current")
        assert set(stored) == {"jobId", "spec", "version", "savedAt"}
    edited = save(restored, baseRelease=restored["baseRelease"], spec=reworded(restored, "다시 편집"))
    assert edited.status_code == 200
    body = {k: edited.json()[k] for k in ("jobId", "revision", "spec", "baseRelease")}
    assert post(a + "releases", body, "republish").status_code == 202
    # Publishing advances this job's revision and makes its previous override obsolete.
    after = load().json()
    assert "baseRelease" not in after
    assert save(after, spec=reworded(after, "공개 후 편집")).status_code == 200


def test_only_a_confirmed_change_of_base_advances_the_same_draft():
    make()
    mine = load().json()
    make("other")
    other = load().json()
    publish(other)
    mine["version"] = other["version"]
    first = current_release()
    chosen = save(mine, baseRelease=first).json()
    publish({**other, "revision": 2, "spec": reworded(other, "새 공개본")}, "second")
    latest = current_release()
    assert latest != first
    assert save(chosen, baseRelease=first).status_code == 409
    old = {k: chosen[k] for k in ("jobId", "revision", "spec", "baseRelease")}
    assert post(a + "releases", old, "stale").status_code == 409
    job_id = old.pop("jobId")
    assert post(a + f"generations/{job_id}/edits", {**old, "request": "짧게"}, "stale-edit").status_code == 409
    assert load().json() == chosen
    confirmed = save(chosen, baseRelease=latest).json()
    assert confirmed["version"] == chosen["version"] + 1
    assert save(chosen, baseRelease=latest).json() == confirmed
    assert save(chosen, baseRelease=latest, spec=reworded(chosen, "옛 탭")).status_code == 409
    assert load().json() == confirmed


def test_restored_choice_can_start_an_edit_but_does_not_transfer_to_new_job():
    make()
    mine = load().json()
    make("other")
    publish(load().json())
    mine["version"] = load().json()["version"]
    assert save(mine, baseRelease=current_release()).status_code == 200
    draft = load().json()
    edit = {k: draft[k] for k in ("revision", "spec", "baseRelease")}
    response = post(a + f"generations/{draft['jobId']}/edits", {**edit, "request": "짧게"}, "edit")
    assert response.status_code == 202
    result = load().json()
    assert result["jobId"] == response.json()["jobId"]
    assert "baseRelease" not in result
    publish(result, "edited")


def test_generated_page_is_the_first_draft():
    assert load().status_code == 404
    job = make()
    draft = load().json()
    assert datetime.fromisoformat(draft.pop("savedAt")).utcoffset() is not None
    assert draft == {"jobId": job, "revision": 1, "spec": A["spec"], "version": 1}


@pytest.mark.parametrize("kind", ["edit", "generation"])
def test_stale_ai_request_preserves_other_tab_without_consuming_quota(monkeypatch, kind):
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "2")
    make()
    old = load().json()
    saved = save(old, spec=reworded(old, "다른 탭의 저장")).json()
    calls = []

    def run(*args, **kwargs):
        calls.append(args)
        return {"spec": A["spec"], "reason": None} if kind == "edit" else A["spec"]

    monkeypatch.setattr("workers.ai.edit.edit" if kind == "edit" else "workers.ai.provider.generate", run)
    path = a + (f"generations/{old['jobId']}/edits" if kind == "edit" else "generations")
    body = ({"spec": old["spec"], "revision": old["revision"], "request": "짧게"}
            if kind == "edit" else {"prompt": "새 사이트"})
    with db() as c:
        before = c.execute("SELECT * FROM records ORDER BY site,kind,id").fetchall()
    response = post(path, {**body, "version": old["version"]}, "stale")
    assert response.status_code == 409 and response.json()["detail"] == "draft changed elsewhere"
    assert load().json() == saved and calls == []
    with db() as c:
        assert c.execute("SELECT * FROM records ORDER BY site,kind,id").fetchall() == before
    # A rejected request left no key, slot, usage charge or job behind.
    assert post(path, {**body, "version": saved["version"]}, "stale").status_code == 202
    assert len(calls) == 1


@pytest.mark.parametrize("other_job", [False, True])
def test_publication_conflict_precedes_stale_edit_version_without_side_effects(monkeypatch, other_job):
    make()
    mine = load().json()
    if other_job:
        make("other-tab")
    other = load().json()
    saved = save(other, spec=reworded(other, "다른 창이 저장하고 공개한 내용")).json()
    publish(saved)
    calls = []

    def run(*args, **kwargs):
        calls.append(kwargs)
        return {"spec": A["spec"], "reason": None}

    monkeypatch.setattr("workers.ai.edit.edit", run)
    body = {
        "revision": mine["revision"], "spec": mine["spec"],
        "request": "짧게", "version": mine["version"],
    }
    before_draft = load().json()
    assert before_draft["version"] > mine["version"]
    with db() as c:
        before = c.execute("SELECT * FROM records ORDER BY site,kind,id").fetchall()
    response = post(a + f"generations/{mine['jobId']}/edits", body, "stale-published")
    assert response.status_code == 409
    assert response.json()["detail"] == "invalid job or revision"
    assert calls == []
    assert load().json() == before_draft
    with db() as c:
        assert c.execute("SELECT * FROM records ORDER BY site,kind,id").fetchall() == before



@pytest.mark.parametrize("kind", ["edit", "generation"])
def test_accepted_ai_retry_returns_original_job_despite_newer_draft(kind):
    make()
    old = load().json()
    path = a + (f"generations/{old['jobId']}/edits" if kind == "edit" else "generations")
    body = ({"spec": old["spec"], "revision": old["revision"], "request": "짧게"}
            if kind == "edit" else {"prompt": "새 사이트"})
    body["version"] = old["version"]
    response = post(path, body, "accepted")
    assert response.status_code == 202
    current = load().json()
    saved = save(current, spec=reworded(current, "접수 뒤 다른 탭 저장")).json()
    replay = post(path, body, "accepted")
    assert replay.status_code == 202 and replay.json() == response.json()
    assert load().json() == saved
    assert post(path, body, "new-key").status_code == 409


@pytest.mark.parametrize("kind", ["edit", "generation"])
def test_legacy_ai_requests_and_explicit_null_keep_old_idempotency_digest(kind):
    import hashlib
    import json

    make()
    old = load().json()
    path = a + (f"generations/{old['jobId']}/edits" if kind == "edit" else "generations")
    body = ({"spec": old["spec"], "revision": old["revision"], "request": "짧게"}
            if kind == "edit" else {"prompt": "새 사이트"})
    digest_body = {"jobId": old["jobId"], **body, "selected": None} if kind == "edit" else body
    if kind == "edit":
        digest_body["spec"] = PAGE.validate_python(old["spec"]).model_dump()
    digest = hashlib.sha256(json.dumps(digest_body, sort_keys=True).encode()).hexdigest()
    original = {"jobId": "legacy-job", "status": "running"}
    with db() as c:
        put(c, "founder-a", "job-key", "legacy", {"digest": digest, "result": original})
    for supplied in ({}, {"version": None}):
        replay = post(path, {**body, **supplied}, "legacy")
        assert replay.status_code == 202 and replay.json() == original
    # Omitting the guard also preserves the previous acceptance behavior.
    assert post(path, body, "legacy-new").status_code == 202


def test_first_generation_accepts_zero_and_rejects_negative_versions():
    assert post(a + "generations", {"prompt": "첫 사이트", "version": 0}).status_code == 202
    assert post(a + "generations", {"prompt": "다음 사이트", "version": -1}, "negative").status_code == 422


def test_saved_edit_survives_a_reload():
    make()
    page = reworded(load().json(), "고친 제목")
    saved = save(load().json(), spec=page)
    assert saved.status_code == 200
    assert saved.json()["version"] == 2
    assert load().json() == saved.json()
    assert load().json()["spec"] == page


def test_another_tab_cannot_overwrite():
    make()
    old = load().json()
    first = save(old, spec=reworded(old, "탭 1")).json()
    assert save(old, spec=reworded(old, "탭 2")).status_code == 409
    # A resent request whose answer was lost is not a conflict.
    assert save(old, spec=reworded(old, "탭 1")).json() == first
    assert load().json() == first


def test_only_one_of_simultaneous_saves_wins():
    make()
    old = load().json()
    with ThreadPoolExecutor(4) as pool:
        codes = list(
            pool.map(lambda n: save(old, spec=reworded(old, f"탭 {n}")).status_code, range(4))
        )
    assert sorted(codes) == [200, 409, 409, 409]
    assert load().json()["version"] == 2


def test_new_result_replaces_the_draft_and_a_failure_keeps_it():
    make()
    old = load().json()
    post(a + f"generations/{old['jobId']}/edits",
         {"revision": 1, "spec": old["spec"], "request": "짧게"}, "edit")
    edited = load().json()
    assert edited["jobId"] != old["jobId"]
    assert edited["version"] == 2
    # An autosave that was on its way must not undo the result.
    assert save(old, spec=reworded(old, "늦은 저장")).status_code == 409
    make("failed", "mock:fail")
    assert load().json() == edited


def test_published_draft_can_be_saved_with_the_new_revision():
    make()
    make("second")
    draft = load().json()
    with db() as c:
        other = c.execute(
            "SELECT id FROM records WHERE kind='job' AND id<>?", (draft["jobId"],)
        ).fetchone()[0]
    publish(draft)
    after = load().json()
    assert after == {**draft, "revision": 2}
    page = reworded(draft, "공개 뒤 수정")
    assert save(draft, spec=page).status_code == 409
    assert save(after, jobId=other, revision=1).status_code == 409
    assert save(after, spec=page).json()["version"] == 3


def test_publish_during_a_job_keeps_the_draft(monkeypatch):
    make()
    draft = load().json()

    def run(spec, **kwargs):
        publish(draft)
        return {"spec": reworded(draft, "늦은 결과"), "reason": None}

    monkeypatch.setattr("workers.ai.edit.edit", run)
    post(a + f"generations/{draft['jobId']}/edits",
         {"revision": 1, "spec": draft["spec"], "request": "짧게"}, "edit")
    # The late result can no longer be published, so the usable draft stays.
    assert load().json() == {**draft, "revision": 2}


@pytest.mark.parametrize("kind", ["edit", "generation"])
def test_save_during_a_job_is_kept(monkeypatch, kind):
    make()
    old = load().json()
    late = reworded(old, "늦은 AI 결과")
    saved = []

    def run(*args, **kwargs):
        saved.append(save(old, spec=reworded(old, "작업 중 저장")).json())
        return {"spec": late, "reason": None} if kind == "edit" else late

    if kind == "edit":
        monkeypatch.setattr("workers.ai.edit.edit", run)
        job = post(a + f"generations/{old['jobId']}/edits",
                   {"revision": 1, "spec": old["spec"], "request": "짧게"}, "edit").json()["jobId"]
    else:
        monkeypatch.setattr("workers.ai.provider.generate", run)
        job = make("second")
    assert saved[0]["version"] == 2
    assert load().json() == saved[0]
    # The result is not lost: it can be read and chosen with the latest version.
    result = control.get(a + f"generations/{job}", headers={"Authorization": "Bearer dev-a"}).json()
    assert (result["status"], result["spec"]) == ("succeeded", late)
    chosen = save({**result, "version": saved[0]["version"]})
    assert chosen.status_code == 200
    assert (chosen.json()["jobId"], chosen.json()["version"]) == (job, 3)
    assert load().json() == chosen.json()


def test_first_save_during_a_job_is_kept(monkeypatch):
    make()
    draft = load().json()
    with db() as c:
        c.execute("DELETE FROM records WHERE kind = 'draft'")

    def run(*args, **kwargs):
        assert save(draft, version=0).status_code == 200
        return reworded(draft, "늦은 AI 결과")

    monkeypatch.setattr("workers.ai.provider.generate", run)
    make("second")
    assert (load().json()["jobId"], load().json()["version"]) == (draft["jobId"], 1)


def test_job_made_before_this_api_can_be_saved():
    make()
    draft = load().json()
    with db() as c:
        c.execute("DELETE FROM records WHERE kind = 'draft'")
    assert save(draft).status_code == 409
    assert save(draft, version=0).json()["version"] == 1


def test_owner_and_input():
    make()
    draft = load().json()
    body = {k: draft[k] for k in ("jobId", "revision", "spec", "version")}
    assert control.get(a + "draft").status_code == 401
    assert control.post(a + "draft", json=body).status_code == 401
    assert load("b").status_code == 403
    assert post(a + "draft", body, owner="b").status_code == 403
    b = "/v1/sites/founder-b/"
    assert load("b", b).status_code == 403
    assert post(b + "draft", body, owner="b").status_code == 403
    assert save(draft, jobId="missing").status_code == 404
    failed = make("failed", "mock:fail")
    assert save(draft, jobId=failed).status_code == 409
    with db() as c:
        put(c, "founder-a", "job", "run", dict(jobId="run", status="running", startedAt=9e9))
    assert save(draft, jobId="run").status_code == 409
    extra = {"id": "mine", "type": "text", "text": "직접 추가"}
    for changes in (
        {"spec": {**draft["spec"], "blocks": [*draft["spec"]["blocks"], extra]}},
        {"spec": {**draft["spec"], "blocks": []}},
        {"version": -1},
        {"revision": 0},
        {"unknown": 1},
    ):
        assert save(draft, **changes).status_code == 422, changes
    assert load().json() == draft


def test_cancelled_job_keeps_the_draft(monkeypatch):
    make()
    draft = load().json()

    def run(spec, **kwargs):
        with db() as c:
            job = c.execute(
                "SELECT id FROM records WHERE kind='job' AND data LIKE '%running%'"
            ).fetchone()[0]
        assert post(a + f"generations/{job}/cancel", None).json()["errorCode"] == "CANCELLED"
        return {"spec": reworded(draft, "취소한 결과"), "reason": None}

    monkeypatch.setattr("workers.ai.edit.edit", run)
    post(a + f"generations/{draft['jobId']}/edits",
         {"revision": 1, "spec": draft["spec"], "request": "짧게"}, "edit")
    assert load().json() == draft
