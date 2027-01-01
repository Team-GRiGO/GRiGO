import time

import pytest
from fastapi.testclient import TestClient
from jobs import finish
from main import app
from runtime import app as runtime
from packages.local import db, get, put
from workers.ai.provider import SETTINGS
from packages.sitespec import A, B, Landing
from workers.ai.provider import generate

control = TestClient(app)
public = TestClient(runtime)
a = "/v1/sites/founder-a/"
b = "/v1/sites/founder-b/"
ha = {"Authorization": "Bearer dev-a", "Idempotency-Key": "job"}
hb = {"Authorization": "Bearer dev-b", "Idempotency-Key": "request"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.delenv("GRIGO_AI_MODE", raising=False)
    monkeypatch.delenv("GRIGO_TIMEOUT", raising=False)
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    public.cookies.clear()


def test_job_and_publish():
    def post(prompt):
        return control.post(a + "generations", headers=ha, json={"prompt": prompt})

    first = post(A["prompt"])
    assert first.status_code == 202
    assert post(A["prompt"]).json() == first.json()
    assert post("changed").status_code == 409
    path = a + "generations/" + first.json()["jobId"]
    assert control.get(path, headers=hb).status_code == 403
    job = control.get(path, headers=ha).json()
    job.pop("status")
    job["spec"]["blocks"][0]["text"] = "Edited"
    assert control.post(a + "releases", headers=ha, json=job).status_code == 202
    assert public.get("/sites/founder-a").json()["spec"] == job["spec"]
    assert public.get("/sites/founder-b").json()["releaseId"] == "v1"


def test_bad_generation():
    job = control.post(
        a + "generations", headers=ha, json={"prompt": "mock:fail"}
    ).json()
    assert (
        control.get(a + "generations/" + job["jobId"], headers=ha).json()["status"]
        == "failed"
    )


def generation(key, prompt="new page"):
    headers = {**ha, "Idempotency-Key": key}
    job = control.post(
        a + "generations", headers=headers, json={"prompt": prompt}
    ).json()
    return control.get(a + "generations/" + job["jobId"], headers=ha).json()


def test_error_codes(monkeypatch):
    assert generation("model", "mock:fail")["errorCode"] == "GENERATION_FAILED"
    monkeypatch.setattr("workers.ai.provider.generate", lambda *_, **__: {"blocks": []})
    assert generation("output")["errorCode"] == "INVALID_OUTPUT"


def test_rejected_model_output_is_invalid_output(monkeypatch):
    monkeypatch.setenv("GRIGO_AI_MODE", "real")
    for name in SETTINGS:
        monkeypatch.setenv(name, "test")
    calls = []
    monkeypatch.setattr(
        "workers.ai.provider.send", lambda *args: calls.append(args) or b"{}"
    )
    assert generation("rejected")["errorCode"] == "INVALID_OUTPUT"
    assert len(calls) == 2


def test_interrupted_job_times_out():
    path = a + "generations/interrupted"
    job = dict(jobId="interrupted", status="running")
    with db() as c:
        # The AI provider may use its full 120 seconds.
        put(
            c, "founder-a", "job", "interrupted", dict(job, startedAt=time.time() - 122)
        )
    assert control.get(path, headers=ha).json() == job
    with db() as c:
        put(
            c, "founder-a", "job", "interrupted", dict(job, startedAt=time.time() - 131)
        )
    failed = dict(jobId="interrupted", status="failed", errorCode="GENERATION_TIMEOUT")
    assert control.get(path, headers=ha).json() == failed
    finish("founder-a", "interrupted", A["prompt"], None, 0)
    assert control.get(path, headers=ha).json() == failed


def test_expired_job_does_not_call_the_model(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "workers.ai.provider.generate", lambda prompt, **_: calls.append(prompt)
    )
    expired = dict(jobId="expired", status="running", startedAt=time.time() - 131)
    with db() as c:
        put(c, "founder-a", "job", "expired", expired)
    finish("founder-a", "expired", A["prompt"], None, 0)
    assert calls == []
    # Read the row itself: a GET would also mark the job as expired.
    with db() as c:
        job = get(c, "founder-a", "job", "expired")
    assert job["errorCode"] == "GENERATION_TIMEOUT"


def test_live_job_keeps_running_and_saves_late_result(monkeypatch):
    from jobs import current

    calls = []

    def slow(prompt, **_):
        calls.append(prompt)
        site = "founder-a"
        with db() as c:
            [(job,)] = c.execute("SELECT id FROM records WHERE kind='job-lease'").fetchall()
        with db() as c:
            stored = get(c, site, "job", job)
            stored["startedAt"] = time.time() - 131
            put(c, site, "job", job, stored)
            assert current(c, site, job)["status"] == "running"
        return A["spec"]

    monkeypatch.setattr("workers.ai.provider.generate", slow)
    for _ in range(2):
        assert generation("late")["status"] == "succeeded"
    with db() as c:
        assert get(c, "founder-a", "draft", "current")["spec"] == A["spec"]
    assert len(calls) == 1
    with db() as c:
        assert c.execute("SELECT COUNT(*) FROM records WHERE kind='job-lease'").fetchone() == (0,)


def test_proposal():
    assert control.get(b + "report").status_code == 401
    assert control.get(b + "report", headers=ha).status_code == 403
    assert control.get(b + "report", headers=hb).json()["dailyVisitors"][-2:] == [
        120,
        144,
    ]
    p = control.get(b + "reports/" + B["reportId"] + "/proposal", headers=hb).json()
    data = {k: p[k] for k in ("candidateHash", "proposalId", "baseRelease")}

    def release(headers, body):
        return control.post(b + "releases", headers=headers, json=body)

    assert release(hb, {**data, "candidateHash": "tamper"}).status_code == 409
    first = release(hb, data)
    assert first.status_code == 202
    assert first.json() == release(hb, data).json()
    assert release({**hb, "Idempotency-Key": "stale"}, data).status_code == 409
    assert (
        control.get(b + "releases/" + first.json()["requestId"], headers=hb).json()[
            "releaseId"
        ]
        == "v2"
    )
    assert public.get("/sites/founder-b").json()["spec"] == B["candidate"]


@pytest.mark.parametrize("provider", ["kakao", "google", "naver"])
def test_auth(provider, monkeypatch):
    monkeypatch.setenv("GRIGO_ENABLE_NAVER", "1" if provider == "naver" else "0")
    path = "/auth/" + provider + "/start"
    redirect = public.get(path, follow_redirects=False).headers["location"]
    assert public.get(redirect, follow_redirects=False).status_code == 307
    assert public.get(redirect, follow_redirects=False).status_code == 400
    assert public.get("/auth/me").json()["provider"] == provider
    assert control.get(b + "report").status_code == 401
    public.post("/auth/logout")
    assert public.get("/auth/me").json() == {}
    denied = public.get(path + "?deny=1", follow_redirects=False)
    assert (
        "denied=1"
        in public.get(denied.headers["location"], follow_redirects=False).headers[
            "location"
        ]
    )
    assert public.get("/auth/me").json() == {}


def test_landing():
    spec = generate(A["prompt"])
    assert spec == A["spec"]
    with pytest.raises(ValueError):
        Landing.model_validate({**spec, "pages": []})
    spec["blocks"][1]["targetId"] = "missing"
    with pytest.raises(ValueError):
        Landing.model_validate(spec)


@pytest.mark.parametrize("role", ["be1", "be2"])
def test_independent_roles(monkeypatch, role):
    import json, runpy
    from packages.local import db, get
    from packages.sitespec import ROOT

    monkeypatch.setenv("GRIGO_ROLE", role)
    requests = json.loads((ROOT / "fixtures/requests.json").read_text("utf8"))
    api = TestClient(runpy.run_path(str(ROOT / "apps/control-api/main.py"))["app"])
    with api, db() as conn:
        assert get(conn, "*", "ai-call-since", "current")  # token counting began, without a request
    assert api.get("/v1/admin/usage").status_code == (404 if role == "be1" else 401)
    if role == "be1":
        assert (
            api.post(a + "releases", headers=ha, json=requests["publishA"]).status_code
            == 404
        )
        job = api.post(a + "generations", headers=ha, json=requests["generate"]).json()
        assert (
            api.get(a + "generations/" + job["jobId"], headers=ha).json()["spec"]
            == A["spec"]
        )
        assert api.get(b + "report", headers=hb).json()["dailyVisitors"][-1] == 144
    else:
        assert api.get(b + "report", headers=hb).status_code == 404
        for site, headers, body in [(a, ha, "publishA"), (b, hb, "publishB")]:
            res = api.post(site + "releases", headers=headers, json=requests[body])
            assert res.status_code == 202
            assert (
                api.get(
                    site + "releases/" + res.json()["requestId"], headers=headers
                ).json()["status"]
                == "live"
            )
        assert public.get("/sites/founder-b").json()["releaseId"] == "v2"
