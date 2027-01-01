"""Crash the publisher process against SQLite, a file-backed fake KVS and static snapshots."""

import json
import multiprocessing
import os
import sys
import time

import pytest
import releases
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime

from packages import edge_recovery
from packages import publish_assets as assets
from packages.local import db, get, put
from packages.sitespec import A

SITE = "founder-a"
ROOT = "/v1/sites/" + SITE
HEADERS = {"Authorization": "Bearer dev-a"}


def mount_edge(patch, root):
    """Keep the edge outside the process that will die with an open DB transaction."""
    patch.setenv("GRIGO_DATA", str(root / "studio"))
    patch.setenv("GRIGO_PUBLISH_STACK", "isolated-test")
    patch.setenv("GRIGO_PUBLISH_DIR", str(root / "runtime"))
    patch.setenv("GRIGO_PUBLISH_DELAY", "0")
    patch.setenv("GRIGO_DELAY", "0")
    patch.setenv("GRIGO_ROLE", "all")
    patch.setenv("GRIGO_STORAGE", "sqlite")
    patch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    path = root / "store.json"

    def store(action, **args):
        revision, live = json.loads(path.read_text())
        if action == "describe-key-value-store":
            return {"ETag": str(revision)}
        if action == "get-key":
            key = args["Key"]
            return {"Value": live[key]} if key in live else None
        assert action == "update-keys" and args["IfMatch"] == str(revision)
        # Different sites must be able to write while the network call is in progress.
        with db(wait=0.1) as conn:
            put(conn, "another-site", "probe", str(revision), True)
        live.update({row["Key"]: row["Value"] for row in args.get("Puts", [])})
        for row in args.get("Deletes", []):
            del live[row["Key"]]
        path.write_text(json.dumps([revision + 1, live]))

    def save(_client, _bucket, name, content):
        if name.startswith("public/"):
            (root / name.split("/")[-1]).write_bytes(content)

    patch.setattr(assets, "_store", store)
    patch.setattr(assets, "_aws", lambda: ({"Bucket": "unused", "Domain": "test.invalid"}, None, None))
    patch.setattr(assets, "_records", assets._aliases)
    patch.setattr(assets, "_verify_or_upload", save)


def crash_before_commit(root, request):
    with pytest.MonkeyPatch.context() as patch:
        mount_edge(patch, root)
        # archive() runs after the edge switch, before the activation transaction commits.
        patch.setattr(releases, "archive", lambda *args, **kwargs: os._exit(77))
        releases.finish_publish(SITE, request)


def test_interrupted_release_replayed_once_after_manual_recovery(tmp_path, monkeypatch, capsys):
    mount_edge(monkeypatch, tmp_path)
    store = tmp_path / "store.json"
    store.write_text("[0, {}]")
    runtime_dir = tmp_path / "runtime"
    (runtime_dir / "_next/static").mkdir(parents=True)
    (runtime_dir / "_next/static/app.js").write_text('fetch("/__published.json")')
    (runtime_dir / "index.html").write_text('<html><body><script src="/_next/static/app.js"></script></body></html>')
    owner, visitor = TestClient(app, headers=HEADERS), TestClient(runtime)
    history = ROOT + "/releases"

    def post(url, key, body):
        return owner.post(url, headers={"Idempotency-Key": key}, json=body)

    def draft(slug):
        assert post(ROOT + "/generations", slug, {"prompt": A["prompt"]}).status_code == 202
        saved = owner.get(ROOT + "/draft").json()
        return dict(slug=slug, **{key: saved[key] for key in ("jobId", "spec", "revision")})

    def edge_page(slug):
        pointer = json.loads(assets._pointer(slug))
        return json.loads((tmp_path / (pointer["data"] + ".json")).read_bytes())

    def inspect():
        monkeypatch.setattr(sys, "argv", ["edge_recovery", SITE, "--check"])
        edge_recovery.main()
        return capsys.readouterr().out.strip()

    assert post(history, "first", draft("old-name")).status_code == 202
    initial = owner.get(history).json()
    previous = edge_page("old-name")
    assert len(initial) == 1 and previous["releaseId"] == initial[0]["releaseId"]
    body = draft("new-name")
    body.update(pages=[{"path": "more", "title": "More", "spec": body["spec"]}], pagesVersion=0)
    with monkeypatch.context() as patch:
        patch.setattr(releases, "finish_publish", lambda *_: None)
        receipt = post(history, "interrupted", body).json()
    request = receipt["requestId"]
    status_url = history + "/" + request
    child = multiprocessing.get_context("spawn").Process(target=crash_before_commit, args=(tmp_path, request))
    child.start()
    child.join(45)
    if child.is_alive():
        child.terminate()
        child.join()
    assert child.exitcode == 77
    assert edge_page("new-name") == edge_page("old-name")
    assert edge_page("old-name")["releaseId"] != previous["releaseId"]
    assert owner.get(history).json() == initial
    assert inspect() == "state=waiting"
    now = time.time() + edge_recovery.GRACE + 1
    monkeypatch.setattr(time, "time", lambda: now)
    assert inspect() == "state=target"
    assert post(history, "interrupted", body).json() == receipt
    assert owner.get(status_url).json()["status"] == "pending"
    assert json.loads(store.read_text())[0] == 2

    edge_recovery.recover(SITE)
    assert inspect() == "state=idle"
    assert assets._pointer("new-name") is None
    assert edge_page("old-name") == previous
    assert post(history, "interrupted", body).json() == receipt
    assert owner.get(status_url).json()["errorCode"] == "PUBLISH_FAILED"
    assert owner.get(history).json() == initial

    # A fresh approval is necessary. Retrying that new key must not add a generation.
    retry = post(history, "approved-again", body).json()
    assert post(history, "approved-again", body).json() == retry
    result = owner.get(history + "/" + retry["requestId"]).json()
    latest, original = owner.get(history).json()
    assert original == initial[0] and latest["generation"] == 2
    assert latest["requestId"] == retry["requestId"]
    for slug in ["old-name", "new-name"]:
        snapshot = edge_page(slug)
        page = visitor.get("/hosts/" + slug + "/more").json()
        assert page["releaseId"] == latest["releaseId"] == result["releaseId"] == snapshot["releaseId"]
        assert page["spec"] == snapshot["pages"][0]["spec"]
    assert json.loads(store.read_text())[0] == 4

    assert post(ROOT + "/unpublish", "off", {}).status_code == 200
    assert visitor.get("/hosts/old-name").status_code == 503
    assert post(ROOT + "/reopen", "on", {}).status_code == 200
    assert edge_page("old-name") == edge_page("new-name") == snapshot
    with db() as conn:
        assert all(get(conn, "another-site", "probe", str(n)) for n in range(6))


@pytest.mark.parametrize("fault", [
    "alias", "reservation", "generation", "owner", "partial", "changed-during-read", "stale-etag",
])
def test_uncertain_rollback_never_clears_the_journal(monkeypatch, fault):
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "test")
    owner = assets._owner(SITE)
    target = json.dumps({"owner": owner, "data": "new"})
    old = json.dumps({"owner": "someone-else" if fault == "owner" else owner, "data": "old"})
    marker = {
        "nonce": "attempt", "stack": "test", "started": 0, "operation": "publish",
        "slugs": ["one", "two"], "originals": {"one": old, "two": None}, "target": target,
    }
    with db() as conn:
        put(conn, SITE, "edge-switch", "current", marker)
        put(conn, SITE, "release-pending", "current", "publish")
        put(conn, SITE, "release", "publish", {"status": "pending"})
        put(conn, SITE, "release-input", "publish", {"baseGeneration": 1})
        put(conn, SITE, "release-generation", "current", 2 if fault == "generation" else 1)
        put(conn, SITE, "domains", "current", ["one"])
        put(conn, "studio", "domain", "one", "someone-else" if fault == "alias" else SITE)
        put(conn, "studio", "edge-reservation", "one", SITE)
        put(conn, "studio", "edge-reservation", "two", "someone-else" if fault == "reservation" else SITE)

    def store(action, **args):
        if action == "describe-key-value-store":
            return {"ETag": "observed"}
        if action == "get-key":
            if fault == "changed-during-read":
                with db() as conn:
                    put(conn, "studio", "edge-reservation", "one", "someone-else")
            return {"Value": old if args["Key"] == "one" and fault == "partial" else target}
        assert action == "update-keys" and fault == "stale-etag"
        assert args["IfMatch"] == "observed"
        raise assets.PublishError("stale ETag")

    monkeypatch.setattr(assets, "_store", store)
    with pytest.raises((RuntimeError, assets.PublishError)):
        edge_recovery.recover(SITE)
    with db() as conn:
        assert get(conn, SITE, "edge-switch", "current") == marker
        assert get(conn, SITE, "release", "publish") == {"status": "pending"}
        assert all(get(conn, "studio", "edge-reservation", slug) for slug in marker["slugs"])


def test_check_does_not_create_an_empty_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "missing"))
    monkeypatch.setattr(sys, "argv", ["edge_recovery", SITE, "--check"])
    with pytest.raises(SystemExit) as exc:
        edge_recovery.main()
    assert exc.value.code == 1
    assert not (tmp_path / "missing").exists()
    assert str(tmp_path) not in capsys.readouterr().err


@pytest.fixture
def reservation(monkeypatch):
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "test")
    marker = {
        "nonce": "first", "stack": "test", "started": 0, "operation": "reopen",
        "slugs": ["one"], "originals": {"one": None},
        "target": json.dumps({"owner": assets._owner(SITE), "data": "private"}),
    }
    with db() as conn:
        put(conn, SITE, "edge-switch", "current", marker)
        put(conn, "studio", "edge-reservation", "one", SITE)
    return marker


@pytest.mark.parametrize("replaced", [True, False])
@pytest.mark.parametrize("switched", [True, False])
def test_stale_automatic_read_is_quiet(monkeypatch, reservation, caplog, replaced, switched):
    successor = {**reservation, "nonce": "next"} if replaced else None

    def pointer(_slug):
        # A second worker cleared the reservation, possibly followed by a new one.
        with db() as conn:
            put(conn, SITE, "edge-switch", "current", successor)
            put(conn, "studio", "edge-reservation", "one", SITE if replaced else None)
        return reservation["target"] if switched else None

    monkeypatch.setattr(assets, "_pointer", pointer)
    edge_recovery.recover(SITE, automatic=True)
    assert "EDGE_RECOVERY_REQUIRED" not in caplog.text
    with db() as conn:
        assert get(conn, SITE, "edge-switch", "current") == successor
        assert get(conn, "studio", "edge-reservation", "one") == (SITE if replaced else None)


@pytest.mark.parametrize("reason", ["changed", "target", "unexpected"])
def test_live_operation_still_alerts(monkeypatch, reservation, caplog, reason):
    if reason == "changed":
        with db() as conn:
            put(conn, "studio", "edge-reservation", "one", "different-owner")
    value = {"changed": None, "target": reservation["target"], "unexpected": "private"}[reason]
    monkeypatch.setattr(assets, "_pointer", lambda slug: value)
    edge_recovery.recover(SITE, automatic=True)
    assert f"EDGE_RECOVERY_REQUIRED site={SITE} state={reason}" in caplog.text
    assert "private" not in caplog.text
    with db() as conn:
        assert get(conn, SITE, "edge-switch", "current") == reservation


@pytest.mark.parametrize("case, message", [
    ("wait", "Wait five minutes after reservation"),
    ("alias", "Withdraw the site before releasing an alias"),
    ("uncertain", "Rollback not confirmed"),
    ("provider", "Recovery blocked (RuntimeError)"),
])
def test_cli_only_exposes_fixed_diagnostics(monkeypatch, reservation, capsys, case, message):
    def store(action, **kwargs):
        if case == "provider":
            raise RuntimeError("private upstream response")
        if action == "describe-key-value-store":
            return {"ETag": "private"}
        if action == "get-key":
            return {"Value": reservation["target"]}
        assert action == "update-keys" and case == "uncertain"

    if case == "wait":
        monkeypatch.setattr(edge_recovery.time, "time", lambda: 1)
    flags = ["--release-alias", "one"] if case == "alias" else []
    monkeypatch.setattr(sys, "argv", ["edge_recovery", SITE, *flags])
    monkeypatch.setattr(assets, "_store", store)
    with pytest.raises(SystemExit) as exc:
        edge_recovery.main()
    error = capsys.readouterr().err
    assert exc.value.code == 1
    assert message in error and "private" not in error
    with db() as conn:
        assert get(conn, SITE, "edge-switch", "current") == reservation
