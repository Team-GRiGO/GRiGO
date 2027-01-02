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
from test_sections import page, select_photo  # noqa: F401

from packages import incidents, stock_photos
from packages.local import db
from packages.local import get as stored
from packages.release_delivery import ReleaseEvent, apply, checksum
from packages.sitespec import ROOT as PROJECT
from packages.sitespec import A, B, release_hash
from packages.split_runtime import active_page, session
from workers.ai import provider
from workers.checks import main as checks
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
    assert post("/reopen", "while-restoring").status_code == 409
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


@pytest.mark.parametrize("additional", [False, True])
def test_reopen_rechecks_stock_photos_before_switch(routed, page, tmp_path, monkeypatch, additional):  # noqa: F811
    monkeypatch.setattr(stock_photos, "ROOT", tmp_path)
    photo = tmp_path / "apps/studio/public/sections/photos/stock_reviewed.webp"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"reviewed")
    lock = {"photos": {"count": 1}}
    (tmp_path / "components.lock.json").write_text(json.dumps(lock))
    receipt = tmp_path / ".local-data/component-release.json"
    receipt.parent.mkdir()
    files = {"photos/" + photo.name: hashlib.sha256(photo.read_bytes()).hexdigest()}
    approved = json.dumps({"lock": lock, "web": {"studio": files}})
    receipt.write_text(approved)

    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.setattr(provider, "generate", lambda *args, **kwargs: deepcopy(page))
    select_photo({"spec": page}, "asset_stock_reviewed")
    job = post("/generations", "draft", {"prompt": A["prompt"]}).json()["jobId"]
    result = get("/generations/" + job)
    assert result["status"] == "succeeded"
    home = {key: result[key] for key in ("jobId", "revision", "spec")}
    other = extra()
    if additional:
        assert post("/draft", "save", home | {"version": get("/draft")["version"]}).status_code == 200
        other["spec"] = deepcopy(home["spec"])
        del home["spec"]["blocks"][2]  # The stock card remains only on /about.
    path = submit("send", home | {"slug": "gallery", "pages": [other], "pagesVersion": 0})
    assert run(routed) == (1, 0)
    released = get(path)
    assert released["status"] == "live"
    assert post("/unpublish", "close").json()["status"] == "unpublished"
    opened = post("/reopen", "open").json()
    assert opened["status"] == "live"
    closed = post("/unpublish", "pause").json()
    assert closed["status"] == "unpublished"

    receipt.write_text("{}")
    assert post("/reopen", "open").json() == opened
    assert get("/publication") == closed
    rename = {"slug": "another"}
    denied = post("/reopen", "retry", rename)
    assert denied.status_code == 503 and denied.json()["detail"] == "STOCK_PHOTO_CHECK_FAILED"
    receipt.write_text(approved.replace("stock_reviewed", "stock_other"))
    denied = post("/reopen", "retry", rename)
    detail = "STOCK_PHOTO_UNAVAILABLE" + (":about:3" if additional else "")
    assert denied.status_code == 409 and denied.json()["detail"] == detail
    assert get("/publication") == closed and get("/domains")["primary"] == "gallery"
    assert public.get("/hosts/another").status_code == 404
    for route in (PAGE, "/hosts/gallery/about"):
        assert public.get(route).json() == {"errorCode": "SITE_UNPUBLISHED"}

    receipt.write_text(approved)
    assert post("/reopen", "retry", rename).json()["status"] == "live"
    assert public.get("/hosts/another/about").json()["releaseId"] == released["releaseId"]
    assert len(get("/releases")) == 1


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


@pytest.mark.parametrize("already_live", [False, True])
def test_unpublish_fences_a_pending_release_even_after_restart(routed, already_live):
    if already_live:
        old = submit("old", draft(control, "old") | {"slug": "original"})
        assert run(routed) == (1, 0)
        version = get(old)["releaseId"]
    body = draft(control, "next") | {"slug": "pending-alias"}
    pending = submit("queued", body)
    request = get(pending)["requestId"]
    with psycopg.connect(routed["control"]) as raw:
        payload, digest = raw.execute(
            "SELECT payload,digest FROM grigo_delivery.outbox WHERE request_id=%s", (request,),
        ).fetchone()
    assert post("/reopen", "premature").status_code == 409
    stop = post("/unpublish", "stop")
    assert stop.status_code == 200, stop.text
    assert stop.json()["status"] == ("unpublished" if already_live else "never")
    assert get(pending)["errorCode"] == "PUBLISH_CANCELLED"
    assert public.get(PAGE).status_code == (503 if already_live else 404)
    with db() as conn:
        assert stored(conn, "studio", "edge-reservation", "pending-alias") is None
    if already_live:
        assert post("/reopen", "again").status_code == 200
        assert public.get(PAGE).json()["releaseId"] == version
    # Even a worker that fetched this event before the stop must not switch.
    from packages.release_delivery import Withdrawn

    with target_worker("live") as worker, pytest.raises(Withdrawn):
        apply(worker, ReleaseEvent.model_validate(payload), digest, target="live")
    assert run(routed) == (0, 0)
    with psycopg.connect(routed["control"]) as raw:
        assert raw.execute(
            "SELECT delivered,last_error FROM grigo_delivery.outbox WHERE request_id=%s", (request,),
        ).fetchone() == (False, "Withdrawn")
    assert public.get("/hosts/pending-alias").status_code == 404
    latest = submit("new", body)
    assert post("/unpublish", "stop").json() == stop.json()
    assert get(latest)["status"] == "pending"
    assert run(routed) == (1, 0)
    assert public.get("/hosts/pending-alias").json()["releaseId"] == get(latest)["releaseId"]


def test_unpublish_after_target_commit_before_acknowledgement(routed):
    pending = submit("queued", draft(control, "next") | {"slug": "published"})
    with psycopg.connect(routed["control"]) as raw:
        payload, digest = raw.execute("SELECT payload,digest FROM grigo_delivery.outbox").fetchone()
    with target_worker("live") as worker:
        apply(worker, ReleaseEvent.model_validate(payload), digest, target="live")
    assert get(pending)["status"] == "pending"
    assert public.get(PAGE).status_code == 200
    closed = post("/unpublish", "stop")
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "unpublished"
    assert get(pending)["status"] == "live"
    assert run(routed) == (1, 0)
    assert public.get("/hosts/published").status_code == 503
    assert len(get("/releases")) == 1
    assert post("/reopen", "resume").json()["status"] == "live"
    assert public.get(PAGE).json()["releaseId"] == get(pending)["releaseId"]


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


def test_split_checks_pause_reopen_and_stale_receipts(routed, monkeypatch):
    # Keep dueAt identical across a pause/reopen to exercise the check identity.
    monkeypatch.setattr(incidents, "now", lambda: 1_800_000_000.0)
    monkeypatch.setattr(checks, "browse", lambda *_: ["PAGE_UNAVAILABLE"])
    one = submit("first", draft(control, "first"))
    assert run(routed) == (1, 0) and get(one)["status"] == "live"
    with db() as conn:
        in_flight = incidents.due(conn)[0]
    paused = post("/unpublish", "pause").json()
    assert paused["status"] == "unpublished"
    checks.check_page(*in_flight)
    checks.run_once()
    with db() as conn:
        assert stored(conn, SITE, "publication", "reopenUntil")
        assert stored(conn, SITE, incidents.CHECK, "1")["status"] == "void"
        assert incidents.incidents(conn) == []
    assert post("/reopen", "resume").json()["status"] == "live"
    checks.check_page(*in_flight)
    with db() as conn:
        assert stored(conn, SITE, "publication", "reopenUntil") is None
        assert stored(conn, SITE, incidents.CHECK, "1")["failures"] == 0
        assert incidents.incidents(conn) == []
    checks.run_once()
    with db() as conn:
        assert incidents.open_incident(conn, SITE)["status"] == "checking"
    assert post("/unpublish", "again").status_code == 200
    with db() as conn:
        [closed] = incidents.incidents(conn)
        assert (closed["status"], closed["reason"]) == ("closed", "UNPUBLISHED")
        assert closed["events"][-1]["kind"] == "unpublished"
    assert post("/reopen", "again-open").status_code == 200
    two = submit("second", draft(control, "second"))
    assert run(routed) == (1, 0)
    latest = get(two)["releaseId"]
    checks.run_once()
    with db() as conn:
        incident = incidents.open_incident(conn, SITE)
        assert incident["releaseId"] == latest
    # The HTTP receipt stays the same. It cannot pause or clear the later check.
    assert post("/unpublish", "pause").json() == paused
    assert public.get(PAGE).json()["releaseId"] == latest
    with db() as conn:
        assert stored(conn, SITE, "publication", "reopenUntil") is None
        assert incidents.open_incident(conn, SITE) == incident


def test_split_checker_observes_target_even_before_control_records_stop(routed, monkeypatch):
    request = submit("publish", draft(control, "first"))
    assert run(routed) == (1, 0) and get(request)["status"] == "live"
    with db() as conn:
        in_flight = incidents.due(conn)[0]
    # The target committed and the control acknowledgement was lost.
    with psycopg.connect(routed["live"]) as raw:
        raw.execute("UPDATE grigo_delivery.active SET reopen_until=1 WHERE site_id=%s", (SITE,))
    with monkeypatch.context() as visitor_only, db() as conn:
        visitor_only.delenv("GRIGO_TEST_VISIBILITY_OWNER_LIVE_URL")
        assert incidents.moved(conn, SITE, in_flight[1]) == "UNPUBLISHED"
    calls = []
    monkeypatch.setattr(checks, "browse", lambda site, _: calls.append(site) or ["PAGE_UNAVAILABLE"])
    checks.run_once()
    assert calls == []
    checks.check_page(*in_flight)
    with db() as conn:
        assert incidents.incidents(conn) == []
        assert stored(conn, SITE, incidents.CHECK, "1")["status"] == "void"


@pytest.fixture
def approved_restore(routed, monkeypatch):
    from test_admin import COGNITO_SETTINGS
    from test_incidents import URL, sign_in

    for key, value in COGNITO_SETTINGS.items():
        monkeypatch.setenv(key, value)
    operator = TestClient(control_app)
    sign_in(operator)

    def incident():
        response = operator.get(URL)
        assert response.status_code == 200, response.text
        [found] = response.json()["incidents"]
        return found

    clock = [1_800_000_000.0]
    monkeypatch.setattr(incidents, "now", lambda: clock[0])
    monkeypatch.setattr(checks, "browse", lambda *_: [])
    # The seeded B site is a healthy comparison for A's broken generation.
    history = control.get("/v1/sites/founder-b/releases", headers=headers("read", "b")).json()
    with db() as conn:
        incidents.queue_check(conn, B["siteId"], 1, B["baseRelease"], history[0]["specHash"])
    one = submit("first", draft(control, "first"))
    assert run(routed) == (1, 0) and get(one)["status"] == "live"
    checks.run_once()
    two = submit("second", draft(control, "second"))
    assert run(routed) == (1, 0) and get(two)["status"] == "live"
    monkeypatch.setattr(checks, "browse", lambda site, _: ["BLOCK_MISSING"] if site == SITE else [])
    checks.run_once()
    clock[0] += incidents.RETRY
    checks.run_once()
    failure = incident()
    assert failure["status"] == "awaiting_approval" and failure["generation"] == 2
    approved = operator.post(
        f"{URL}/{failure['id']}/restore", json={"version": failure["version"]},
        headers={"Idempotency-Key": "restore"},
    )
    assert approved.status_code == 200, approved.text
    waiting = approved.json()
    assert waiting["status"] == "restoring"
    return clock, incident, waiting


@pytest.mark.parametrize("healthy, feed_first", [(True, False), (False, True)])
def test_split_incident_survives_delivery_before_restore_receipt(
    routed, monkeypatch, approved_restore, healthy, feed_first,
):
    clock, incident, waiting = approved_restore
    assert run(routed) == (1, 0)
    assert public.get(PAGE).json()["spec"]["blocks"][0]["text"] == "first"
    # Reading either the feed or the checks must not confuse the switch with
    # a different publication while control still shows the old generation.
    if feed_first:
        monkeypatch.delenv("GRIGO_TEST_VISIBILITY_OWNER_LIVE_URL")
        assert incident() == waiting
    clock[0] += incidents.WATCH
    checks.run_once()
    assert incident() == waiting
    with db() as conn:
        assert stored(conn, SITE, incidents.CHECK, "2")["status"] == "void"
    assert get("/releases/" + waiting["restoreRequestId"])["status"] == "live"
    assert incident()["restoredGeneration"] == 3
    if healthy:
        monkeypatch.setattr(checks, "browse", lambda *_: [])
    checks.run_once()
    if not healthy:
        clock[0] += incidents.RETRY
        checks.run_once()
    result = incident()
    assert result["id"] == waiting["id"]
    assert (result["status"], result["reason"]) == (
        ("closed", "RECOVERED") if healthy else ("manual", "RESTORE_FAILED")
    )
    assert [event["kind"] for event in result["events"]].count("restore_published") == 1


@pytest.mark.parametrize(("error", "code", "retries"), [
    ("AddressTaken", "DOMAIN_TAKEN", ()),
    ("ImageUnavailable", "SITE_IMAGE_UNAVAILABLE", ("ImageRetry", "ImageRetry2")),
])
def test_split_terminal_restore_failure_visible_without_owner_poll(
    routed, monkeypatch, approved_restore, error, code, retries,
):
    from packages import release_delivery

    _, incident, waiting = approved_restore
    request = waiting["restoreRequestId"]

    def reject(_runtime, event, _digest, *, target):
        assert event.request_id == request and target == "live"
        raise getattr(release_delivery, error)()

    # Keep real worker retry and terminal transitions, simulating only the
    # target rejection. The operator is the first reader after each attempt.
    monkeypatch.setattr(release_delivery, "apply", reject)
    for retry in retries:
        assert run(routed) == (0, 1)
        assert incident() == waiting
        with psycopg.connect(routed["control"]) as raw:
            assert raw.execute(
                "UPDATE grigo_delivery.outbox SET next_attempt_at=clock_timestamp() "
                "WHERE request_id=%s AND last_error=%s AND NOT delivered", (request, retry),
            ).rowcount == 1
    assert run(routed) == (0, 1)
    failed = incident()
    assert (failed["id"], failed["status"], failed["reason"]) == (waiting["id"], "manual", "RESTORE_FAILED")
    assert failed["restoredGeneration"] is None and failed["events"][-1]["kind"] == "restore_failed"
    assert run(routed) == (0, 0) and incident() == failed
    with db() as conn:
        outcome = stored(conn, SITE, "release", request)
        assert outcome == {"requestId": request, "status": "failed", "errorCode": code}
        assert stored(conn, SITE, "release-generation", "current") == 2
    assert public.get(PAGE).json()["releaseId"] == waiting["releaseId"]
    assert get("/releases/" + request) == outcome


def test_split_b_baseline_is_virtual_and_closed_rows_stay_private(routed):
    site = B["siteId"]
    path, visitor = "/v1/sites/" + site, "/sites/" + site
    auth = headers("b-v2", "b")
    with psycopg.connect(routed["live"]) as raw:
        raw.execute("DELETE FROM grigo_delivery.active WHERE site_id=%s", (site,))
    first = public.get(visitor).json()
    assert first["spec"] == B["current"] and first["releaseId"] == B["baseRelease"]
    assert public.get(visitor + "/pages").json()["pages"] == []
    assert public.get("/hosts/" + site).status_code == 404
    assert control.get(path + "/publication", headers=auth).json()["status"] == "live"
    with psycopg.connect(routed["live"]) as raw:
        assert active_page(raw, site)["releaseId"] == B["baseRelease"]
        assert not raw.execute("SELECT 1 FROM grigo_delivery.active WHERE site_id=%s", (site,)).fetchone()
    body = json.loads((PROJECT / "fixtures/requests.json").read_text(encoding="utf8"))["publishB"]
    request = control.post(path + "/releases", headers=auth, json=body)
    assert request.status_code == 202 and public.get(visitor).json() == first
    assert run(routed) == (1, 0)
    assert control.post(path + "/releases", headers=auth, json=body).json() == request.json()
    history = control.get(path + "/releases", headers=auth).json()
    assert [entry["generation"] for entry in history] == [2, 1]
    assert public.get(visitor).json()["releaseId"] == history[0]["releaseId"] == B["expectedRelease"]
    with psycopg.connect(routed["live"]) as raw:
        raw.execute("UPDATE grigo_delivery.active SET reopen_until=1 WHERE site_id=%s", (site,))
        assert active_page(raw, site) is None
    for route in (visitor, visitor + "/pages"):
        response = public.get(route)
        assert response.status_code == 503 and response.json() == {"errorCode": "SITE_UNPUBLISHED"}
    assert control.get(path + "/publication", headers=auth).json()["status"] == "unpublished"
