import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import releases
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime

from packages.local import db, get, put
from packages.sitespec import ROOT, A


@pytest.fixture
def clients(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    with TestClient(app) as control, TestClient(runtime) as public:
        yield control, public


def headers(key, site="a"):
    return {"Authorization": "Bearer dev-" + site, "Idempotency-Key": key}


def draft(control, key):
    path = "/v1/sites/founder-a/generations"
    job = control.post(
        path, headers=headers(key.encode().hex()), json={"prompt": A["prompt"]}
    ).json()
    result = control.get(path + "/" + job["jobId"], headers=headers("read")).json()
    result.pop("status")
    result["spec"]["blocks"][0]["text"] = key
    return result


def test_edited_hash_and_stale_draft(clients):
    control, public = clients
    path = "/v1/sites/founder-a/releases"
    first = draft(control, "첫 초안")
    stale = draft(control, "다른 탭")
    first["spec"]["blocks"].reverse()
    receipt = control.post(path, headers=headers("publish"), json=first).json()
    assert receipt["status"] == "pending"
    assert control.post(path, headers=headers("publish"), json=first).json() == receipt
    assert control.post(path, headers=headers("publish"), json=stale).status_code == 409
    assert control.post(path, headers=headers("new"), json=stale).status_code == 409
    with db() as conn:
        saved = get(conn, A["siteId"], "release-input", receipt["requestId"])
    expected = hashlib.sha256(
        json.dumps(first["spec"], sort_keys=True).encode()
    ).hexdigest()
    assert saved["specHash"] == expected
    assert saved["spec"] == public.get("/sites/founder-a").json()["spec"]
    assert saved["source"]["jobId"] == first["jobId"]
    assert saved["baseRelease"] is None


@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_requests(clients, monkeypatch, same_key):
    control, public = clients
    path = "/v1/sites/founder-b/releases"
    body = json.loads((ROOT / "fixtures/requests.json").read_text("utf8"))["publishB"]
    finish = releases.finish_publish
    scheduled = []
    monkeypatch.setattr(
        releases, "finish_publish", lambda *args: scheduled.append(args)
    )
    barrier = Barrier(2)

    def submit(key):
        barrier.wait(timeout=5)
        return control.post(path, headers=headers(key, "b"), json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, ["one", "one" if same_key else "two"]))
    assert sorted(r.status_code for r in results) == (
        [202, 202] if same_key else [202, 409]
    )
    if same_key:
        assert results[0].json() == results[1].json()
    assert len(scheduled) == 1
    request_id = scheduled[0][1]
    assert (
        control.get(path + "/" + request_id, headers=headers("read", "b")).json()[
            "status"
        ]
        == "pending"
    )
    assert public.get("/sites/founder-b").json()["releaseId"] == "v1"
    finish(*scheduled[0])
    assert public.get("/sites/founder-b").json()["releaseId"] == "v2"
    assert (
        control.get(path + "/" + request_id, headers=headers("read", "b")).json()[
            "status"
        ]
        == "live"
    )


@pytest.mark.parametrize(
    "failure", ["HASH_MISMATCH", "PUBLISH_FAILED", "PUBLISH_TIMEOUT"]
)
def test_failed_publish_preserves_live_version(clients, monkeypatch, failure):
    control, public = clients
    path = "/v1/sites/founder-a/releases"
    assert (
        control.post(
            path, headers=headers("first"), json=draft(control, "기존")
        ).status_code
        == 202
    )
    before = public.get("/sites/founder-a").json()
    edited = draft(control, "수정")
    finish = releases.finish_publish
    monkeypatch.setattr(releases, "finish_publish", lambda *args: None)
    receipt = control.post(path, headers=headers("second"), json=edited).json()
    request_id = receipt["requestId"]
    with db() as conn:
        snapshot = get(conn, A["siteId"], "release-input", request_id)
        assert snapshot["baseRelease"] == before["releaseId"]
        if failure == "HASH_MISMATCH":
            snapshot["spec"]["blocks"][0]["text"] = "변조"
        elif failure == "PUBLISH_TIMEOUT":
            snapshot["deadline"] = 0
        put(conn, A["siteId"], "release-input", request_id, snapshot)
    if failure == "PUBLISH_FAILED":
        original = releases.activate

        def fail_after_write(*args):
            original(*args)
            raise RuntimeError("simulated failure before commit")

        monkeypatch.setattr(releases, "activate", fail_after_write)
    if failure != "PUBLISH_TIMEOUT":
        finish(A["siteId"], request_id)
    result = control.get(path + "/" + request_id, headers=headers("read")).json()
    assert result == {"requestId": request_id, "status": "failed", "errorCode": failure}
    lookup = "/v1/sites/founder-a/publication?includeRequest=true"
    assert control.get(lookup, headers=headers("other", "b")).status_code == 403
    state = control.get(lookup, headers=headers("read")).json()
    assert state["status"] == "live" and state["latestRequestId"] == request_id
    assert control.get(path + "/" + state["latestRequestId"], headers=headers("read")).json() == result
    assert public.get("/sites/founder-a").json() == before
    assert control.post(path, headers=headers("second"), json=edited).json() == receipt
    if failure == "PUBLISH_FAILED":
        monkeypatch.setattr(releases, "activate", original)
    monkeypatch.setattr(releases, "finish_publish", finish)
    finish(A["siteId"], request_id)
    assert public.get("/sites/founder-a").json() == before
    retry = control.post(path, headers=headers("retry"), json=edited)
    assert retry.status_code == 202
    assert public.get("/sites/founder-a").json()["spec"] == edited["spec"]
    assert public.get("/sites/founder-b").json()["releaseId"] == "v1"


def test_restore_b_creates_new_generation_and_preserves_session(clients):
    control, public = clients
    path = "/v1/sites/founder-b/releases"
    url = "/sites/founder-b"
    start = public.get("/auth/google/start", follow_redirects=False)
    public.get(start.headers["location"], follow_redirects=False)
    member = public.get("/auth/me").json()
    assert member["provider"] == "google"
    initial = public.get(url).json()
    owner = headers("publish", "b")
    assert control.get(path, headers=headers("other")).status_code == 403
    first = control.get(path, headers=owner).json()[0]
    proposal = json.loads((ROOT / "fixtures/requests.json").read_text("utf8"))[
        "publishB"
    ]
    assert control.post(path, headers=owner, json=proposal).status_code == 202
    body = {
        "expectedGeneration": 2,
        "targetGeneration": 1,
        "targetHash": first["specHash"],
    }
    key = headers("restore", "b")
    assert control.post(path, headers=headers("other"), json=body).status_code == 403
    for bad in [
        {"targetGeneration": 2},
        {"targetHash": "0" * 64},
        {"expectedGeneration": 1},
    ]:
        assert control.post(path, headers=key, json={**body, **bad}).status_code == 409
    result = control.post(path, headers=key, json=body)
    assert result.status_code == 202
    assert control.post(path, headers=key, json=body).json() == result.json()
    assert control.post(path, headers=headers("old", "b"), json=body).status_code == 409
    assert (
        control.post(path, headers=headers("stale", "b"), json=proposal).status_code
        == 409
    )
    assert public.get(url).json() == {**initial, "releaseId": "v3"}
    assert public.get("/auth/me").json() == member
    history = control.get(path, headers=owner).json()
    assert [v["generation"] for v in history] == [3, 2, 1]
    assert history[0]["restoredFrom"] == 1
    assert history[0]["requestId"] == result.json()["requestId"]
    assert all("spec" not in v for v in history)
    # The previous single-page API removes only spec before validating
    # the history response. Empty pages must not leak into that response.
    with db() as conn:
        for item in history:
            stored = get(conn, releases.B["siteId"], "release-history", str(item["generation"]))
            assert {k: v for k, v in stored.items() if k != "spec"} == item


def test_reapply_after_restore_requires_fresh_matching_proposal(clients):
    control, public = clients
    site = "/v1/sites/founder-b"
    path = site + "/releases"
    url = "/sites/founder-b"
    owner = headers("read", "b")
    initial = public.get(url).json()
    original = control.get(path, headers=owner).json()[0]
    proposal = json.loads((ROOT / "fixtures/requests.json").read_text("utf8"))["publishB"]
    assert control.post(path, headers=headers("first", "b"), json=proposal).status_code == 202
    for generation in (2, 4):
        restore = {
            "expectedGeneration": generation,
            "targetGeneration": 1,
            "targetHash": original["specHash"],
        }
        key = headers(f"restore-{generation}", "b")
        assert control.post(path, headers=key, json=restore).status_code == 202
        base = f"v{generation + 1}"
        assert public.get(url).json() == {**initial, "releaseId": base}
        report = control.get(site + "/report", headers=owner).json()
        assert report["baseRelease"] == base
        fresh = control.get(
            site + "/reports/" + report["reportId"] + "/proposal", headers=owner
        ).json()
        assert fresh["baseRelease"] == base
        assert control.post(path, headers=headers("stale", "b"), json=proposal).status_code == 409
        proposal = {k: fresh[k] for k in proposal}
        assert control.post(path, headers=headers("other"), json=proposal).status_code == 403
        for field in ("proposalId", "candidateHash", "baseRelease"):
            bad = {**proposal, field: "wrong"}
            assert control.post(path, headers=headers("bad", "b"), json=bad).status_code == 409
        key = headers(f"apply-{generation}", "b")
        receipt = control.post(path, headers=key, json=proposal)
        assert receipt.status_code == 202
        assert control.post(path, headers=key, json=proposal).json() == receipt.json()
        assert public.get(url).json() == {
            "collect": True,
            "login": True, "siteId": "founder-b", "releaseId": f"v{generation + 2}", "spec": fresh["candidate"]
        }
        assert control.post(path, headers=headers("replay", "b"), json=proposal).status_code == 409


def test_reapply_rejects_changed_restored_content(clients):
    control, public = clients
    site = "founder-b"
    path = f"/v1/sites/{site}/releases"
    proposal = json.loads((ROOT / "fixtures/requests.json").read_text("utf8"))["publishB"]
    assert control.post(path, headers=headers("first", "b"), json=proposal).status_code == 202
    with db() as conn:
        active = get(conn, site, "active", "current")
        active["spec"]["blocks"][0]["text"] = "다른 강좌"
        releases.archive(conn, site, 3, "v3", active["spec"], restored_from=1)
        put(conn, site, "active", "current", {**active, "releaseId": "v3"})
    assert control.post(
        path, headers=headers("fresh", "b"), json={**proposal, "baseRelease": "v3"}
    ).status_code == 409
    assert public.get("/sites/" + site).json()["spec"] == active["spec"]


def test_restore_a_checks_history_and_rejects_stale_edits(clients, monkeypatch):
    control, public = clients
    path = "/v1/sites/founder-a/releases"
    assert control.get(path, headers=headers("read")).json() == []
    for key in ("first", "second"):
        assert (
            control.post(
                path, headers=headers(key), json=draft(control, key)
            ).status_code
            == 202
        )
    stale = draft(control, "old draft")
    before = public.get("/sites/founder-a").json()
    first = control.get(path, headers=headers("read")).json()[1]
    preview = path + "/1/preview"
    params = {"targetHash": first["specHash"]}
    assert control.get(preview, headers=headers("other", "b"), params=params).status_code == 403
    assert control.get(preview, headers=headers("read"), params={"targetHash": "0" * 64}).status_code == 409
    result = control.get(preview, headers=headers("read"), params=params)
    assert result.status_code == 200
    assert result.json()["spec"]["blocks"][0]["text"] == "first"
    assert result.json()["pages"] == []
    assert public.get("/sites/founder-a").json() == before
    assert control.get(path, headers=headers("read")).json()[0]["generation"] == 2
    body = {
        "expectedGeneration": 2,
        "targetGeneration": 1,
        "targetHash": first["specHash"],
    }
    scheduled = []
    finish = releases.finish_publish
    monkeypatch.setattr(
        releases, "finish_publish", lambda *args: scheduled.append(args)
    )
    assert control.post(path, headers=headers("restore"), json=body).status_code == 202
    assert control.post(path, headers=headers("edit"), json=stale).status_code == 409
    assert public.get("/sites/founder-a").json() == before
    finish(*scheduled[0])
    after = public.get("/sites/founder-a").json()
    assert after["spec"]["blocks"][0]["text"] == "first"
    assert after["releaseId"] not in (before["releaseId"], first["releaseId"])
    assert control.post(path, headers=headers("late"), json=stale).status_code == 409
    assert public.get("/sites/founder-b").json()["releaseId"] == "v1"


@pytest.mark.parametrize("failure", ["STALE_BASE", "PUBLISH_FAILED", "HASH_MISMATCH"])
def test_legacy_b_restore_failure_preserves_generation(clients, monkeypatch, failure):
    control, public = clients
    site = "founder-b"
    path = f"/v1/sites/{site}/releases"
    key = headers("restore", "b")
    with db() as conn:
        put(
            conn,
            site,
            "active",
            "current",
            {"siteId": site, "releaseId": "v2", "spec": releases.B["candidate"]},
        )
    before = public.get("/sites/" + site).json()
    history = control.get(path, headers=key).json()
    assert [v["releaseId"] for v in history] == ["v2", "v1"]
    body = {
        "expectedGeneration": 2,
        "targetGeneration": 1,
        "targetHash": history[1]["specHash"],
    }
    finish = releases.finish_publish
    monkeypatch.setattr(releases, "finish_publish", lambda *args: None)
    receipt = control.post(path, headers=key, json=body).json()
    request_id = receipt["requestId"]
    if failure == "PUBLISH_FAILED":
        activate = releases.activate

        def fail_after_activation(*args):
            activate(*args)
            raise RuntimeError("failure before commit")

        monkeypatch.setattr(releases, "activate", fail_after_activation)
    else:
        with db() as conn:
            snapshot = get(conn, site, "release-input", request_id)
            if failure == "STALE_BASE":
                snapshot["baseGeneration"] = 1
            else:
                snapshot["spec"]["blocks"][0]["text"] = "changed"
            put(conn, site, "release-input", request_id, snapshot)
    finish(site, request_id)
    assert (
        control.get(path + "/" + request_id, headers=key).json()["errorCode"] == failure
    )
    assert control.get(path, headers=key).json() == history
    assert public.get("/sites/" + site).json() == before
    with db() as conn:
        assert releases.current_generation(conn, site) == 2
        damaged = get(conn, site, "release-history", "1")
        damaged["spec"]["blocks"][0]["text"] = "changed"
        put(conn, site, "release-history", "1", damaged)
    assert (
        control.post(path, headers=headers("retry", "b"), json=body).status_code == 409
    )


def test_live_url_uses_current_origin(clients, monkeypatch):
    control, _ = clients
    path = "/v1/sites/founder-a/releases"
    monkeypatch.delenv("GRIGO_PUBLIC_ORIGIN", raising=False)
    receipt = control.post(
        path, headers=headers("url"), json=draft(control, "url")
    ).json()
    status = path + "/" + receipt["requestId"]
    assert (
        control.get(status, headers=headers("read")).json()["publicUrl"]
        == "http://127.0.0.1:3001/?site=founder-a"
    )
    for origin in ("https://class.example.com", "http://localhost:3010"):
        monkeypatch.setenv("GRIGO_PUBLIC_ORIGIN", origin + "/")
        assert (
            control.get(status, headers=headers("read")).json()["publicUrl"]
            == origin + "/?site=founder-a"
        )


@pytest.mark.parametrize(
    "origin",
    [
        "",
        "http://example.com",
        "https://a:b@example.com",
        "https://example.com/site",
        "https://example.com?site=x",
        "https://example.com#x",
        "https://localhost:65536",
    ],
)
def test_invalid_origin_rejects_publish(clients, monkeypatch, origin):
    control, public = clients
    monkeypatch.setenv("GRIGO_PUBLIC_ORIGIN", origin)
    body = json.loads((ROOT / "fixtures/requests.json").read_text("utf8"))["publishB"]
    response = control.post(
        "/v1/sites/founder-b/releases", headers=headers("url", "b"), json=body
    )
    assert response.status_code == 503
    assert public.get("/sites/founder-b").json()["releaseId"] == "v1"


def test_edit_allows_deletion_but_preserves_block_identity(clients):
    control, public = clients
    path = "/v1/sites/founder-a/releases"
    body = draft(control, "delete")
    blocks = body["spec"]["blocks"]
    for invalid in [
        [],
        [*blocks, {"id": "extra", "type": "text", "text": "extra"}],
        [{**blocks[0], "type": "text"}, *blocks[1:]],
        [b for b in blocks if b["id"] != "course"],
        [{**b, "targetId": "title"} if b["type"] == "button" else b for b in blocks],
    ]:
        payload = {**body, "spec": {**body["spec"], "blocks": invalid}}
        assert (
            control.post(path, headers=headers("edit"), json=payload).status_code == 422
        )
    body["spec"]["blocks"] = [b for b in blocks if b["id"] != "title"]
    assert control.post(path, headers=headers("edit"), json=body).status_code == 202
    assert public.get("/sites/founder-a").json()["spec"] == body["spec"]


def test_published_draft_can_be_edited_and_published_again(clients):
    control, public = clients
    path = "/v1/sites/founder-a/releases"
    body = draft(control, "first")
    second_tab = json.loads(json.dumps(body))
    other = draft(control, "other tab")
    for key in ("first", "second", "third"):
        body["spec"]["blocks"][0]["text"] = key
        assert control.post(path, headers=headers(key), json=body).status_code == 202
        spec = public.get("/sites/founder-a").json()["spec"]
        assert spec["blocks"][0]["text"] == key
        job = "/v1/sites/founder-a/generations/" + body["jobId"]
        reloaded = control.get(job, headers=headers("read")).json()
        assert reloaded.pop("status") == "succeeded"
        body["revision"] += 1
        assert reloaded == body
    for stale in (second_tab, other):
        assert (
            control.post(path, headers=headers("stale"), json=stale).status_code == 409
        )
    assert public.get("/sites/founder-a").json()["spec"] == spec


SITE = "/v1/sites/founder-a"
VISITOR = "/sites/founder-a"


def test_restore_continues_only_confirmed_draft(clients):
    control, public = clients
    path = SITE + "/releases"
    first = draft(control, "first")
    assert control.post(path, headers=headers("first"), json=first).status_code == 202
    second = draft(control, "second")
    assert control.post(path, headers=headers("second"), json=second).status_code == 202
    saved = control.get(SITE + "/draft", headers=headers("read")).json()
    target = control.get(path, headers=headers("read")).json()[-1]
    ref = {key: saved[key] for key in ("jobId", "revision", "version")}
    body = dict(expectedGeneration=2, targetGeneration=1, targetHash=target["specHash"], draft=ref)
    assert control.post(SITE + "/unpublish", headers=headers("hide")).status_code == 200
    assert control.post(path, headers=headers("hidden"), json=body).status_code == 409
    assert public.get(VISITOR).status_code == 503
    assert control.post(SITE + "/reopen", headers=headers("reopen")).status_code == 200
    for field in ("revision", "version"):
        stale = {**body, "draft": {**ref, field: ref[field] + 1}}
        assert control.post(path, headers=headers("stale"), json=stale).status_code == 409
    key = headers("restore")
    response = control.post(path, headers=key, json=body)
    assert response.status_code == 202
    assert control.post(path, headers=key, json=body).json() == response.json()
    assert public.get(VISITOR).json()["spec"] == first["spec"]
    stale_job = control.get(SITE + "/generations/" + first["jobId"], headers=key).json()
    assert stale_job["restoredBase"] == public.get(VISITOR).json()["releaseId"]
    assert control.post(path, headers=headers("old-tab"), json={**second, "revision": saved["revision"]}).status_code == 409
    draft_now = control.get(SITE + "/draft", headers=headers("read")).json()
    assert draft_now == {**saved, "revision": saved["revision"] + 1}
    job_url = SITE + "/generations/" + saved["jobId"]
    assert control.get(job_url, headers=key).json()["restoredRevision"] == draft_now["revision"]
    with db() as conn:
        assert "restoredRevision" not in get(conn, "founder-a", "job", saved["jobId"])
    assert "restoredBase" not in control.get(job_url, headers=key).json()
    draft_now.pop("savedAt")
    draft_now["spec"]["blocks"][0]["text"] = "edited after restore"
    assert control.post(SITE + "/draft", headers=key, json=draft_now).status_code == 200
    draft_now.pop("version")
    assert control.post(path, headers=headers("again"), json=draft_now).status_code == 202
    assert "restoredRevision" not in control.get(job_url, headers=key).json()
    assert public.get(VISITOR).json()["spec"] == draft_now["spec"]


@pytest.mark.parametrize("action", ["unpublish", "reopen"])
def test_split_visibility_rejected_before_storage(clients, monkeypatch, action):
    control, _ = clients
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "1")
    response = control.post(SITE + "/" + action, headers=headers("visibility"))
    assert response.status_code == 501
    assert control.post(SITE + "/" + action, headers=headers("other", "b")).status_code == 403
    assert control.post(SITE + "/" + action).status_code == 401


def test_visibility_and_retry(clients):
    control, public = clients
    h = headers("read")

    def state():
        return control.get(SITE + "/publication", headers=h).json()

    def change(action, key):
        return control.post(SITE + "/" + action, headers=headers(key))

    assert state() == {"status": "never", "reopenUntil": None}
    assert public.get(VISITOR).status_code == 404
    assert change("reopen", "empty").status_code == 409
    for route, method in [
        ("/publication", "GET"),
        ("/unpublish", "POST"),
        ("/reopen", "POST"),
    ]:
        assert (
            control.request(method, SITE + route, headers=headers("x", "b")).status_code
            == 403
        )
        assert control.request(method, SITE + route).status_code == 401
    assert (
        control.post(
            "/v1/sites/founder-b/unpublish", headers=headers("b", "b")
        ).status_code
        == 403
    )
    body = draft(control, "original")
    control.post(SITE + "/releases", headers=headers("pub"), json=body)
    before = public.get(VISITOR).json()
    draft(control, "unpublished edit")
    hidden = change("unpublish", "hide").json()
    assert hidden == state() and hidden["status"] == "unpublished"
    assert (
        change("unpublish", "hide").json()
        == change("unpublish", "again").json()
        == hidden
    )
    assert change("reopen", "hide").status_code == 409
    response = public.get(VISITOR)
    assert response.status_code == 503 and response.json() == {
        "errorCode": "SITE_UNPUBLISHED"
    }
    assert response.headers["cache-control"] == "no-store"
    assert (
        change("reopen", "show").json()
        == state()
        == {"status": "live", "reopenUntil": None}
    )
    assert change("reopen", "show").status_code == 200
    assert change("unpublish", "hide").json() == hidden
    assert public.get(VISITOR).json() == before
    assert len(control.get(SITE + "/releases", headers=h).json()) == 1


@pytest.mark.parametrize("elapsed", [1, 7 * 86400])
def test_republish_after_unpublish(clients, monkeypatch, elapsed):
    from datetime import datetime
    from types import SimpleNamespace

    control, public = clients
    monkeypatch.setenv("GRIGO_ROLE", "be2")
    body = {"jobId": A["jobId"], "revision": 1, "spec": A["spec"]}
    now = 1700000000
    monkeypatch.setattr(
        releases, "time", SimpleNamespace(time=lambda: now, sleep=lambda _: None)
    )
    assert (
        control.post(
            SITE + "/releases", headers=headers("first"), json=body
        ).status_code
        == 202
    )
    hidden = control.post(SITE + "/unpublish", headers=headers("hide")).json()
    assert datetime.fromisoformat(hidden["reopenUntil"]).timestamp() == now + 7 * 86400
    now += elapsed
    if elapsed == 7 * 86400:
        assert (
            control.post(SITE + "/reopen", headers=headers("late")).status_code == 409
        )
        assert (
            control.post(SITE + "/unpublish", headers=headers("again")).json() == hidden
        )
    assert public.get(VISITOR).status_code == 503
    body["revision"] = 2
    assert (
        control.post(SITE + "/releases", headers=headers("new"), json=body).status_code
        == 202
    )
    assert public.get(VISITOR).json()["spec"] == body["spec"]


@pytest.mark.parametrize("first", [True, False])
def test_unpublish_cancels_pending(clients, monkeypatch, first):
    control, public = clients
    body = draft(control, "first")
    if not first:
        control.post(SITE + "/releases", headers=headers("initial"), json=body)
        body["revision"] += 1
    finish = releases.finish_publish
    monkeypatch.setattr(releases, "finish_publish", lambda *_: None)
    request = control.post(
        SITE + "/releases", headers=headers("pending"), json=body
    ).json()["requestId"]
    assert control.post(SITE + "/unpublish", headers=headers("hide")).status_code == 200
    finish(A["siteId"], request)
    result = control.get(SITE + "/releases/" + request, headers=headers("read")).json()
    assert result["status"] == "failed" and result["errorCode"] == "PUBLISH_CANCELLED"
    assert public.get(VISITOR).status_code == (404 if first else 503)


@pytest.mark.parametrize("state", ["expired", "cancelled", "different-target", "legacy"])
def test_local_retry_cannot_revive_or_redirect_an_approval(clients, monkeypatch, state, tmp_path):
    control, public = clients
    for name in ("GRIGO_PUBLISH_STACK", "GRIGO_PUBLISH_DIR", "GRIGO_CONTROL_ORIGIN"):
        monkeypatch.delenv(name, raising=False)
    body = draft(control, "first")
    scheduled = []
    monkeypatch.setattr(releases, "finish_publish", lambda *args: scheduled.append(args))
    url, key = SITE + "/releases", headers("pending")
    accepted = control.post(url, headers=key, json=body).json()
    request_id = accepted["requestId"]
    assert scheduled == [(A["siteId"], request_id)]
    monkeypatch.setattr(releases, "LOCAL_PUBLISHER", "after-restart")
    if state == "cancelled":
        assert control.post(SITE + "/unpublish", headers=headers("hide")).status_code == 200
    elif state == "different-target":
        monkeypatch.setenv("GRIGO_PUBLISH_DIR", str(tmp_path))
    else:
        with db() as conn:
            snapshot = get(conn, A["siteId"], "release-input", request_id)
            if state == "expired":
                snapshot["deadline"] = 0
            else:
                del snapshot["localPublisher"]
            put(conn, A["siteId"], "release-input", request_id, snapshot)
    assert control.post(url, headers=key, json=body).json() == accepted
    assert len(scheduled) == 1
    assert public.get(VISITOR).status_code == 404
    result = control.get(url + "/" + request_id, headers=headers("read")).json()
    if state in ("expired", "cancelled"):
        assert result["errorCode"] == ("PUBLISH_TIMEOUT" if state == "expired" else "PUBLISH_CANCELLED")
    else:
        assert result == accepted


def test_failed_republish_keeps_site_hidden(clients, monkeypatch):
    control, public = clients
    body = draft(control, "initial")
    control.post(SITE + "/releases", headers=headers("initial"), json=body)
    hidden = control.post(SITE + "/unpublish", headers=headers("hide")).json()
    body["revision"] += 1
    finish = releases.finish_publish
    monkeypatch.setattr(releases, "finish_publish", lambda *_: None)
    request = control.post(
        SITE + "/releases", headers=headers("new"), json=body
    ).json()["requestId"]
    with db() as conn:
        snapshot = get(conn, A["siteId"], "release-input", request)
        snapshot["specHash"] = "0" * 64
        put(conn, A["siteId"], "release-input", request, snapshot)
    finish(A["siteId"], request)
    assert control.get(SITE + "/publication", headers=headers("read")).json() == hidden
    assert public.get(VISITOR).status_code == 503
    assert control.post(SITE + "/reopen", headers=headers("show")).status_code == 200
    assert public.get(VISITOR).json()["spec"] == body["spec"]


def test_restore_pre_history_b_uses_original_v1(clients):
    control, public = clients
    legacy = json.loads((ROOT / "fixtures/legacy-b.json").read_text(encoding="utf8"))
    site = "founder-b"
    path = f"/v1/sites/{site}/releases"
    auth = headers("old-v2", "b")
    with db() as conn:
        put(
            conn,
            site,
            "active",
            "current",
            {"siteId": site, "releaseId": "v2", "spec": legacy["v2"]},
        )
    first = control.get(path, headers=auth).json()[1]
    assert first["specHash"] == releases.spec_hash(legacy["v1"])
    preview = control.get(path + "/1/preview", headers=auth, params={"targetHash": first["specHash"]})
    assert preview.json() == {"spec": legacy["v1"], "pages": []}
    body = {
        "expectedGeneration": 2,
        "targetGeneration": 1,
        "targetHash": first["specHash"],
    }
    assert control.post(path, headers=auth, json=body).status_code == 202
    restored = public.get("/sites/" + site).json()
    assert restored["releaseId"] == "v3"
    assert restored["spec"] == legacy["v1"]

    # Reissue the matching proposal against the restored page, not the latest demo.
    report = control.get(f"/v1/sites/{site}/report", headers=auth).json()
    proposal = control.get(
        f"/v1/sites/{site}/reports/{report['reportId']}/proposal", headers=auth
    ).json()
    assert proposal["baseRelease"] == report["baseRelease"] == "v3"
    assert proposal["current"] == restored["spec"]
    assert proposal["candidate"] == legacy["v2"]
    assert proposal["prepared"] is True
    fresh = {k: proposal[k] for k in ("proposalId", "candidateHash", "baseRelease")}
    redesigned = json.loads((ROOT / "fixtures/requests.json").read_text("utf8"))["publishB"]
    for bad in (
        {**redesigned, "baseRelease": "v3"},
        {**fresh, "baseRelease": "v1"},
        {**fresh, "candidateHash": "0" * 64},
    ):
        assert control.post(path, headers=headers("invalid", "b"), json=bad).status_code == 409
    assert public.get("/sites/" + site).json() == restored
    key = headers("apply-legacy", "b")
    receipt = control.post(path, headers=key, json=fresh)
    assert receipt.status_code == 202
    assert control.post(path, headers=key, json=fresh).json() == receipt.json()
    assert public.get("/sites/" + site).json() == {
        "collect": True,
        "login": True, "siteId": site, "releaseId": "v4", "spec": legacy["v2"]
    }
    assert control.get(
        f"/v1/sites/{site}/reports/{report['reportId']}/proposal", headers=auth
    ).json() == proposal
