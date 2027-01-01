"""#107. Only the approved generation and its public names leave control storage."""

import hashlib
import json
import os
from copy import deepcopy

import psycopg
import pytest
from fastapi.testclient import TestClient
from main import app as control_app
from pydantic import ValidationError
from runtime import app as runtime_app
from split_fixtures import connections, isolated_databases, role_accounts, split_urls  # noqa: F401
from test_postgres_boundaries import PROTOTYPE
from test_releases import draft, headers

from packages.release_delivery import ReleaseEvent, apply, checksum
from packages.sitespec import A, release_hash
from packages.split_runtime import session
from workers.release.worker import run_once

SITE, ROOT, PAGE = "founder-a", "/v1/sites/founder-a", "/sites/founder-a"
FEATURES = ("delivery_public", "delivery_worker", "visibility_owner", "control_api", "runtime_api")
GRANTS = ("runtime-grants.sql", "visibility-grants.sql", "delivery-grants.sql")

control, public = TestClient(control_app), TestClient(runtime_app)


@pytest.fixture
def routed(connected, monkeypatch):
    monkeypatch.setenv("GRIGO_PUBLISH_DOMAIN", "example.test")
    with psycopg.connect(connected["control"]) as raw:
        raw.execute((PROTOTYPE / "control-grants.sql").read_text(encoding="utf8"))
    return connected


def target_worker(target):
    url = os.environ[f"GRIGO_TEST_DELIVERY_WORKER_{target.upper()}_URL"]
    raw = psycopg.connect(url, autocommit=True)
    raw.execute("SET ROLE grigo_delivery_worker")
    return raw


def run(urls):
    with psycopg.connect(urls["control"], autocommit=True) as worker:
        worker.execute("SET ROLE grigo_delivery_worker")
        return run_once(worker, target_worker)


def get(path):
    return control.get(ROOT + path, headers=headers("read")).json()


def post(path, key, body=None):
    return control.post(ROOT + path, headers=headers(key), json=body)


def submit(key, body):
    pending = post("/releases", key, body)
    assert pending.status_code == 202 and pending.json()["status"] == "pending"
    return "/releases/" + pending.json()["requestId"]


def extra(path="about", title="소개"):
    return {
        "path": path, "title": title,
        "spec": {"schemaVersion": 1, "pageType": "landing", "blocks": [
            {"id": "title", "type": "heading", "text": title},
        ]},
    }


def legacy(**kwargs):
    return {
        "request_id": "old", "site_id": "founder-a", "target": "live",
        "generation": 1, "expected_generation": 0, "release_id": "old", "spec": A["spec"],
    } | kwargs


def test_delivery_legacy_digest_and_route_validation():
    event = ReleaseEvent.model_validate(legacy())
    old = event.model_dump(exclude={"pages", "slugs"}, exclude_none=True)
    serialized = json.dumps(old, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert checksum(event) == hashlib.sha256(serialized).hexdigest()
    assert event.model_dump(exclude_none=True) == old
    for invalid in (
        {"pages": [extra(), extra()]}, {"pages": [extra("assets")]},
        {"slugs": ["api"]}, {"slugs": ["a", "a"]}, {"slugs": ["../a"]}, {"slugs": ["xn--test"]},
    ):
        with pytest.raises(ValidationError):
            ReleaseEvent.model_validate(legacy(**invalid))


def test_split_routes_not_configured_and_single_page_compatible(split_urls):  # noqa: F811
    home = draft(control, "legacy")
    assert post("/releases", "chosen", {**home, "slug": "chosen"}).status_code == 501
    body = {**home, "pages": [extra()], "pagesVersion": 0}
    assert post("/releases", "pages", body).status_code == 501
    assert public.get("/hosts/chosen").status_code == 503
    request = submit("ordinary", home)
    with psycopg.connect(split_urls["control"], autocommit=True) as worker:
        assert run_once(worker, lambda target: psycopg.connect(split_urls[target])) == (1, 0)
    assert get(request)["status"] == "live"
    assert public.get(PAGE).json()["spec"] == home["spec"]


def test_delivery_address_receipt_and_isolation(routed, monkeypatch):
    body = draft(control, "first") | {"slug": "workshop", "pages": [extra()], "pagesVersion": 0}
    assert post("/releases", "reserved", body | {"slug": "api"}).status_code == 422
    assert post("/releases", "stale", body | {"pagesVersion": 3}).status_code == 409
    request = submit("first", body)
    assert submit("first", body) == request
    assert post("/releases", "first", body | {"slug": "changed"}).status_code == 409
    assert get(request)["status"] == "pending" and get("/domains")["slugs"] == []
    assert public.get("/hosts/workshop").status_code == 404
    other = control.get("/v1/sites/founder-b/domains/workshop", headers=headers("check", "b"))
    assert other.json() == {"available": False, "reason": "taken"}
    assert control.get(ROOT + request, headers=headers("read", "b")).status_code == 403
    # A newer draft must survive when the worker commits an earlier explicit page set.
    private = [extra("private", "미공개")]
    assert post("/pages", "draft", {"version": 0, "pages": private}).status_code == 200
    with psycopg.connect(routed["control"]) as raw:
        payload, digest = raw.execute("SELECT payload,digest FROM grigo_delivery.outbox").fetchone()
    event = ReleaseEvent.model_validate(payload)
    assert event.slugs == ["workshop"]
    with target_worker("live") as worker:
        # A crash after runtime commit but before acknowledgement is replayable.
        apply(worker, event, digest, target="live")
    assert get(request)["status"] == "pending"
    assert run(routed) == (1, 0) and run(routed) == (0, 0)
    assert get("/domains")["primary"] == "workshop"
    history = get("/releases")
    assert len(history) == 1 and history[0]["specHash"] == release_hash(body["spec"], body["pages"])
    receipt = get(request)
    assert receipt["publicUrl"] == "https://workshop.example.test/"
    assert get("/pages")["pages"] == private
    assert public.get("/hosts/workshop/private").status_code == 404
    home = public.get("/hosts/workshop")
    assert "no-store" in home.headers["cache-control"]
    assert home.json()["pages"] == [{"path": "about", "title": "소개"}]
    about = public.get("/hosts/workshop/about").json()
    assert about["releaseId"] == home.json()["releaseId"] == receipt["releaseId"]
    assert about["spec"] == extra()["spec"]
    assert public.get(PAGE + "/pages/about").json() == about
    assert public.get("/sites/founder-b/pages/about").status_code == 404
    with session("host:other", "delivery", owner=False) as raw:
        assert raw.execute("SELECT slug FROM grigo_delivery.addresses").fetchall() == []
        assert raw.execute("SELECT * FROM grigo_delivery.public_page").fetchall() == []
        for query in ("SELECT * FROM grigo_delivery.active", "SELECT * FROM grigo_delivery.navigation",
                      "UPDATE grigo_delivery.addresses SET site_id='other'"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), raw.transaction():
                raw.execute(query)
    monkeypatch.setenv("GRIGO_RUNTIME_TARGET", "sandbox")
    assert public.get("/hosts/workshop").status_code == 404
    assert public.get(PAGE + "/pages/about").status_code == 404
    monkeypatch.setenv("GRIGO_TEST_DELIVERY_PUBLIC_SANDBOX_URL", os.environ["GRIGO_TEST_DELIVERY_PUBLIC_LIVE_URL"])
    assert public.get("/hosts/workshop").status_code == 503


def test_delivery_restore_guards_confirmed_draft_and_pages(routed):
    first = draft(control, "first") | {"slug": "market", "pages": [extra()], "pagesVersion": 0}
    one = submit("first", first)
    assert run(routed) == (1, 0)
    assert get("/pages")["pages"] == first["pages"]
    assert get(one)["status"] == "live"
    second = draft(control, "second") | {"slug": "classes", "pages": [], "pagesVersion": get("/pages")["version"]}
    two = submit("second", second)
    assert public.get("/hosts/market/about").status_code == 200
    assert public.get("/hosts/classes").status_code == 404
    assert run(routed) == (1, 0) and get(two)["status"] == "live"
    assert public.get("/hosts/market").json()["spec"] == second["spec"]
    assert public.get("/hosts/market/about").status_code == 404
    assert get("/domains")["slugs"] == ["classes", "market"]
    saved = get("/draft")
    ref = {key: saved[key] for key in ("jobId", "revision", "version")}
    restore = {
        "expectedGeneration": 2, "targetGeneration": 1, "targetHash": get("/releases")[-1]["specHash"],
        "draft": ref,
    }
    for change in ({"expectedGeneration": 1}, {"targetHash": "0" * 64}, {"draft": ref | {"version": 99}}):
        assert post("/releases", "bad", restore | change).status_code == 409
    three = submit("restore", restore)
    assert submit("restore", restore) == three
    edit = deepcopy(saved)
    edit.pop("savedAt")
    edit["spec"]["blocks"][0]["text"] = "pending"
    assert post("/draft", "earlier", edit).status_code == 409
    draft(control, "concurrent generation")
    assert get("/draft") == saved
    assert post("/unpublish", "while-restoring").status_code == 409
    assert run(routed) == (1, 0)
    # Opening the draft without polling the original tab must acknowledge it once.
    current = get("/draft")
    assert current == saved | {"revision": saved["revision"] + 1}
    assert get(three)["status"] == "live" and submit("restore", restore) == three
    assert get("/draft") == current
    assert post("/draft", "outdated", edit).status_code == 409
    assert post("/draft", "fresh", edit | {"revision": current["revision"]}).status_code == 200
    history = get("/releases")
    assert [item["generation"] for item in history] == [3, 2, 1]
    assert history[0]["restoredFrom"] == 1
    assert get("/pages")["pages"] == []  # restoring public pages does not replace the new draft
    for alias in ("classes", "market"):
        assert public.get("/hosts/" + alias).json()["spec"] == first["spec"]
        assert public.get("/hosts/" + alias + "/about").json()["releaseId"] == history[0]["releaseId"]


def test_delivery_reopen_is_scoped_and_retry_does_not_rebind(routed):
    delivery = submit("home", draft(control, "home") | {"slug": "gallery"})
    assert run(routed) == (1, 0)
    released = get(delivery)
    assert post("/reopen", "denied", {"slug": "another"}).status_code == 409
    assert post("/unpublish", "close").json()["status"] == "unpublished"
    for route in (PAGE, PAGE + "/pages", "/hosts/gallery"):
        response = public.get(route)
        assert response.status_code == 503 and response.json() == {"errorCode": "SITE_UNPUBLISHED"}
    with session(SITE, "delivery", owner=False) as raw:
        assert raw.execute("SELECT closed,spec,pages FROM grigo_delivery.public_page").fetchall() == [
            (True, None, None)
        ]
    assert post("/reopen", "reserved", {"slug": "www"}).status_code == 422
    opened = post("/reopen", "open", {"slug": "another"})
    assert opened.json()["status"] == "live"
    assert post("/reopen", "open", {"slug": "different"}).status_code == 409
    assert post("/reopen", "open").status_code == 409
    for slug in ("another", "gallery"):
        assert public.get("/hosts/" + slug).json()["releaseId"] == released["releaseId"]
    assert post("/unpublish", "hide-again").status_code == 200
    assert post("/reopen", "change", {"slug": "gallery"}).status_code == 200
    assert post("/reopen", "open", {"slug": "another"}).json() == opened.json()
    assert get("/domains")["primary"] == "gallery"


def test_delivery_conflict_keeps_previous_version_and_is_not_retried(routed):
    request = submit("first", draft(control, "first") | {"slug": "home"})
    assert run(routed) == (1, 0)
    initial = get(request)["releaseId"]
    changed = draft(control, "next")
    conflict = submit("second", changed | {"slug": "occupied", "pages": [extra()], "pagesVersion": 0})
    # Independently seeded runtime ownership, e.g. after a lost control record.
    with psycopg.connect(routed["live"]) as raw:
        raw.execute("INSERT INTO grigo_delivery.addresses VALUES ('occupied','founder-b')")
    assert run(routed) == (0, 1)
    assert get(conflict)["errorCode"] == "DOMAIN_TAKEN"
    assert run(routed) == (0, 0)
    assert get("/domains")["primary"] == "home"
    assert public.get("/hosts/home").json()["releaseId"] == initial
    assert public.get("/hosts/home/about").status_code == 404
    assert public.get("/hosts/occupied").json()["siteId"] == "founder-b"
    next_request = submit("third", changed | {"slug": "free"})
    assert run(routed) == (1, 0) and get(next_request)["status"] == "live"
    assert len(get("/releases")) == 2
