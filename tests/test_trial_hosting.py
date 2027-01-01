"""D1. Real mock login cookies, synthetic site leases and a per-site clock only."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import trial_hosting as hosting
from fastapi import HTTPException
from fastapi.testclient import TestClient

from packages.local import app_for, db, get, put
from packages.login import login_router

A = "/v1/sites/founder-a/trial-hosting"
B = "/v1/sites/founder-b/trial-hosting"


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_TRIAL_HOSTING", "1")
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    for key in ("GRIGO_SPLIT_DB_TEST", "GRIGO_OAUTH_SECRET_ARN", "GRIGO_PUBLISH_STACK"):
        monkeypatch.delenv(key, raising=False)
    app = app_for("control")
    app.include_router(login_router(founder=True))
    app.include_router(hosting.router)
    return app


def client(api, provider="google", site=None):
    browser = TestClient(api, base_url="http://127.0.0.1", client=("127.0.0.1", 55000), follow_redirects=False)
    if provider:
        start = browser.get(f"/v1/auth/{provider}/start", params={"mock_site": site} if site else {})
        assert browser.get(start.headers["location"]).status_code == 307
    return browser


def step(browser, state, action, path=A, **extra):
    response = browser.post(path + "/" + action, json={"version": state["version"], **extra})
    assert response.status_code == 200, response.text
    return response.json()


def estimate(browser, path=A, slug="My-Store", feature="forms"):
    return step(browser, browser.get(path).json(), "quotes", path, slug=slug, feature=feature)


def approve(browser, state, path=A, *, key=None, **changes):
    quote = state["quote"]
    fields = {k: quote[k] for k in ("slug", "feature", "monthlyCost")}
    return browser.post(
        path + "/" + quote["requestId"] + "/approve",
        headers={"Idempotency-Key": key or quote["requestId"]},
        json={**fields, "ownerConfirmed": True, "approved": True, **changes},
    )


def probe(browser, host, path=A):
    return browser.get(path + "/route", params={"host": host})


def test_trial_guard_and_named_owner_only(api, monkeypatch):
    browser = client(api)
    assert client(api, None).get(A).status_code == 401
    assert browser.get(A, headers={"Authorization": "Bearer dev-a"}).status_code == 401
    assert browser.get(B).status_code == 403
    assert browser.get(A, headers={"Host": "grigo.site"}).status_code == 404
    assert browser.get(A, headers={"Origin": "https://grigo.site"}).status_code == 403
    assert browser.get(A).headers["cache-control"] == "no-store"
    assert not any("trial-hosting" in path for path in api.openapi()["paths"])
    for key, value in (
        ("GRIGO_TRIAL_HOSTING", "0"), ("GRIGO_AI_MODE", "openai"),
        ("GRIGO_AUTH_MODE", "oauth"), ("GRIGO_FOUNDER_AUTH_MODE", "oauth"),
        ("GRIGO_PUBLISH_STACK", "blocked"), ("GRIGO_STORAGE", "postgres-test"),
        ("GRIGO_SPLIT_DB_TEST", "1"), ("GRIGO_OAUTH_SECRET_ARN", "blocked"),
    ):
        with monkeypatch.context() as temp:
            temp.setenv(key, value)
            assert browser.get(A).status_code == 404


def test_shared_cost_and_approval_bind_account_host_feature_and_amount(api):
    browser = client(api)
    initial = browser.get(A).json()
    assert initial["mode"] == "trial" and initial["state"] == "shared"
    assert initial["monthlyCost"] == initial["provisionCount"] == 0
    assert initial["host"] is initial["dbRole"] is initial["serverId"] is None
    for slug in ("www", "api", "staging", "xn--name", "shop.com", "https://example.test",
                 "a.b", "a/", "가게", "-slug", "x" * 64):
        response = browser.post(A + "/quotes", json={"version": 0, "slug": slug, "feature": "forms"})
        assert response.status_code == 422 and response.json()["detail"] == "INVALID_HOST"
    state = estimate(browser)
    q = state["quote"]
    assert q["host"] == "my-store.hosting.test" and q["slug"] == "my-store"
    assert q["monthlyCost"] == 12000 and q["currency"] == "KRW"
    assert q["validUntil"] == initial["now"] + 600
    assert state["state"] == "shared" and not state["dbAccess"] and state["serverId"] is None
    assert probe(browser, q["host"]).status_code == 404
    for changes in ({"approved": False}, {"ownerConfirmed": False}, {"approved": 1},
                    {"monthlyCost": "12000"}, {"siteId": "founder-b"}):
        assert approve(browser, state, **changes).status_code == 422
    for changes in ({"monthlyCost": 0}, {"slug": "other"}, {"key": "new"}, {"feature": "booking"}):
        assert approve(browser, state, **changes).json()["detail"] == "QUOTE_CHANGED"
    other = client(api, "kakao", "founder-a")
    assert other.get(A).status_code == approve(other, state).status_code == 403
    assert approve(client(api, "kakao"), state, B).status_code == 409
    assert browser.get(A).json() == state
    updated = estimate(browser, feature="booking")
    assert approve(browser, state).json()["detail"] == "QUOTE_CHANGED"
    expired = step(browser, updated, "advance", days=1)
    assert approve(browser, expired).json()["detail"] == "QUOTE_EXPIRED"
    assert expired["provisionCount"] == 0


def test_three_simultaneous_retries_provision_one_set_even_after_reload(api):
    offer = estimate(client(api), feature="booking")
    barrier = Barrier(3)

    def run(browser):
        barrier.wait(timeout=5)
        response = approve(browser, offer)
        assert response.status_code == 200
        return response.json()

    with ThreadPoolExecutor(3) as pool:
        one, two, three = pool.map(run, [client(api) for _ in range(3)])
    assert one == two == three == client(api).get(A).json()
    assert one["state"] == "active" and one["version"] == offer["version"] + 1
    assert one["provisionCount"] == 1 and one["dbAccess"] and one["dbRole"]
    assert one["feature"] == "booking" and one["quote"] is None
    assert probe(client(api), one["host"]).json()["serverId"] == one["serverId"]
    assert approve(client(api), offer, monthlyCost=2).status_code == 409
    with hosting.ledger() as conn:
        assert conn.execute("SELECT count(*) FROM allocations").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM samples").fetchone()[0] == 1


def test_competing_owners_do_not_share_a_route_or_a_partial_allocation(api):
    a, b = client(api), client(api, "kakao")
    qa, qb = estimate(a), estimate(b, B, "my-store")
    barrier = Barrier(2)

    def run(browser, state, path):
        barrier.wait(timeout=5)
        return approve(browser, state, path)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(run, (a, b), (qa, qb), (A, B)))
    assert sorted(r.status_code for r in results) == [200, 409]
    loser_index = next(i for i, r in enumerate(results) if r.status_code == 409)
    loser, path = ((a, A), (b, B))[loser_index]
    assert results[loser_index].json()["detail"] == "HOST_TAKEN"
    assert loser.get(path).json()["provisionCount"] == 0
    assert probe(loser, "my-store.hosting.test", path).status_code == 404
    with hosting.ledger() as conn:
        assert conn.execute("SELECT count(*) FROM allocations").fetchone()[0] == 1


def test_grace_period_is_per_site_and_independent_of_billing(api, tmp_path):
    a, b = client(api), client(api, "kakao")
    with db() as conn:
        put(conn, "studio", "domain", "my-store", "another-site")
        put(conn, "founder-a", "active", "current", {"releaseId": "unchanged"})
    offer = estimate(a)
    first = approve(a, offer).json()
    other = approve(b, estimate(b, B, "another", "booking"), B).json()
    assert first["serverId"] != other["serverId"] and first["dbRole"] != other["dbRole"]
    assert first["dataId"] != other["dataId"]
    assert probe(a, other["host"]).status_code == 404
    with hosting.ledger() as conn:
        conn.execute("UPDATE samples SET example='sample edit' WHERE id=?", (first["dataId"],))
    pause = step(a, first, "unpublish")
    assert pause["state"] == "paused" and pause["dbAccess"] and pause["monthlyCost"] == 12000
    assert pause["reclaimAt"] == pause["now"] + 7 * 86400
    assert probe(a, first["host"]).status_code == 404
    assert approve(a, offer).json() == pause
    day6 = step(a, pause, "advance", days=6)
    assert a.post(A + "/resume", json={"version": pause["version"]}).json()["detail"] == "STATE_CHANGED"
    resumed = step(a, day6, "resume")
    assert resumed["serverId"] == first["serverId"] and resumed["reclaimAt"] is None
    later = step(a, resumed, "advance", days=31)
    assert later["state"] == "active" and later["provisionCount"] == 1
    assert probe(a, later["host"]).status_code == 200
    again = step(a, later, "unpublish")
    reclaimed = step(a, again, "advance", days=7)
    assert reclaimed["state"] == "reclaimed" and reclaimed["serverId"] is None
    assert not reclaimed["dbAccess"] and reclaimed["monthlyCost"] == 0
    assert approve(a, offer).json() == reclaimed
    assert probe(a, first["host"]).status_code == 404
    assert b.get(B).json() == other and probe(b, other["host"], B).status_code == 200
    renewal = step(a, reclaimed, "resume")
    assert not renewal["dbAccess"] and renewal["quote"]["requestId"] != offer["quote"]["requestId"]
    assert step(a, renewal, "resume") == renewal
    out_of_date = step(a, renewal, "advance", days=1)
    assert approve(a, renewal).json()["detail"] == "QUOTE_EXPIRED"
    replacement = step(a, out_of_date, "resume")
    second = approve(a, replacement).json()
    assert second == approve(a, replacement).json() == approve(a, offer).json()
    assert second["dbAccess"] and second["provisionCount"] == 2 and second["serverId"] != first["serverId"]
    for field in ("host", "dbRole", "dataId", "feature"):
        assert first[field] == reclaimed[field] == second[field]
    assert probe(a, first["host"]).json()["serverId"] == second["serverId"]
    with hosting.ledger() as conn:
        assert conn.execute("SELECT example FROM samples WHERE id=?", (first["dataId"],)).fetchone()[0] == "sample edit"
        stopped = conn.execute("SELECT stopped FROM allocations WHERE server=?", (first["serverId"],)).fetchone()
        assert stopped[0] == again["reclaimAt"]
        assert conn.execute("SELECT count(*) FROM allocations WHERE stopped IS NULL").fetchone()[0] == 2
    with db() as conn:
        assert get(conn, "studio", "domain", "my-store") == "another-site"
        assert get(conn, "founder-a", "active", "current") == {"releaseId": "unchanged"}
    assert not (tmp_path / "trial-domains.sqlite").exists()


def test_rollback_and_reservation_survive_retirement(api, monkeypatch):
    browser, other = client(api), client(api, "kakao")
    offer = estimate(browser)
    held = estimate(other, B)
    provision = hosting.provision

    def interrupted(*args):
        provision(*args)
        raise HTTPException(503, "TEST_FAILURE")

    with monkeypatch.context() as temp:
        temp.setattr(hosting, "provision", interrupted)
        assert approve(browser, offer).status_code == 503
    assert browser.get(A).json() == offer
    with hosting.ledger() as conn:
        assert conn.execute("SELECT count(*) FROM allocations").fetchone()[0] == 0
    running = approve(browser, offer).json()
    paused = step(browser, running, "unpublish")
    step(browser, paused, "advance", days=7)
    assert approve(other, held, B).json()["detail"] == "HOST_TAKEN"
    assert other.post(B + "/quotes", json={
        "slug": "MY-STORE", "feature": "forms", "version": held["version"],
    }).json()["detail"] == "HOST_TAKEN"
