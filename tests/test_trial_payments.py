from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from packages import trial_payments as pay
from packages.local import db, get, put
from packages.trial_checkout import checkout, management
from packages.trial_integration_api import management as notices

OPS = "/v1/sites/founder-a/trial-payments"
NOTICES = "/v1/sites/founder-a/trial-connections"
BUY = "/sites/founder-a/trial-payments"
OWNER = {"Authorization": "Bearer dev-a"}
LINK = {"merchant": "test-1", "mode": "test", "enabled": True}
ORDER = {
    "sku": "kit",
    "quantity": 2,
    "expectedAmount": 24000,
    "currency": "KRW",
    "releaseId": "r1",
    "connection": 1,
}


def browser(app):
    return TestClient(app, base_url="http://127.0.0.1:8001", client=("127.0.0.1", 5001))


@pytest.fixture
def shop(monkeypatch):
    monkeypatch.setenv("GRIGO_TRIAL_PAYMENTS", "1")
    for name in (
        "GRIGO_OAUTH_SECRET_ARN",
        "GRIGO_PUBLISH_STACK",
        "GRIGO_STORAGE",
        "GRIGO_SPLIT_DB_TEST",
    ):
        monkeypatch.delenv(name, raising=False)
    with db() as conn:
        put(conn, "founder-a", "active", "current", {"spec": {}, "releaseId": "r1"})
    app = FastAPI()
    app.include_router(management)
    app.include_router(checkout)
    c = browser(app)
    assert c.get(BUY).status_code == 404
    assert c.post(OPS + "/connection", json=LINK, headers=OWNER).json()["version"] == 1
    assert c.get(BUY).status_code == 200
    return c


def buy(c, key="buy", **changes):
    return c.post(
        BUY + "/orders", json=ORDER | changes, headers={"Idempotency-Key": key}
    )


def do_refund(c, oid, key, amount, lost=False, expected=0):
    return c.post(
        f"{OPS}/{oid}/refund",
        headers=OWNER | {"Idempotency-Key": key},
        json={"amount": amount, "expectedRefunded": expected, "lostResponse": lost},
    )


def count(kind):
    with db() as conn:
        return conn.execute(
            "SELECT count(*) FROM records WHERE kind=?", (kind,)
        ).fetchone()[0]


def test_older_missing_receipt_remains_recoverable_and_refundable(shop):
    lost = buy(shop, simulate="timeout").json()
    oid = lost["orderId"]
    another = browser(shop.app)
    assert another.get(BUY).status_code == 200
    for i in range(50):
        assert buy(another, f"decline-{i}", simulate="decline").json()["state"] == "FAILED"
    first = shop.get(OPS, headers=OWNER).json()
    assert len(first["orders"]) == 50
    assert all(row["state"] == "FAILED" for row in first["orders"])
    cursor = first["nextCursor"]
    assert cursor == first["orders"][-1]["orderId"]
    pending = shop.get(OPS, params={"unknownOnly": True}, headers=OWNER).json()
    assert [row["orderId"] for row in pending["orders"]] == [oid]
    assert "noticeGeneration" not in pending["orders"][0]["pending"]
    assert pending["nextCursor"] is None

    # A newer transaction must not shift the requested page. The operator
    # must still be able to resolve an old purchase after losing its cookie.
    assert buy(another, "new", simulate="decline").json()["state"] == "FAILED"
    shop.cookies.clear()
    shop.post(OPS + "/connection", json=LINK | {"merchant": "test-2"}, headers=OWNER)
    params = {"before": cursor}
    old = shop.get(OPS, params=params, headers=OWNER).json()
    assert old["orders"] == pending["orders"] and old["nextCursor"] is None
    for _ in range(2):
        assert shop.post(f"{OPS}/{oid}/reconcile", headers=OWNER).json()["state"] == "PAID"
    assert not shop.get(OPS, params={"unknownOnly": True}, headers=OWNER).json()["orders"]
    for _ in range(2):
        assert do_refund(shop, oid, "old-shop", 24000).json()["state"] == "CANCELLED"
    assert another.get(BUY).json()["items"][0]["stock"] == 25
    detail = shop.get(OPS, params={"orderId": oid}, headers=OWNER).json()
    assert detail["connection"]["merchant"] == "test-2"
    row, = detail["orders"]
    assert row["state"] == "CANCELLED" and row["merchant"] == "test-1"
    assert row["refunded"] == 24000
    assert shop.get(OPS, params=params, headers=OWNER).json()["orders"] == [row]
    assert count("trial-order") == 52
    assert count("trial-ledger") == count("trial-outbox") == 53


def test_order_cursors_handle_ties_and_never_cross_sites(shop):
    ids = [buy(shop, str(i)).json()["orderId"] for i in range(3)]
    with db() as c:
        for oid in sorted(ids, reverse=True):
            item = get(c, "founder-a", "trial-order", oid)
            put(c, "founder-a", "trial-order", oid, item | {"created": "2027-01-01T00:00:00+00:00"})
    first = shop.get(OPS, params={"limit": 2}, headers=OWNER).json()
    second = shop.get(OPS, params={"before": first["nextCursor"], "limit": 2}, headers=OWNER).json()
    assert [row["orderId"] for row in first["orders"] + second["orders"]] == sorted(ids, reverse=True)
    assert second["nextCursor"] is None
    other = {"Authorization": "Bearer dev-b"}
    other_ops = OPS.replace("founder-a", "founder-b")
    for params in ({"orderId": ids[0]}, {"before": ids[0]}):
        assert shop.get(OPS, params=params, headers=other).status_code == 403
        assert shop.get(other_ops, params=params, headers=other).status_code == 404
    assert shop.post(f"{other_ops}/{ids[0]}/reconcile", headers=other).status_code == 404
    assert shop.post(
        f"{other_ops}/{ids[0]}/refund", headers=other | {"Idempotency-Key": "foreign"},
        json={"amount": 24000, "expectedRefunded": 0},
    ).status_code == 404
    for params in ({"orderId": ids[0], "unknownOnly": True}, {"before": "bad"}, {"limit": 0}, {"limit": 51}):
        assert shop.get(OPS, params=params, headers=OWNER).status_code == 422


@pytest.mark.parametrize("refund", [False, True])
@pytest.mark.parametrize("initial, replacement, expected", [
    ("email", None, 1), ("email", "sms", 0), ("email", "email", 0), (None, "sms", 0),
    ("legacy", None, 0),
])
def test_delayed_payment_and_refund_only_notify_original_consent(
    shop, monkeypatch, refund, initial, replacement, expected,
):
    monkeypatch.setenv("GRIGO_TRIAL_CONNECTIONS", "1")
    shop.app.include_router(notices)

    def verify(kind):
        proof = shop.post(NOTICES + "/challenge", headers=OWNER, json={"channel": kind, "consent": True})
        code = proof.json()["connection"]["code"]
        assert shop.post(NOTICES + "/verify", headers=OWNER, json={"code": code}).status_code == 200

    def send(key):
        response = shop.post(
            NOTICES + "/deliver", headers=OWNER | {"Idempotency-Key": key},
            json={"scenario": "ok", "sample": False},
        )
        return response.json()["outbox"]["sent"]

    # A refund has its own consent boundary, independent of the purchase.
    if refund:
        oid = buy(shop).json()["orderId"]
    if initial:
        verify("email" if initial == "legacy" else initial)
    if refund:
        order = do_refund(shop, oid, "refund", 1000, lost=True).json()
        assert "noticeGeneration" not in order["pending"]
    else:
        order = buy(shop, simulate="timeout").json()
        oid = order["orderId"]
    assert order["state"] == "UNKNOWN"
    if initial == "legacy":
        # Restore a request created before consent generations were recorded.
        with db() as c:
            stored = get(c, "founder-a", "trial-order", oid)
            assert stored["pending"].pop("noticeGeneration")
            put(c, "founder-a", "trial-order", oid, stored)
    if replacement:
        if initial:
            assert shop.post(NOTICES + "/disconnect", headers=OWNER).status_code == 200
        verify(replacement)
    for i in range(2):
        result = shop.post(f"{OPS}/{oid}/reconcile", headers=OWNER).json()
        assert result["state"] == ("PARTIAL" if refund else "PAID")
        assert send(str(i)) == expected
    assert count("trial-notice-provider") == expected
    # No retroactive opt-in. New operations on this order use today's consent.
    assert do_refund(shop, oid, "next", 500, expected=result["refunded"]).json()["state"] == "PARTIAL"
    assert send("new") == send("retry") == expected + 1
    assert count("trial-notice-provider") == expected + 1


def test_lost_approval_replay_and_republish(shop):
    first = buy(shop, simulate="timeout").json()
    assert first["state"] == "UNKNOWN"
    assert buy(shop, key="new").status_code == 409
    assert buy(shop, simulate="timeout").json() == first
    assert shop.get(BUY).json()["items"][0]["stock"] == 23
    with db() as conn:
        put(conn, "founder-a", "active", "current", {"spec": {}, "releaseId": "r2"})
    shop.post(OPS + "/connection", json=LINK | {"merchant": "test-2"}, headers=OWNER)
    assert buy(shop, key="fresh").status_code == 409
    for _ in range(10):
        current = shop.post(BUY + "/reconcile").json()
        assert current["state"] == "PAID" and current["releaseId"] == "r1"
    assert buy(shop, simulate="timeout").json() == current
    assert count("trial-order") == count("trial-ledger") == count("trial-outbox") == 1
    assert shop.get(OPS, headers=OWNER).json()["orders"][0]["merchant"] == "test-1"
    assert browser(shop.app).post(BUY + "/reconcile").status_code == 403
    assert shop.get(OPS).status_code == 401
    assert shop.get(OPS, headers={"Authorization": "Bearer dev-b"}).status_code == 403


def test_refund_limits_query_and_reconcile(shop):
    oid = buy(shop).json()["orderId"]
    assert do_refund(shop, oid, "part", 10000).json()["state"] == "PARTIAL"
    assert do_refund(shop, oid, "part", 10000).json()["refunded"] == 10000
    assert do_refund(shop, oid, "part", 500).status_code == 409
    assert do_refund(shop, oid, "stale-tab", 1000).json()["detail"] == "REFUND_CHANGED"
    assert do_refund(shop, oid, "extra", 14001, expected=10000).status_code == 409
    assert (
        do_refund(shop, oid, "finish", 14000, True, expected=10000).json()["state"]
        == "UNKNOWN"
    )
    assert do_refund(shop, oid, "again", 500).status_code == 409
    for _ in range(2):
        assert (
            shop.post(f"{OPS}/{oid}/reconcile", headers=OWNER).json()["state"]
            == "CANCELLED"
        )
    assert count("trial-ledger") == count("trial-outbox") == 3
    assert shop.get(BUY).json()["items"][0]["stock"] == 25
    assert do_refund(shop, oid, "more", 1).status_code == 409


@pytest.mark.parametrize(
    "field,value",
    [
        ("orderId", "other"),
        ("currency", "USD"),
        ("merchant", "test-2"),
        ("connection", 2),
        ("amount", 1),
        ("refunded", -1),
        ("mode", "live"),
        ("decision", "invalid"),
    ],
)
def test_inconsistent_receipt_is_not_settled(shop, field, value):
    oid = buy(shop, simulate="timeout").json()["orderId"]
    with db() as conn:
        receipt = get(conn, "founder-a", "trial-provider", oid)
        put(conn, "founder-a", "trial-provider", oid, receipt | {field: value})
    assert shop.post(BUY + "/reconcile").status_code == 409
    assert count("trial-ledger") == count("trial-outbox") == 0
    assert shop.get(BUY).json()["last"]["state"] == "UNKNOWN"


def test_frozen_price_and_local_only(shop, monkeypatch):
    assert buy(shop, expectedAmount=1).status_code == 409
    assert buy(shop, currency="USD").status_code == 422
    assert buy(shop, quantity=True).status_code == 422
    assert buy(shop, mode="live").status_code == 422
    assert count("trial-order") == 0
    assert buy(shop, simulate="decline").json()["state"] == "FAILED"
    assert shop.get(BUY).json()["items"][0]["stock"] == 25
    assert (
        shop.post(
            OPS + "/connection", json=LINK | {"mode": "live"}, headers=OWNER
        ).status_code
        == 422
    )
    assert (
        shop.get(BUY, headers={"Origin": "https://untrusted.example"}).status_code
        == 403
    )
    assert TestClient(shop.app).get(BUY).status_code == 404
    with db() as conn:
        put(conn, "founder-a", "publication", "reopenUntil", "2099-01-01")
    assert shop.get(BUY).json()["closed"]
    assert browser(shop.app).get(BUY).status_code == 404
    assert buy(shop, key="fresh").status_code == 404
    for flag, value in (
        ("GRIGO_FOUNDER_AUTH_MODE", "oauth"),
        ("GRIGO_TRIAL_PAYMENTS", "0"),
        ("GRIGO_STORAGE", "postgres-test"),
        ("GRIGO_PUBLISH_STACK", "real"),
    ):
        with monkeypatch.context() as patch:
            patch.setenv(flag, value)
            assert shop.get(OPS, headers=OWNER).status_code == 404


def test_receipt_survives_closure_and_expired_cookie_cannot_duplicate(shop):
    original = buy(shop, "lost", simulate="timeout").json()
    shop.cookies.clear()
    assert shop.get(BUY).status_code == 200
    assert buy(shop, "lost", simulate="timeout").json()["detail"] == "VISITOR_CHANGED"
    assert count("trial-order") == 1
    assert "last" not in shop.get(BUY).json()
    order = buy(shop, "other", simulate="timeout").json()
    assert order["orderId"] != original["orderId"]
    assert (
        shop.post(
            OPS + "/connection", json=LINK | {"enabled": False}, headers=OWNER
        ).status_code
        == 200
    )
    closed = shop.get(BUY).json()
    assert closed["closed"] and closed["items"] == [] and closed["last"] == order
    assert shop.post(BUY + "/reconcile").json()["state"] == "PAID"
    assert buy(shop, "new").status_code == 404
    assert browser(shop.app).get(BUY).status_code == 404


def test_an_open_tab_keeps_its_own_receipt_and_rejects_other_buyers(shop):
    a = buy(shop, "first").json()
    b = buy(shop, "second").json()
    path = BUY + "/reconcile"
    assert a["orderId"] != b["orderId"]
    assert shop.post(path).json() == b
    lookup = {"orderId": a["orderId"]}
    assert shop.post(path, json=lookup).json() == a
    other = browser(shop.app)
    other.get(BUY)
    assert other.post(path, json=lookup).status_code == 404
    assert count("trial-order") == 2


def test_uncertain_request_does_not_return_an_unrelated_receipt(shop):
    known = buy(shop, "earlier").json()
    path = BUY + "/reconcile"
    key = {"Idempotency-Key": "interrupted"}
    assert shop.post(path, headers=key).status_code == 404
    recovered = buy(shop, "interrupted", simulate="timeout").json()
    assert recovered["orderId"] != known["orderId"]
    assert shop.post(path, headers=key).json()["state"] == "PAID"
    assert shop.post(path, headers={"Idempotency-Key": "earlier"}).json() == known
    other = browser(shop.app)
    other.get(BUY)
    assert other.post(path, headers=key).status_code == 404


def test_concurrent_same_order_reserves_once(shop):
    def repeat(_):
        with db("runtime") as c:
            return pay.place(c, "founder-a", "visitor", "once", pay.Purchase(**ORDER))[
                "orderId"
            ]

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(repeat, range(10)))) == 1
    assert shop.get(BUY).json()["items"][0]["stock"] == 23
    assert count("trial-provider") == 1
