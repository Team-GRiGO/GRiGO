from concurrent.futures import ThreadPoolExecutor
from time import time

from admin import outcomes
from fastapi.testclient import TestClient
from main import app

from packages import credits
from packages.conversions import has_job
from packages.local import db, get
from packages.login import Founder, digest, login_store
from packages.marketplace import CATALOG, balance, reserve_ai, settle_ai


def signed(name):
    with login_store() as c:
        profile = Founder(
            userId=name, provider="google", name=None, profileImageUrl=None
        )
        c.execute(
            "INSERT INTO logins VALUES ('studio','session',?,?,?,?)",
            (
                digest("oauth:" + name),
                "google",
                profile.model_dump_json(),
                int(time()) + 600,
            ),
        )
    client = TestClient(app)
    client.cookies.set("grigo_founder", name)
    return client


ROOT = "/v1/marketplace"


def test_catalog_concurrent_purchase_refund_and_clone(monkeypatch):
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_MARKET_TRIAL_CREDITS", "1")
    monkeypatch.setenv("GRIGO_AI_CREDIT_PRICE", "0")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.delenv("GRIGO_TEAM_USER_IDS", raising=False)
    assert TestClient(app).get(ROOT).status_code == 401
    client = signed("owner")
    other = signed("other")
    old = client.post("/v1/auth/site").json()["siteId"]
    assert (
        client.post(
            f"/v1/sites/{old}/generations",
            json={"prompt": "가게 소개 사이트"},
            headers={"Idempotency-Key": "original"},
        ).status_code
        == 202
    )
    original = client.get(f"/v1/sites/{old}/draft").json()
    assert {item["kind"] for item in client.get(ROOT).json()["items"]} == {
        "template",
        "article",
        "prompt",
    }
    with ThreadPoolExecutor(10) as pool:
        likes = list(
            pool.map(
                lambda _: client.post(
                    ROOT + "/items/portfolio/like", json={"liked": True}
                ),
                range(10),
            )
        )
    assert all(response.json()["likes"] == 1 for response in likes)
    with ThreadPoolExecutor(4) as pool:
        assert all(
            response.json()["likes"] == 0
            for response in pool.map(
                lambda _: client.post(
                    ROOT + "/items/portfolio/like", json={"liked": False}
                ),
                range(4),
            )
        )

    def receive(item, key):
        return client.post(
            ROOT + f"/items/{item}/receive",
            json={"version": 1},
            headers={"Idempotency-Key": key},
        )

    with ThreadPoolExecutor(2) as pool:
        responses = list(
            pool.map(lambda item: receive(item, item), ["business", "landing-prompt"])
        )
    assert sorted(response.status_code for response in responses) == [200, 409]
    receipt = next(
        response.json() for response in responses if response.status_code == 200
    )
    assert receive(receipt["item"]["id"], receipt["item"]["id"]).json() == receipt
    assert receive(receipt["item"]["id"], "repeat-new-key").json() == receipt
    assert (
        not receipt["used"]
        and "siteId" not in receipt
        and "content" not in receipt["item"]
    )
    assert client.get(ROOT).json()["balance"] == 0
    refund = ROOT + f"/receipts/{receipt['id']}/refund"
    assert other.post(refund).status_code == 404
    with ThreadPoolExecutor(4) as pool:
        assert all(
            response.status_code == 200
            for response in pool.map(lambda _: client.post(refund), range(4))
        )
    assert client.get(ROOT).json()["balance"] == 1
    assert client.post(ROOT + f"/receipts/{receipt['id']}/use").status_code == 409
    assert (
        "content"
        not in next(
            r for r in client.get(ROOT).json()["receipts"] if r["id"] == receipt["id"]
        )["item"]
    )
    # A new purchase can use the refunded credit, but reveal makes refund unavailable.
    prompt = receive("landing-prompt", "prompt-use").json()
    assert "content" not in prompt["item"]
    used = client.post(ROOT + f"/receipts/{prompt['id']}/use").json()
    assert used["used"] and used["item"]["content"]
    assert client.post(ROOT + f"/receipts/{prompt['id']}/refund").status_code == 409
    assert receive("landing-prompt", "another-key").json() == used
    assert client.get(ROOT).json()["balance"] == 0
    business = other.post(
        ROOT + "/items/business/receive",
        json={"version": 1},
        headers={"Idempotency-Key": "business"},
    ).json()
    with ThreadPoolExecutor(2) as pool:
        race_results = list(
            pool.map(
                lambda action: other.post(
                    ROOT + f"/receipts/{business['id']}/{action}"
                ),
                ["use", "refund"],
            )
        )
    assert sorted(response.status_code for response in race_results) == [200, 409]
    final = next(
        r for r in other.get(ROOT).json()["receipts"] if r["id"] == business["id"]
    )
    assert final["used"] != final["refunded"]
    assert ("siteId" in final) == final["used"]
    assert other.get(ROOT).json()["balance"] == int(final["refunded"])
    pending = receive("portfolio", "free").json()
    assert "siteId" not in pending and not pending["used"]
    with ThreadPoolExecutor(2) as pool:
        clones = list(
            pool.map(
                lambda _: client.post(ROOT + f"/receipts/{pending['id']}/use").json(),
                range(2),
            )
        )
    clone = clones[0]
    assert clones[1] == clone
    assert receive("portfolio", "repeat-free").json() == clone
    assert clone["siteId"] != old
    draft = client.get(f"/v1/sites/{clone['siteId']}/draft").json()
    assert draft["spec"] == clone["item"]["spec"]
    assert client.get(f"/v1/sites/{old}/draft").json() == original
    assert other.get(f"/v1/sites/{clone['siteId']}/draft").status_code == 403
    with db() as c:
        assert get(c, clone["siteId"], "active", "current") is None
        assert get(c, clone["siteId"], "job-input", clone["id"]) is None
        source = get(c, clone["siteId"], "market-template-job", clone["id"])
        assert source["itemId"] == "portfolio" and source["version"] == 1
        assert not list(outcomes(c, [clone["siteId"]]))
        assert len(list(outcomes(c, [old]))) == 1
        clone_only = Founder(
            userId="clone-only",
            provider="google",
            name=None,
            profileImageUrl=None,
            siteId=clone["siteId"],
        )
        assert not has_job(c, clone_only, real=False)
    publish = client.post(
        f"/v1/sites/{clone['siteId']}/releases",
        json={key: draft[key] for key in ("jobId", "revision", "spec")},
        headers={"Idempotency-Key": "publish-cloned-template"},
    )
    assert publish.status_code == 202
    assert (
        client.get(f"/v1/sites/{clone['siteId']}/publication").json()["status"]
        == "live"
    )
    monkeypatch.delitem(CATALOG, "portfolio")
    assert receive("portfolio", "another").status_code == 404
    assert clone in client.get(ROOT).json()["receipts"]


def test_ai_reservation_settles_once(monkeypatch):
    monkeypatch.setenv("GRIGO_MARKET_TRIAL_CREDITS", "2")
    monkeypatch.setenv("GRIGO_AI_CREDIT_PRICE", "1")
    user = Founder(userId="owner", provider="google", name=None, profileImageUrl=None)
    with db() as c:
        reserve_ai(c, user, "site", "a")
        reserve_ai(c, user, "site", "a")
        assert balance(c, user.userId) == 1
        settle_ai(c, "site", "a", "failed")
        settle_ai(c, "site", "a", "failed")
        assert balance(c, user.userId) == 2
        reserve_ai(c, user, "site", "b")
        settle_ai(c, "site", "b", "succeeded")
        assert balance(c, user.userId) == 1


def test_market_reservation_never_spends_a_second_site_credit(monkeypatch):
    monkeypatch.setenv("GRIGO_MARKET_TRIAL_CREDITS", "2")
    monkeypatch.setenv("GRIGO_AI_CREDIT_PRICE", "1")
    user = Founder(userId="owner", provider="google", name=None, profileImageUrl=None)
    with db() as c:
        for action, saved in (("generate", True), ("edit", False)):
            credits.grant(c, "site", action, action, 1)
            credits.reserve(c, "site", action, action, caller=user)
            assert credits.balance(c, "site")[action] == 1
            assert balance(c, user.userId) == (1 if saved else 0)
            credits.settle(c, "site", action, saved)
            credits.settle(c, "site", action, not saved, [])
            assert balance(c, user.userId) == 1
            assert credits.balance(c, "site")[action] == 1


def test_ai_api_releases_failed_work_and_charges_success(monkeypatch):
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_MARKET_TRIAL_CREDITS", "1")
    monkeypatch.setenv("GRIGO_AI_CREDIT_PRICE", "1")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.delenv("GRIGO_TEAM_USER_IDS", raising=False)
    client = signed("ai-user")
    site = client.post("/v1/auth/site").json()["siteId"]
    root = f"/v1/sites/{site}/generations"

    def generate(prompt, key):
        return client.post(
            root, json={"prompt": prompt}, headers={"Idempotency-Key": key}
        )

    failed = generate("mock:fail", "fail").json()["jobId"]
    assert client.get(root + "/" + failed).json()["status"] == "failed"
    assert client.get(ROOT).json()["balance"] == 1
    clone = client.post(
        ROOT + "/items/portfolio/receive",
        json={"version": 1},
        headers={"Idempotency-Key": "clone"},
    ).json()
    clone = client.post(ROOT + f"/receipts/{clone['id']}/use").json()
    draft = client.get(f"/v1/sites/{clone['siteId']}/draft").json()
    edit = client.post(
        f"/v1/sites/{clone['siteId']}/generations/{draft['jobId']}/edits",
        json={
            "revision": draft["revision"],
            "spec": draft["spec"],
            "request": "mock:fail",
        },
        headers={"Idempotency-Key": "failed-edit"},
    )
    assert edit.status_code == 202
    assert (
        client.get(
            f"/v1/sites/{clone['siteId']}/generations/{edit.json()['jobId']}"
        ).json()["status"]
        == "failed"
    )
    assert client.get(ROOT).json()["balance"] == 1
    response = generate("가게 소개 사이트", "ok")
    assert response.status_code == 202
    assert (
        client.get(root + "/" + response.json()["jobId"]).json()["status"]
        == "succeeded"
    )
    assert generate("가게 소개 사이트", "ok").json() == response.json()
    assert client.get(ROOT).json()["balance"] == 0
    assert (
        generate("다른 사이트", "no-credit").json()["detail"] == "INSUFFICIENT_CREDITS"
    )
