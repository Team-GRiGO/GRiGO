import json

import pytest
from fastapi.testclient import TestClient
from main import app
from packages.local import db, get, put
from packages.sitespec import A
from workers.ai import provider

control = TestClient(app)
a = "/v1/sites/founder-a/"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")


def call(method, path, body=None, owner="a", key="key"):
    headers = {"Authorization": f"Bearer dev-{owner}", "Idempotency-Key": key}
    return control.request(method, path, headers=headers, json=body)


def cancel(job):
    """Like the real client: no body and no Idempotency-Key."""
    headers = {"Authorization": "Bearer dev-a"}
    return control.post(a + f"generations/{job}/cancel", headers=headers)


def running():
    """The newest job: a test cancels it from inside the background task."""
    with db() as c:
        rows = c.execute("SELECT data FROM records WHERE kind='job'").fetchall()
    return next(
        j["jobId"] for (r,) in rows if (j := json.loads(r))["status"] == "running"
    )


def cancelled(job):
    return dict(jobId=job, status="failed", errorCode="CANCELLED")


def generate(key="new"):
    path = a + "generations"
    return call("POST", path, {"prompt": A["prompt"]}, key=key).json()["jobId"]


def read(job):
    return call("GET", a + "generations/" + job).json()


def test_cancel_before_the_call(monkeypatch):
    calls = []
    monkeypatch.setattr("jobs.time.sleep", lambda _: cancel(running()))
    monkeypatch.setattr("workers.ai.provider.generate", lambda *a, **_: calls.append(a))
    job = generate()
    assert calls == []
    assert read(job) == cancelled(job)
    # Sending it again is not an error.
    for _ in range(2):
        again = cancel(job)
        assert (again.status_code, again.json()) == (200, cancelled(job))
    body = {"jobId": job, "revision": 1, "spec": A["spec"]}
    assert call("POST", a + "releases", body).status_code == 409


@pytest.mark.parametrize("fails", [False, True])
def test_result_after_cancel_is_discarded(monkeypatch, fails):
    def slow(prompt, **_):
        cancel(running())
        if fails:
            raise RuntimeError()
        return A["spec"]

    monkeypatch.setattr("workers.ai.provider.generate", slow)
    job = generate()
    assert read(job) == cancelled(job)


def test_finished_job_is_unchanged():
    job = generate()
    before = read(job)
    assert before["status"] == "succeeded"
    assert cancel(job).json() == before
    body = {k: before[k] for k in ("jobId", "revision", "spec")}
    assert call("POST", a + "releases", body).status_code == 202
    assert cancel(job).json() == read(job)
    assert read(job)["revision"] == 2


def test_expired_job_stays_timed_out():
    with db() as c:
        put(c, "founder-a", "job", "old", dict(jobId="old", status="running"))
    assert cancel("old").json()["errorCode"] == "GENERATION_TIMEOUT"


def test_cancelled_edit_keeps_the_source(monkeypatch):
    source = read(generate())
    monkeypatch.setattr("jobs.time.sleep", lambda _: cancel(running()))
    body = {"revision": 1, "spec": source["spec"], "request": "짧게"}
    path = a + f"generations/{source['jobId']}/edits"
    job = call("POST", path, body).json()["jobId"]
    assert read(job) == cancelled(job)
    assert read(source["jobId"]) == source


def test_owner_and_unknown_job():
    with db() as c:
        job = dict(jobId="run", status="running", startedAt=9e9)
        put(c, "founder-a", "job", "run", job)
    path = "generations/run/cancel"
    assert control.post(a + path).status_code == 401
    assert call("POST", a + path, owner="b").status_code == 403
    assert call("POST", "/v1/sites/founder-b/" + path, owner="b").status_code == 404
    assert cancel("unknown").status_code == 404
    with db() as c:
        assert get(c, "founder-a", "job", "run") == job


@pytest.mark.parametrize("editing", [False, True])
def test_cancel_skips_the_second_call(monkeypatch, editing):
    source = read(generate())
    monkeypatch.setenv("GRIGO_AI_MODE", "real")
    for name in provider.SETTINGS:
        monkeypatch.setenv(name, "test")
    calls = []

    def send(request, seconds):
        calls.append(request)
        cancel(running())
        return b"invalid"

    monkeypatch.setattr(provider, "send", send)
    if editing:
        body = {"revision": 1, "spec": source["spec"], "request": "짧게"}
        path = a + f"generations/{source['jobId']}/edits"
        job = call("POST", path, body).json()["jobId"]
    else:
        job = generate("real")
    assert len(calls) == 1
    assert read(job) == cancelled(job)
