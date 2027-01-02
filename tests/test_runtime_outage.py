"""F11. Exercise public HTTP without a management/AI process; never follow external redirects."""

import json
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta

import httpx
from test_forms_processes import FORM, ROOT, call, server, until

from packages.sitespec import A, B

SITE = "/sites/founder-a"
HOST = "/hosts/studio-outage"
CHECKOUT = "/trial-payments"
ORDER_KEY = {"Idempotency-Key": "buy-once"}


def prepare(control, public):
    site = control + "/v1" + SITE + "/"
    assert call(site + "generations", {"prompt": A["prompt"]}, "create")[0] == 202
    until(lambda: call(site + "draft")[0] == 200)
    _, draft = call(site + "draft")
    body = {
        "jobId": draft["jobId"], "revision": draft["revision"],
        "spec": draft["spec"] | {"form": FORM}, "slug": "studio-outage",
    }
    assert call(site + "releases", body, "approved")[0] == 202
    until(lambda: call(public + HOST)[0] == 200)
    assert "login" not in call(public + HOST)[1]
    for feature in ("customers", "forms", "booking"):
        assert call(site + feature, {"open": True})[0] == 200
    when = datetime.now(UTC) + timedelta(days=2)
    session = {
        "title": "상담", "capacity": 1,
        "startsAt": when.isoformat(), "endsAt": (when + timedelta(hours=1)).isoformat(),
    }
    assert call(site + "booking/sessions", session, "session")[0] == 201
    merchant = {"merchant": "test-1", "enabled": True, "mode": "test"}
    assert call(control + "/v1" + SITE + CHECKOUT + "/connection", merchant)[0] == 200
    return call(public + HOST)[1]


def login(client, public, provider):
    start = client.get(public + f"/auth/{provider}/start?site=founder-a")
    assert start.status_code == 307
    callback = start.headers["location"]
    assert callback.startswith(f"/auth/{provider}/callback?")
    result = client.get(public + callback)
    assert result.status_code == 307 and result.headers["location"].endswith("/?site=founder-a")
    profile = client.get(public + "/auth/me?site=founder-a").json()
    assert profile["provider"] == provider and profile["siteId"] == "founder-a"
    return profile


def order_without_reply(member, checkout, release):
    offer = member.get(checkout).json()
    kit, = (item for item in offer["items"] if item["sku"] == "kit")
    assert offer["mode"] == "test" and offer["releaseId"] == release
    assert kit["stock"] == 25 and kit["unitPrice"] == 12000
    body = {
        "sku": "kit", "quantity": 2, "expectedAmount": 24000, "currency": "KRW",
        "releaseId": release, "connection": offer["connection"], "simulate": "timeout",
    }
    placed = member.post(checkout + "/orders", json=body, headers=ORDER_KEY)
    assert placed.status_code == 200
    pending = placed.json()
    assert pending["state"] == "UNKNOWN" and pending["mode"] == "test"
    assert pending["amount"] == 24000 and pending["currency"] == "KRW"
    return body, pending


def retry_order(member, checkout, body, pending):
    orders = checkout + "/orders"
    before = member.get(checkout).json()
    assert before["last"] == pending
    assert [item["stock"] for item in before["items"] if item["sku"] == "kit"] == [23]
    assert member.post(orders, json=body, headers=ORDER_KEY).json() == pending
    changed = body | {"quantity": 1, "expectedAmount": 12000}
    assert member.post(orders, json=changed, headers=ORDER_KEY).status_code == 409
    other = member.post(orders, json=body, headers={"Idempotency-Key": "another"})
    assert other.status_code == 409 and other.json()["detail"] == "RECONCILE_FIRST"
    paid = pending | {"state": "PAID"}
    for _ in range(2):
        assert member.post(checkout + "/reconcile", headers=ORDER_KEY).json() == paid
        assert member.post(orders, json=body, headers=ORDER_KEY).json() == paid
    offer = member.get(checkout).json()
    assert offer["last"] == paid
    assert [item["stock"] for item in offer["items"] if item["sku"] == "kit"] == [23]
    return paid


def test_public_work_survives_control_outage_and_runtime_restart(tmp_path):
    with httpx.Client(trust_env=False, follow_redirects=False) as member:
        with server("runtime", tmp_path, trial_payments=True) as public:
            with server("control", tmp_path, trial_payments=True) as control:
                page = prepare(control, public)

            # No founder token, API process, or AI task runner. The runtime's
            # outbound socket attempts are counted even if it ignores failures.
            down = time.monotonic()
            site = public + SITE
            assert member.get(public + HOST).json() == page
            assert page == member.get(site).json() | {"pages": []}
            assert page["login"] and page["collect"]
            event = {"consent": True, "type": "visit", "eventId": "new", "visitorId": "guest", "releaseId": page["releaseId"]}
            assert member.post(site + "/events", json=event).status_code == 204
            assert member.get(site + "/bookings").status_code == 401
            profile = login(member, public, "google")
            session, = member.get(site + "/booking").json()["sessions"]
            assert session["left"] == 1
            submission = {"formVersion": page["formVersion"], "answers": {"email": "visit@example.org"}, "consent": True}
            booking = {
                "sessionId": session["sessionId"], "sessionVersion": session["sessionVersion"],
                "answers": {"name": "테스트", "phone": "010-0000-0000"}, "consent": True,
            }
            forms_key, booking_key = {"Idempotency-Key": "submit"}, {"Idempotency-Key": "book"}
            sent = member.post(site + "/submissions", headers=forms_key, json=submission)
            booked = member.post(site + "/bookings", headers=booking_key, json=booking)
            assert sent.status_code == booked.status_code == 201
            assert booked.json()["status"] == "confirmed"
            assert member.get(site + "/bookings").json()["items"] == [booked.json()]
            order, pending = order_without_reply(member, site + CHECKOUT, page["releaseId"])

        restart = time.monotonic()
        with server("runtime", tmp_path, trial_payments=True) as public:
            site = public + SITE
            assert member.get(public + HOST).json() == page
            ready = time.monotonic()
            assert member.get(public + "/auth/me?site=founder-a").json() == profile
            assert member.get(site + "/bookings").json()["items"] == [booked.json()]
            assert member.post(site + "/events", json=event).status_code == 204
            resent = member.post(site + "/submissions", headers=forms_key, json=submission)
            rebooked = member.post(site + "/bookings", headers=booking_key, json=booking)
            assert resent.status_code == rebooked.status_code == 201
            assert resent.json() == sent.json() and rebooked.json() == booked.json()
            assert member.get(site + "/booking").json()["sessions"][0]["left"] == 0
            paid = retry_order(member, site + CHECKOUT, order, pending)
            with httpx.Client(trust_env=False, follow_redirects=False) as other:
                login(other, public, "kakao")
                assert other.get(site + "/bookings").json()["items"] == []
                assert "last" not in other.get(site + CHECKOUT).json()
                lookup = {"orderId": paid["orderId"]}
                assert other.post(site + CHECKOUT + "/reconcile", json=lookup).status_code == 404

    with server("control", tmp_path, trial_payments=True) as control:
        recovered = time.monotonic()
        site = control + "/v1" + SITE
        assert [r["submissionId"] for r in call(site + "/submissions")[1]["items"]] == [sent.json()["submissionId"]]
        assert [r["bookingId"] for r in call(site + "/bookings")[1]["items"]] == [booked.json()["bookingId"]]
        assert sum(call(site + "/report")[1]["dailyVisitors"]) == 1
        record, = call(site + CHECKOUT)[1]["orders"]
        assert all(record[key] == value for key, value in paid.items())
        assert record["formVersion"] == page["formVersion"]

    with closing(sqlite3.connect((tmp_path / "mock.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        counts = db.execute(
            "SELECT (SELECT count(*) FROM visits), (SELECT count(*) FROM submissions), (SELECT count(*) FROM bookings)"
        ).fetchone()
        assert counts == (1, 1, 1)
        assert db.execute("SELECT module, count(*) FROM module_notices GROUP BY module ORDER BY module").fetchall() == [
            ("booking", 1), ("forms", 1)
        ]
        for kind in ("trial-order", "trial-provider", "trial-ledger", "trial-outbox"):
            (row,), = db.execute("SELECT data FROM records WHERE kind=?", (kind,)).fetchall()
            event = json.loads(row)
            assert event["orderId"] == paid["orderId"] and event["mode"] == "test"
            assert event["amount"] == 24000
            if kind == "trial-provider":
                assert event["decision"] == "approved"
            if kind == "trial-outbox":
                assert event["delivery"] == "pending"
        assert db.execute("SELECT id,data FROM records WHERE kind='trial-reserved'").fetchall() == [("kit", "2")]
    attempts = len((tmp_path / "runtime-attempts").read_bytes().splitlines())
    assert attempts == 0
    print(f"F11 local control offline {recovered-down:.2f}s, runtime restart {ready-restart:.2f}s, "
          f"outbound attempts {attempts}, visits/submissions/bookings {'/'.join(map(str, counts))}, "
          "trial order UNKNOWN -> PAID, stock 25 -> 23, orders/receipts/ledger/notices 1/1/1/1")


def test_only_explicit_identical_retry_recovers_interrupted_publication(tmp_path):
    approved = json.loads((ROOT / "fixtures/requests.json").read_text("utf8"))["publishB"]
    path = "/v1/sites/founder-b/releases"
    headers = {"Authorization": "Bearer dev-b", "Idempotency-Key": "approved"}
    with server("runtime", tmp_path) as public, httpx.Client(trust_env=False) as client:
        url = public + "/sites/founder-b"
        before = client.get(url).json()
        with server("control", tmp_path, publish_delay=60) as control:
            accepted = client.post(control + path, headers=headers, json=approved)
            assert accepted.status_code == 202 and accepted.json()["status"] == "pending"
            request_id = accepted.json()["requestId"]
        assert client.get(url).json() == before
        with server("control", tmp_path) as control:
            release = control + path
            status = release + "/" + request_id
            assert client.get(status, headers=headers).json() == accepted.json()
            changed = approved | {"baseRelease": "different"}
            assert client.post(release, headers=headers, json=changed).status_code == 409
            assert client.get(url).json() == before
            for _ in range(2):
                assert client.post(release, headers=headers, json=approved).json() == accepted.json()
            until(lambda: client.get(status, headers=headers).json()["status"] == "live")
            history = client.get(release, headers=headers).json()
            assert [item["generation"] for item in history] == [2, 1]
            assert history[0]["requestId"] == request_id
            after = client.get(url).json()
            assert after["releaseId"] == B["expectedRelease"] and after["spec"] == B["candidate"]
