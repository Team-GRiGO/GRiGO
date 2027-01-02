"""#107. The owner and visitors must agree on a single delivered target."""
import os
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
import runtime
from fastapi.testclient import TestClient
from split_fixtures import connections, isolated_databases, role_accounts, split_urls  # noqa: F401
from test_booking import GOOD, add, manage
from test_customers import login, me, start
from test_customers import switch as customers
from test_visits import control, detail, public, report, send, switch

from packages.sitespec import A
from packages.split_runtime import session
from workers.release.worker import run_once

SITE, OTHER = "founder-a", "founder-b"
ROOT, PAGE = "/v1/sites/" + SITE, "/sites/" + SITE
AUTH = {"Authorization": "Bearer dev-a"}
FEATURES = (
    "customers_owner", "customers_public", "visits_owner", "visits_public",
    "booking_owner", "booking_public", "visibility_owner",
)
GRANTS = (
    "customers.sql", "customers-grants.sql", "booking-grants.sql", "visits-grants.sql", "visibility-grants.sql",
)


def visibility(action, key, owner="a"):
    headers = {"Authorization": "Bearer dev-" + owner, "Idempotency-Key": key}
    return control.post(ROOT + "/" + action, headers=headers)


def publication():
    return control.get(ROOT + "/publication", headers=AUTH).json()


def publish(urls):
    creation = control.post(ROOT + "/generations", headers=AUTH | {"Idempotency-Key": "create"},
                            json={"prompt": A["prompt"]})
    job = control.get(ROOT + "/generations/" + creation.json()["jobId"], headers=AUTH).json()
    job.pop("status")
    release = control.post(ROOT + "/releases", headers=AUTH | {"Idempotency-Key": "publish"}, json=job)
    assert release.status_code == 202
    request = ROOT + "/releases/" + release.json()["requestId"]
    assert control.get(request, headers=AUTH).json()["status"] == "pending"
    assert visibility("reopen", "before").status_code == 409
    assert public.get(PAGE).status_code == 404
    with psycopg.connect(urls["control"], autocommit=True) as worker:
        assert run_once(worker, lambda target: psycopg.connect(urls[target])) == (1, 0)
    assert control.get(request, headers=AUTH).json()["status"] == "live"
    assert publication() == {"status": "live", "reopenUntil": None}
    return public.get(PAGE).json()["releaseId"]


def test_collection_unique_aggregate_and_tenant(connected, monkeypatch):
    version = publish(connected)
    assert public.get(PAGE).json()["collect"] is True
    assert send("stale", release="gone") == 409
    with psycopg.connect(connected["live"], autocommit=True) as admin:
        admin.execute("REVOKE INSERT ON grigo_visits.visit_hours FROM grigo_visits_public")
        assert send("one", release=version) == 503
        assert admin.execute("SELECT count(*) FROM grigo_visits.visits").fetchone() == (0,)
        admin.execute("GRANT INSERT ON grigo_visits.visit_hours TO grigo_visits_public")
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda _: send("one", release=version), range(2))) == [204, 204]
    assert send("two", "v1", "click", "details", version) == 204
    assert report().json()["dailyVisitors"][-1] == 1
    assert report().json()["cta"] == {"seen": 1, "clicked": 1}
    assert detail().json()["totalVisitorDays"] == 1
    assert switch(False, owner="b").status_code == detail(owner="b").status_code == 403
    assert switch(False).json() == {"collect": False}
    assert public.get(PAGE).json()["collect"] is False
    assert send("after", release=version) == 403
    with session(OTHER, "visits", owner=True) as db:
        assert db.execute("SELECT visitor_id FROM grigo_visits.visits").fetchall() == []
        assert db.execute("SELECT site_id FROM grigo_delivery.active").fetchall() == [(OTHER,)]
    with session(SITE, "visits", owner=False) as db:
        assert db.execute("SELECT count(event_id) FROM grigo_visits.visits").fetchone() == (2,)
        for query in ("SELECT visitor_id FROM grigo_visits.visits", "UPDATE grigo_visits.settings SET is_open=true"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(query)
    with monkeypatch.context() as other:
        other.setenv("GRIGO_RUNTIME_TARGET", "sandbox")
        assert public.get(PAGE).status_code == 404
        assert send("sandbox", release=version) == 404
    assert switch(True).status_code == 200
    assert send("next", "v2", release=version) == 204
    assert detail().json()["totalVisitorDays"] == 2


def test_member_and_booking_guard(connected):
    publish(connected)
    with TestClient(runtime.app, follow_redirects=False) as browser:
        assert start(browser, SITE).status_code == 403
        assert customers(True, owner="b").status_code == 403
        assert customers(True).json() == {"open": True}
        assert public.get(PAGE).json()["login"] is True
        assert login(browser, SITE).status_code == 307
        member = me(browser, SITE)
        assert member["siteId"] == SITE and me(browser, OTHER) == {}
        pending = start(browser, SITE).headers["location"]
        with psycopg.connect(connected["live"], autocommit=True) as admin:
            admin.execute("INSERT INTO grigo_booking.settings VALUES (%s,true),(%s,true)", (SITE, OTHER))
            assert customers(False).status_code == 409
            assert me(browser, SITE) == member
            admin.execute("UPDATE grigo_booking.settings SET is_open=false WHERE site=%s", (SITE,))
        assert customers(False).json() == {"open": False}
        assert browser.get(pending).status_code == 403
        assert me(browser, SITE) == {}
        assert customers(True).status_code == 200
        assert me(browser, SITE) == member
        pending = start(browser, SITE).headers["location"]
        assert visibility("unpublish", "closed").status_code == 200
        assert start(browser, SITE).status_code == 404
        assert browser.get(pending).status_code == 404
        assert me(browser, SITE) == member
    with (session(SITE, "customers", owner=True) as db,
          pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction()):
        db.execute("SELECT answers FROM grigo_booking.bookings")


def test_unpublished_site_keeps_existing_members_own_bookings_only(connected):
    publish(connected)
    assert customers(True).status_code == 200
    assert manage("booking", {"open": True}).status_code == 200
    slot = add()
    body = {"sessionId": slot["sessionId"], "sessionVersion": slot["sessionVersion"],
            "answers": GOOD, "consent": True}
    path = PAGE + "/bookings"
    headers = {"Idempotency-Key": "first"}
    with (TestClient(runtime.app, follow_redirects=False) as member,
          TestClient(runtime.app, follow_redirects=False) as other):
        assert login(member, SITE).status_code == 307
        callback = other.get("/auth/kakao/start", params={"site": SITE}).headers["location"]
        assert other.get(callback).status_code == 307
        accepted = member.post(path, headers=headers, json=body)
        assert accepted.status_code == 201
        item = accepted.json()
        cancel = path + "/" + item["bookingId"] + "/cancel"
        assert visibility("unpublish", "closed").status_code == 200
        assert member.get(path).json() == {"items": [item], "next": None}
        assert other.get(path).json() == {"items": [], "next": None}
        assert other.post(cancel).status_code == 404
        assert other.post(path, headers=headers, json=body).status_code == 404
        assert member.post(path, headers=headers, json=body).json() == item
        assert manage("booking", {"open": False}).status_code == 200
        assert customers(False).status_code == 409
        cancelled = member.post(cancel).json()
        assert cancelled["status"] == "cancelled"
        assert member.post(cancel).json() == cancelled
        assert manage("booking/sessions").json() == [slot]
        assert customers(False).status_code == 200
        assert member.get(path).status_code == member.post(cancel).status_code == 401


def test_unpublish_retry_reopen_and_deadline(connected):
    assert publication()["status"] == "never"
    version = publish(connected)
    assert visibility("unpublish", "pause", owner="b").status_code == 403
    with psycopg.connect(connected["live"], autocommit=True) as admin:
        admin.execute("REVOKE INSERT ON grigo_delivery.visibility_receipts FROM grigo_visibility_owner")
        assert visibility("unpublish", "pause").status_code == 503
        assert public.get(PAGE).status_code == 200
        admin.execute("GRANT INSERT ON grigo_delivery.visibility_receipts TO grigo_visibility_owner")
        paused = visibility("unpublish", "pause").json()
        assert paused["status"] == "unpublished" and paused["reopenUntil"]
        assert visibility("unpublish", "pause").json() == paused == publication()
        assert visibility("reopen", "pause").status_code == 409
        assert public.get(PAGE).status_code == 503
        assert send("after", release=version) == 404
        assert visibility("reopen", "resume").json()["status"] == "live"
        assert visibility("unpublish", "pause").json() == paused
        assert public.get(PAGE).json()["releaseId"] == version
        assert send("open", release=version) == 204
        assert visibility("unpublish", "again").status_code == 200
        admin.execute("UPDATE grigo_delivery.active SET reopen_until=1 WHERE site_id=%s", (SITE,))
        assert visibility("reopen", "late").status_code == 409
        assert publication()["status"] == "unpublished"
        assert public.get(PAGE).status_code == 503


def test_feature_connection_and_target_checks(connected, monkeypatch):
    name = "GRIGO_TEST_VISITS_OWNER_LIVE_URL"
    for invalid in (connected["live"], os.environ["GRIGO_TEST_VISITS_PUBLIC_LIVE_URL"],
                    os.environ["GRIGO_TEST_VISITS_OWNER_SANDBOX_URL"], "host=192.0.2.1 dbname=other"):
        with monkeypatch.context() as bad:
            bad.setenv(name, invalid)
            assert switch(False).status_code == 503
    with psycopg.connect(connected["live"], autocommit=True) as admin:
        assert admin.execute("SELECT count(*) FROM grigo_visits.settings").fetchone() == (0,)
        admin.execute("UPDATE grigo_delivery.environment SET target='sandbox'")
        assert switch(False).status_code == 503
