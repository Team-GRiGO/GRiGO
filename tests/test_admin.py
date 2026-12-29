import json
import time
from pathlib import Path

import jobs
import pytest
import releases
from fastapi.testclient import TestClient
from main import app

from packages.local import db, get, put

URL = "/v1/admin/"
A = "/v1/sites/founder-a/"
REQUESTS = json.loads(Path("fixtures/requests.json").read_text(encoding="utf8"))


def login(browser, provider="google"):
    start = browser.get(f"/v1/auth/{provider}/start", follow_redirects=False)
    browser.get(start.headers["location"], follow_redirects=False)


@pytest.fixture
def admin(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_ADMIN_USER_IDS", "mock-google")
    monkeypatch.setenv("GRIGO_ADMIN_VIEWER_IDS", "mock-kakao")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT", raising=False)
    # Google is founder-a here, so one session acts as owner and operator.
    with TestClient(app) as browser:
        login(browser)
        yield browser


def send(browser, path, body, key):
    return browser.post(path, json=body, headers={"Idempotency-Key": key})


def control(browser, target, blocked, key, site=None):
    body = {"target": target, "blocked": blocked, "siteId": site, "reason": "test"}
    return send(browser, URL + "controls", body, key)


def test_access(admin, monkeypatch):
    paths = [URL + path for path in ("overview", "tasks", "controls")]
    # An operator gets no access to another owner's site.
    assert admin.get("/v1/sites/founder-b/releases").status_code == 403
    with TestClient(app) as viewer:
        dev = {"Authorization": "Bearer dev-a"}
        assert {viewer.get(p, headers=dev).status_code for p in paths} == {401}
        login(viewer, "kakao")
        assert {viewer.get(p).status_code for p in paths} == {200}
        assert viewer.get(URL + "overview").json()["role"] == "viewer"
        assert control(viewer, "ai", True, "v").status_code == 403
        assert viewer.get(URL + "controls").json() == []
    for ids in ("", "mock-google2, ,", "other"):
        monkeypatch.setenv("GRIGO_ADMIN_USER_IDS", ids)
        assert {admin.get(p).status_code for p in paths} == {403}


def test_reads_have_no_content_and_write_nothing(admin):
    now = time.time()
    with db() as c:
        put(c, "founder-a", "job", "1", {"status": "running", "startedAt": now})
        put(c, "founder-a", "job", "2", {"status": "running", "startedAt": 0})
        put(c, "founder-a", "job", "3", {"status": "succeeded", "spec": "SECRET"})
        put(c, "founder-a", "job-meta", "3", {"type": "edit", "createdAt": now})
        put(c, "founder-a", "job-prompt", "3", "SECRET")
        for key, deadline in (("5", now + 25), ("6", 100)):
            put(c, "founder-b", "release", key, {"status": "pending"})
            source = {"spec": "SECRET", "deadline": deadline, "source": {"jobId": "j"}}
            put(c, "founder-b", "release-input", key, source)
    overview, tasks = admin.get(URL + "overview"), admin.get(URL + "tasks")
    assert "SECRET" not in overview.text + tasks.text
    a, b = overview.json()["sites"]
    assert (a["releaseId"], a["publication"]["status"]) == (None, "never")
    assert a["jobs"] == {"running": 1, "GENERATION_TIMEOUT": 1, "succeeded": 1}
    assert b["publication"]["status"] == "live"
    assert b["releases"] == {"pending": 1, "PUBLISH_TIMEOUT": 1}
    # Newest first, jobs without a recorded time last.
    assert [t["id"] for t in tasks.json()][:3] == ["3", "5", "6"]
    assert (tasks.json()[0]["type"], tasks.json()[1]["jobId"]) == ("edit", "j")
    query = {"kind": "release", "outcome": "PUBLISH_TIMEOUT", "siteId": "founder-b"}
    found = admin.get(URL + "tasks", params=query).json()
    assert [t["id"] for t in found] == ["6"]
    assert len(admin.get(URL + "tasks?limit=1").json()) == 1
    with db() as c:
        assert get(c, "founder-a", "job", "2")["status"] == "running"
        assert get(c, "founder-b", "release", "6")["status"] == "pending"


def test_block_ai(admin):
    first = send(admin, A + "generations", {"prompt": "x"}, "1").json()["jobId"]
    assert admin.get(URL + "tasks").json()[0]["type"] == "generate"
    # The other site's block does not reach this one.
    assert control(admin, "ai", True, "b", "founder-b").status_code == 200
    assert send(admin, A + "generations", {"prompt": "x"}, "2").status_code == 202
    assert control(admin, "ai", True, "all").json()["before"] is False
    assert send(admin, A + "generations", {"prompt": "x"}, "3").status_code == 503
    edit = send(admin, A + f"generations/{first}/edits", REQUESTS["edit"], "4")
    assert edit.status_code == 503
    # A retry of an accepted request still gets its result, and publishing works.
    assert send(admin, A + "generations", {"prompt": "x"}, "1").status_code == 202
    assert send(admin, A + "releases", {**REQUESTS["publishA"], "jobId": first}, "5").status_code == 202
    assert admin.get(A + "publication").json()["status"] == "live"
    control(admin, "ai", False, "resume")
    assert send(admin, A + "generations", {"prompt": "x"}, "3").status_code == 202
    site_b = admin.get(URL + "overview").json()["sites"][1]
    assert site_b["blocked"] == {"ai": True, "publish": False}


def test_block_stops_accepted_job_before_model_call(admin, monkeypatch):
    late = []
    finish = jobs.finish
    monkeypatch.setattr(jobs, "finish", lambda *args: late.append(args))
    job = send(admin, A + "generations", {"prompt": "x"}, "1").json()["jobId"]
    control(admin, "ai", True, "stop", "founder-a")
    monkeypatch.setattr("workers.ai.provider.generate", lambda *a, **k: pytest.fail())
    finish(*late[0])
    control(admin, "ai", False, "go", "founder-a")
    assert admin.get(A + "generations/" + job).json()["errorCode"] == "CANCELLED"


def test_block_publish_before_and_after_accepting(admin, monkeypatch):
    job = send(admin, A + "generations", {"prompt": "x"}, "1").json()["jobId"]
    body = {**REQUESTS["publishA"], "jobId": job}
    late = []
    finish = releases.finish_publish
    monkeypatch.setattr(releases, "finish_publish", lambda *args: late.append(args))
    accepted = send(admin, A + "releases", body, "p1").json()["requestId"]
    control(admin, "publish", True, "stop")
    finish(*late[0])
    result = admin.get(A + "releases/" + accepted).json()
    assert result["errorCode"] == "PUBLISH_CANCELLED"
    assert send(admin, A + "releases", body, "p2").status_code == 503
    assert send(admin, A + "generations", {"prompt": "x"}, "2").status_code == 202
    control(admin, "publish", False, "go")
    # Resuming does not publish what was stopped.
    assert admin.get(A + "publication").json()["status"] == "never"
    assert send(admin, A + "releases", body, "p2").status_code == 202


def test_control_log(admin):
    first = control(admin, "ai", True, "k", "founder-a")
    assert control(admin, "ai", True, "k", "founder-a").json() == first.json()
    assert control(admin, "ai", False, "k", "founder-a").status_code == 409
    assert control(admin, "ai", True, "x", "founder-c").status_code == 422
    control(admin, "ai", False, "k2", "founder-a")
    log = admin.get(URL + "controls").json()
    assert [(e["before"], e["blocked"]) for e in log] == [(True, False), (False, True)]
    assert log[0]["userId"] == "mock-google" and log[0]["reason"] == "test"
