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
    job = control.post(path, headers=headers(key.encode().hex()), json={"prompt": A["prompt"]}).json()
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
