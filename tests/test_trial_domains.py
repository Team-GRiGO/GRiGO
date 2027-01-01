"""Synthetic registrar, real mock login cookies and an isolated SQLite ledger."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier

import pytest
import trial_domains as domains
from fastapi.testclient import TestClient
from runtime import app as public

from packages.local import app_for, db, get, put
from packages.login import login_router

A = "/v1/sites/founder-a/trial-domains"
B = "/v1/sites/founder-b/trial-domains"


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_TRIAL_DOMAINS", "1")
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    for env in ("GRIGO_SPLIT_DB_TEST", "GRIGO_PUBLISH_STACK", "GRIGO_OAUTH_SECRET_ARN"):
        monkeypatch.delenv(env, raising=False)
    app = app_for("control")
    app.include_router(login_router(founder=True))
    app.include_router(domains.router)
    return app


def client(api, provider="google", site=None):
    browser = TestClient(api, base_url="http://127.0.0.1", client=("127.0.0.1", 55555), follow_redirects=False)
    if provider:
        path = f"/v1/auth/{provider}/start"
        start = browser.get(path, params={"mock_site": site} if site else {})
        assert browser.get(start.headers["location"]).status_code == 307
    return browser


def quote(browser, path=A, name="Sample.TEST"):
    response = browser.post(path + "/quotes", json={"domain": name, "years": 2})
    assert response.status_code == 201
    return response.json()


def register(browser, q, path=A, **changes):
    key = q["requestId"]
    fields = {k: q[k] for k in ("domain", "years", "amount", "renewal")}
    return browser.post(path + "/" + key + "/register", headers={"Idempotency-Key": key},
                        json={**fields, "ownerConfirmed": True, "approved": True, **changes})


def test_mock_owner_and_local_guards(api, monkeypatch):
    browser = client(api)
    assert client(api, None).get(A).status_code == 401
    assert browser.get(B).status_code == 403
    assert browser.get(A, headers={"Authorization": "Bearer dev-a"}).status_code == 401
    assert browser.get(A, headers={"Origin": "https://grigo.site"}).status_code == 403
    assert browser.get(A, headers={"Host": "grigo.site"}).status_code == 404
    assert browser.get(A).headers["cache-control"] == "no-store"
    assert all("trial-domains" not in path for path in api.openapi()["paths"])
    for flag, value in (("GRIGO_STORAGE", "rds"), ("GRIGO_AUTH_MODE", "oauth"),
                        ("GRIGO_FOUNDER_AUTH_MODE", "oauth"), ("GRIGO_TRIAL_DOMAINS", "0"),
                        ("GRIGO_PUBLISH_STACK", "blocked"), ("GRIGO_SPLIT_DB_TEST", "1")):
        with monkeypatch.context() as temp:
            temp.setenv(flag, value)
            assert browser.get(A).status_code == 404


def test_domain_approval_is_bound_to_the_named_account_and_quote(api):
    browser = client(api)
    for name in ("shop.grigo.site", "shop.com", "https://sample.test", "x.y.test", "-shop.test", "x.test/"):
        assert browser.post(A + "/quotes", json={"domain": name, "years": 1}).status_code == 422
    with db() as conn:
        put(conn, "studio", "domain", "sample", "founder-b")
    q = quote(browser)
    assert q["amount"] == 27000 and q["renewal"] == 15000 and q["domain"] == "sample.test"
    assert q["status"] == "quoted"
    for changes in ({"approved": False}, {"ownerConfirmed": False}, {"approved": 1}, {"owner": "different"}):
        assert register(browser, q, **changes).status_code == 422
    for changes in ({"amount": 1}, {"renewal": 1}, {"years": 3}, {"domain": "another.test"}):
        assert register(browser, q, **changes).status_code == 409
    another = client(api, "kakao", "founder-a")
    assert another.get(A).json() == []
    assert register(another, q).status_code == 404
    assert another.post(A + "/" + q["requestId"] + "/check").status_code == 404
    assert register(browser, q).json()["status"] == "registered"
    with db() as conn:
        assert get(conn, "studio", "domain", "sample") == "founder-b"
        assert get(conn, "studio", "domain", "sample.test") is None
        assert get(conn, "founder-a", "domains", "current") is None
        assert get(conn, "founder-a", "active", "current") is None
    assert TestClient(public).get("/hosts/sample.test").status_code == 404


def test_missed_reply_is_reconciled_without_another_registration(api):
    browser = client(api)
    q = quote(browser)
    assert register(browser, q, loseResponse=True).status_code == 504
    reloaded = client(api)
    assert reloaded.get(A).json()[0]["status"] == "checking"
    assert register(reloaded, q).json()["status"] == "checking"
    check = A + "/" + q["requestId"] + "/check"
    with domains.ledger() as conn:
        raw, = conn.execute("SELECT receipt FROM registrar").fetchone()
        changed = json.loads(raw)
        changed["quote"]["amount"] = 1
        conn.execute("UPDATE registrar SET receipt=?", (json.dumps(changed),))
    assert reloaded.post(check).json()["status"] == "review"
    assert register(reloaded, q).json()["status"] == "review"
    with domains.ledger() as conn:
        conn.execute("UPDATE registrar SET receipt=?", (raw,))
    finish = reloaded.post(check).json()
    assert finish["status"] == "registered"
    assert reloaded.post(check).json() == register(reloaded, q).json() == finish
    with domains.ledger() as conn:
        assert conn.execute("SELECT count(*) FROM registrar").fetchone()[0] == 1


def test_competing_owners_and_three_retries_have_one_receipt(api):
    a, b = client(api), client(api, "kakao")
    qa, qb = quote(a), quote(b, B)
    barrier = Barrier(2)

    def apply(browser, q, path):
        barrier.wait(timeout=5)
        return register(browser, q, path).status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(apply, (a, b), (qa, qb), (A, B)))
    assert sorted(results) == [200, 409]
    browser, q, path = (a, qa, A) if results[0] == 200 else (b, qb, B)
    for _ in range(3):
        assert register(browser, q, path).json()["status"] == "registered"
    assert a.post(A + "/quotes", json={"domain": "sample.test", "years": 1}).status_code == 409
    with domains.ledger() as conn:
        assert conn.execute("SELECT count(*) FROM registrar").fetchone()[0] == 1


def test_expired_quote_needs_approval_again_and_old_order_cannot_renew(api, monkeypatch):
    browser = client(api)
    now = int(datetime(2028, 2, 29, tzinfo=UTC).timestamp())
    monkeypatch.setattr(domains, "clock", lambda: now)
    q = quote(browser)
    now = q["validUntil"]
    assert register(browser, q).json()["detail"] == "QUOTE_EXPIRED"
    q = quote(browser)
    saved = register(browser, q).json()
    assert datetime.fromtimestamp(saved["expiresAt"], UTC).date().isoformat() == "2030-02-28"
    now = saved["expiresAt"]
    assert register(browser, q).json()["status"] == "expired"
    assert quote(browser)["status"] == "quoted"
    with domains.ledger() as conn:
        assert conn.execute("SELECT count(*) FROM registrar").fetchone()[0] == 1
