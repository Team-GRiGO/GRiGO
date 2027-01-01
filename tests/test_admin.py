import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jobs
import pytest
import releases
from admin import put as admin_put
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime

from packages import admin_login
from packages.admin_login import entry
from packages.local import db, get, put

URL = "/v1/admin/"
PASSWORD = "correct horse battery"
ACCOUNTS = [entry(user, role, PASSWORD) for user, role in (("ops", "admin"), ("eyes", "viewer"))]
COGNITO_SETTINGS = {
    "GRIGO_ADMIN_AUTH_MODE": "cognito",
    "GRIGO_ADMIN_COGNITO_POOL_ID": "ap-northeast-2_ops",
    "GRIGO_ADMIN_COGNITO_CLIENT_ID": "operator-client",
    "GRIGO_ADMIN_COGNITO_SUB": "designated-operator",
    "GRIGO_ADMIN_SESSION_GENERATION": "1",
}
A = "/v1/sites/founder-a/"
REQUESTS = json.loads(Path("fixtures/requests.json").read_text(encoding="utf8"))


def login(browser, provider="google", prefix="/v1/auth"):
    start = browser.get(f"{prefix}/{provider}/start", follow_redirects=False)
    assert start.status_code == 307
    finish = browser.get(start.headers["location"], follow_redirects=False)
    assert finish.status_code == 307


def enter(browser, user="ops", password=PASSWORD):
    return browser.post(URL + "login", json={"id": user, "password": password})


@pytest.fixture
def admin(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.delenv("GRIGO_ADMIN_AUTH_MODE", raising=False)
    monkeypatch.setenv("GRIGO_ADMIN_ACCOUNTS", ", ".join(ACCOUNTS))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT", raising=False)
    # Two separate sessions in one browser: founder-a and the operator.
    with TestClient(app) as browser:
        login(browser)
        assert enter(browser).json() == {"userId": "ops", "role": "admin"}
        yield browser


def send(browser, path, body, key):
    return browser.post(path, json=body, headers={"Idempotency-Key": key})


def control(browser, target, blocked, key, site=None):
    body = {"target": target, "blocked": blocked, "siteId": site, "reason": "test"}
    return send(browser, URL + "controls", body, key)


def assert_operator_required(browser, credential):
    for path in ("me", "overview", "overview?limit=2", "tasks", "controls"):
        status = browser.get(URL + path).status_code
        assert status == 401, f"{credential}: GET {URL}{path}"
    status = control(browser, "ai", True, "denied-access").status_code
    assert status == 401, f"{credential}: POST {URL}controls"


def test_overview_pages_include_global_status_and_preserve_legacy_results(admin):
    personal = [f"founder-{i:032x}" for i in range(3)]
    with db() as conn:
        for i, site in enumerate(personal):
            if i < 2:
                put(conn, "studio", "personal-site", f"account-{i}", site)
            else:
                put(conn, "account-0", "owned-site", site, "private-title")
            put(conn, site, "job", "done", {"status": "succeeded", "spec": "private-spec"})
        put(conn, personal[1], "control", "publish", True)
        put(conn, personal[2], "control", "ai", True)
        put(conn, "*", "control", "ai", True)
    assert enter(admin, "eyes").status_code == 200
    path = URL + "overview"
    original = admin.get(path).json()
    assert "page" not in original and len(original["sites"]) == 5
    seen = []
    for offset in (0, 2, 4):
        response = admin.get(path, params={"limit": 2, "offset": offset})
        assert response.status_code == 200
        assert not any(value in response.text for value in ("private-title", "private-spec", "account-"))
        payload = response.json()
        assert payload["role"] == "viewer" and payload["blocked"] == {"ai": True, "publish": False}
        assert payload["page"] == {
            "offset": offset, "limit": 2, "total": 5, "nextOffset": offset + 2 if offset < 4 else None,
            "blockedCounts": {"ai": 1, "publish": 1},
        }
        seen.extend(payload["sites"])
    assert seen == original["sites"]
    last = admin.get(path, params={"limit": 2, "siteId": personal[-1]}).json()
    assert last["page"]["offset"] == 4 and last["sites"] == seen[-1:]
    assert last["sites"][0]["jobs"] == {"succeeded": 1}
    assert last["sites"][0]["siteBlocked"] == {"ai": True, "publish": False}
    empty = admin.get(path + "?limit=2&offset=5").json()
    assert not empty["sites"] and empty["page"]["nextOffset"] is None
    assert admin.get(path + "?limit=2&siteId=founder-" + "f" * 32).status_code == 404
    for query in ("limit=0", "limit=201", "limit=2&offset=-1", "offset=1", "siteId=founder-b"):
        assert admin.get(path + "?" + query).status_code == 422


def test_overview_reads_selected_tasks_once_without_reserving_the_writer(admin, monkeypatch):
    import admin as operations

    with db() as conn:
        for site in ("founder-a", "founder-b"):
            put(conn, site, "job", "ok", {"status": "succeeded"})
            put(conn, site, "job", "no", {"status": "failed", "errorCode": "CANCELLED"})
    scan, reads = operations.outcomes, []

    def observe(conn, sites=None, **kwargs):
        assert conn.execute("PRAGMA query_only").fetchone()[0] == 1
        # BEGIN IMMEDIATE must succeed while the overview is being read.
        # A SQLite rollback journal still waits for readers at COMMIT.
        with db(wait=0) as writer:
            assert writer.in_transaction
            writer.rollback()
        for row in scan(conn, sites, **kwargs):
            reads.append(row[0])
            yield row

    monkeypatch.setattr(operations, "outcomes", observe)
    response = admin.get(URL + "overview?limit=1&offset=1")
    assert response.json()["sites"][0]["jobs"] == {"succeeded": 1, "CANCELLED": 1}
    assert reads == ["founder-b", "founder-b"]


@pytest.fixture(params=[{}, COGNITO_SETTINGS], ids=["local", "cognito"])
def auth_mode(admin, monkeypatch, request):
    for key, value in request.param.items():
        monkeypatch.setenv(key, value)


def test_access_without_operator(auth_mode):
    with TestClient(app) as browser:
        assert_operator_required(browser, "anonymous")
        browser.headers["Authorization"] = "Bearer dev-a"
        assert browser.get(A + "releases").status_code == 200
        assert_operator_required(browser, "development bearer")


@pytest.mark.parametrize(
    ("auth_app", "prefix", "cookie", "member_key"),
    [
        pytest.param(app, "/v1/auth", "grigo_founder", "userId", id="founder"),
        pytest.param(runtime, "/auth", "grigo_student_founder-b", "memberId", id="visitor"),
    ],
)
def test_non_operator_session_cannot_access_admin(
    auth_mode, auth_app, prefix, cookie, member_key
):
    with TestClient(auth_app) as member, TestClient(app) as browser:
        login(member, prefix=prefix)
        profile = member.get(prefix + "/me").json()
        assert profile["provider"] == "google"
        assert profile[member_key]
        session = member.cookies.get(cookie)
        assert session
        browser.headers["Cookie"] = f"{cookie}={session}"
        assert_operator_required(browser, cookie)
        browser.headers["Cookie"] = f"{admin_login.COOKIE}={session}"
        assert_operator_required(browser, "renamed " + cookie)


def test_access(admin):
    paths = [URL + path for path in ("me", "overview", "tasks", "controls")]
    assert admin.get("/v1/sites/founder-b/releases").status_code == 403
    with TestClient(app) as viewer:
        cookie = enter(viewer, "eyes").headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        assert viewer.get(A + "releases").status_code == 401
        assert {viewer.get(p).status_code for p in paths} == {200}
        assert viewer.get(URL + "overview").json()["role"] == "viewer"
        assert control(viewer, "ai", True, "v").status_code == 403
        assert viewer.get(URL + "overview").json()["blocked"]["ai"] is False
        assert viewer.get(URL + "controls").json() == []
        saved = dict(viewer.cookies)
        assert viewer.post(URL + "logout").json() == {"ok": True}
        viewer.cookies.update(saved)
        assert_operator_required(viewer, "logged-out viewer")
    assert admin.get(URL + "me").status_code == 200


def test_account_change_ends_session(admin, monkeypatch):
    other = entry("ops", "admin", "another long password")
    demoted = ACCOUNTS[0].replace(":admin:", ":viewer:")
    for value, status in (("", 401), (other, 401), (demoted, 401), ("ops:admin", 503)):
        monkeypatch.setenv("GRIGO_ADMIN_ACCOUNTS", value)
        assert admin.get(URL + "overview").status_code == status
    assert enter(admin).status_code == 503
    monkeypatch.setenv("GRIGO_ADMIN_ACCOUNTS", ",".join([ACCOUNTS[0], other]))
    assert enter(admin).status_code == 503


def test_login_failures(admin, monkeypatch, caplog):
    wrong, unknown = enter(admin, password="WRONG"), enter(admin, "SECRET")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert "WRONG" not in caplog.text and "SECRET" not in caplog.text
    # Success starts the count over.
    assert enter(admin).status_code == 200
    for _ in range(admin_login.ACCOUNT_LIMIT):
        assert enter(admin, password="WRONG").status_code == 401
    locked = enter(admin)
    assert locked.status_code == 429 and locked.headers["retry-after"] == "900"
    # Another account and sessions already open still work.
    assert enter(admin, "eyes").status_code == 200
    now = time.time()
    monkeypatch.setattr("packages.login.time", lambda: now + admin_login.LOCK_TTL + 1)
    assert enter(admin).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"id": "ops", "password": "SECRET" + "x" * 200},
        {"id": "SECRET" + "x" * 100, "password": "x"},
        {"password": "SECRET"},
        {"id": "ops", "password": "x", "extra": "SECRET"},
        "SECRET",
    ],
)
def test_invalid_login_does_not_repeat_the_input(admin, body):
    refused = admin.post(URL + "login", json=body)
    assert refused.status_code == 422
    assert refused.json() == {"detail": "Invalid login request"}


def test_two_passwords_are_checked_at_a_time(admin, monkeypatch):
    running, seen = [], []

    def slow(password, salt):
        running.append(1)
        seen.append(len(running))
        time.sleep(0.1)
        running.pop()
        return b""

    monkeypatch.setattr(admin_login, "hashed", slow)
    with TestClient(app) as browser, ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda n: enter(browser, f"guess-{n}"), range(6)))
    assert [r.status_code for r in results] == [401] * 6
    assert max(seen) == 2


def test_address_limit(admin, monkeypatch):
    monkeypatch.setattr(admin_login, "ADDRESS_LIMIT", 2)

    def guess(address):
        with TestClient(app, client=(address, 1)) as browser:
            return [enter(browser, f"guess-{n}").status_code for n in range(3)]

    assert guess("203.0.113.7") == [401, 401, 429]
    # Loopback is the proxy, not a person, so it is not counted.
    assert guess("127.0.0.1") == [401, 401, 401]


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
    assert log[0]["userId"] == "ops" and log[0]["reason"] == "test"


def test_control_concurrent_retries(admin):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(
            lambda key: control(admin, "ai", True, key, "founder-a"),
            ("same", "same", "another", "another"),
        ))
    assert [r.status_code for r in results] == [200] * 4
    assert results[0].json() == results[1].json()
    assert results[2].json() == results[3].json()
    assert {results[0].json()["before"], results[2].json()["before"]} == {False, True}
    assert len(admin.get(URL + "controls").json()) == 1
    assert control(admin, "ai", False, "same", "founder-a").status_code == 409

    assert control(admin, "ai", True, "global").status_code == 200
    assert control(admin, "publish", True, "publish", "founder-b").status_code == 200
    assert control(admin, "ai", False, "resume", "founder-a").status_code == 200
    overview = admin.get(URL + "overview").json()
    assert overview["blocked"] == {"ai": True, "publish": False}
    a, b = overview["sites"]
    assert a["siteBlocked"] == {"ai": False, "publish": False}
    assert a["blocked"] == {"ai": True, "publish": False}
    assert b["siteBlocked"] == {"ai": False, "publish": True}
    assert b["blocked"] == {"ai": True, "publish": True}
    assert len(admin.get(URL + "controls").json()) == 4


def test_control_failed_request_can_retry(admin, monkeypatch):
    def fail_log(conn, site, kind, key, data):
        if kind == "control-log":
            raise RuntimeError("simulated audit write failure")
        admin_put(conn, site, kind, key, data)

    with monkeypatch.context() as patch:
        patch.setattr("admin.put", fail_log)
        with pytest.raises(RuntimeError, match="simulated audit write failure"):
            control(admin, "publish", True, "retry")

    assert admin.get(URL + "overview").json()["blocked"]["publish"] is False
    assert admin.get(URL + "controls").json() == []
    assert control(admin, "publish", True, "retry").status_code == 200
    assert len(admin.get(URL + "controls").json()) == 1
