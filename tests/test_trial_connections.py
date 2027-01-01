"""Connection exercises use disposable data and never consume live notices."""

from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from packages import modules
from packages.local import db, put
from packages.trial_integration_api import management, visitor

A = "/v1/sites/founder-a/trial-connections"
B = "/v1/sites/founder-b/trial-connections"
P = "/sites/founder-a/trial-connections/address"
AUTH = {"Authorization": "Bearer dev-a"}
SECOND = {"Authorization": "Bearer dev-b"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    for key, value in {
        "GRIGO_TRIAL_CONNECTIONS": "1",
        "GRIGO_DATA": str(tmp_path),
        "GRIGO_STORAGE": "sqlite",
        "GRIGO_AUTH_MODE": "mock",
        "GRIGO_FOUNDER_AUTH_MODE": "mock",
        "GRIGO_SPLIT_DB_TEST": "0",
        "GRIGO_PUBLISH_STACK": "",
        "GRIGO_OAUTH_SECRET_ARN": "",
    }.items():
        monkeypatch.setenv(key, value)
    app = FastAPI()
    app.include_router(management)
    app.include_router(visitor)
    return browser(app)


def browser(app):
    return TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 4000))


def connect(c, kind="email", path=A, auth=AUTH):
    data = c.post(
        path + "/challenge", json={"channel": kind, "consent": True}, headers=auth
    ).json()
    assert data["connection"]["state"] == "pending"
    code = data["connection"]["code"]
    result = c.post(path + "/verify", json={"code": code}, headers=auth)
    assert result.json()["connection"] == {"channel": kind, "state": "verified"}
    assert (
        c.post(path + "/verify", json={"code": code}, headers=auth).status_code == 409
    )


def send(c, key="same", action="ok", sample=False, path=A, auth=AUTH):
    return c.post(
        path + "/deliver",
        json={"scenario": action, "sample": sample},
        headers=auth | {"Idempotency-Key": key},
    )


@pytest.mark.parametrize("kind", ["email", "sms", "kakao"])
def test_opt_in_and_dispatch_recovery(client, kind):
    with modules.store() as c:
        modules.notify(c, "forms", "founder-a", "before", "t0")
    assert send(client).status_code == 409
    assert (
        client.post(
            A + "/challenge", json={"channel": kind, "consent": False}, headers=AUTH
        ).status_code
        == 422
    )
    connect(client, kind)
    connect(client, "sms", B, SECOND)
    with modules.store() as c:
        modules.notify(c, "booking", "founder-a", "x", "t1")
        modules.notify(c, "forms", "founder-a", "x", "t2")
        modules.notify(c, "forms", "founder-b", "x", "t3")
        put(c, "founder-a", "trial-outbox", "x", {"delivery": "pending"})
    assert send(client, "1", "offline").json()["outbox"] == {
        "waiting": 3,
        "unknown": 0,
        "sent": 0,
    }
    assert send(client, "2", "lost").json()["outbox"]["unknown"] == 3
    assert send(client, "2", "lost").json()["outbox"]["unknown"] == 3
    assert send(client, "2", "ok").status_code == 409
    assert send(client, "no-provider", "offline").json()["outbox"]["unknown"] == 3
    assert send(browser(client.app), "3").json()["outbox"]["sent"] == 3
    assert send(client, "4").json()["outbox"]["sent"] == 3
    assert send(client, "4", path=B, auth=SECOND).json()["outbox"]["sent"] == 1
    assert client.post(A + "/disconnect", headers=AUTH).status_code == 200
    assert send(client, "5").status_code == 409
    assert (
        send(client, "6", sample=True, path=B, auth=SECOND).json()["outbox"]["sent"]
        == 2
    )
    connect(client, kind)
    assert send(client, "7").json()["outbox"]["sent"] == 0
    with modules.store() as c:
        assert c.execute(
            "SELECT count(*) FROM records WHERE site='founder-a' AND kind='trial-notice-provider'"
        ).fetchone() == (3,)
        assert c.execute(
            "SELECT count(*) FROM module_notices WHERE state='waiting' AND attempt=0"
        ).fetchone() == (4,)


def test_simultaneous_sample_and_expired_verification(client, monkeypatch):
    from packages import trial_connections as api

    with monkeypatch.context() as m:
        m.setattr(api.time, "time", lambda: 1)
        code = client.post(
            A + "/challenge", json={"channel": "sms", "consent": True}, headers=AUTH
        ).json()["connection"]["code"]
    assert (
        client.post(A + "/verify", json={"code": code}, headers=AUTH).status_code == 409
    )
    assert client.get(A, headers=AUTH).json()["connection"] == {"state": "expired"}
    connect(client)
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert set(
            pool.map(
                lambda _: send(browser(client.app), sample=True).json()["outbox"][
                    "sent"
                ],
                range(6),
            )
        ) == {1}


def publish(release="v1"):
    with db() as c:
        put(
            c,
            "founder-a",
            "active",
            "current",
            {"releaseId": release, "spec": {"siteName": "나의 <가게>"}},
        )
        put(
            c,
            "founder-a",
            "published-pages",
            "current",
            [
                {"path": "open", "title": "일정"},
                {"path": "detail", "title": "상세", "kind": "detail", "pageId": "p_detail", "entries": []},
                {"path": "hidden", "title": "제외", "hidden": True},
                {"path": "../else", "title": "잘못된 경로"},
            ],
        )
        put(
            c,
            "founder-a",
            "page-drafts",
            "current",
            [{"path": "draft", "title": "미공개"}],
        )


def test_replacing_an_old_payment_notice_cannot_opt_it_in(client):
    with db() as c:
        put(c, "founder-a", "trial-outbox", "prior:approve", {"delivery": "pending"})
    connect(client)
    with db() as c:
        put(c, "founder-a", "trial-outbox", "later:approve", {"delivery": "pending"})
        put(c, "founder-a", "trial-outbox", "prior:approve", {"delivery": "pending"})
        put(c, "founder-a", "trial-outbox", "other:approve", {"delivery": "done"})
    assert send(client).json()["outbox"]["sent"] == 1
    with db() as c:
        keys = c.execute(
            "SELECT id FROM records WHERE kind='trial-notice-provider'"
        ).fetchall()
        assert keys == [("order:later:approve",)]


def test_map_falls_back_only_for_published_site(client):
    def save(state):
        return client.post(
            A + "/address", headers=AUTH, json={"state": state, "address": "시험로 21"}
        )

    assert save("connected").status_code == 200
    assert client.get(P).status_code == 404
    publish()
    assert client.get(P).json() == {"showMap": True, "address": "시험로 21"}
    for mode in ("offline", "off"):
        save(mode)
        assert client.get(P).json() == {"showMap": False, "address": "시험로 21"}
    assert client.get(B, headers=SECOND).json()["address"] is None
    with db() as c:
        put(c, "founder-a", "publication", "reopenUntil", "later")
    assert client.get(P).status_code == 404


def test_sitemap_and_submission_are_bound_to_published_metadata(client):
    publish()
    catalog = client.get(A, headers=AUTH).json()["search"]
    assert [p["path"] for p in catalog["pages"]] == ["", "open"]
    assert "&lt;가게&gt;" in catalog["pages"][0]["head"]
    assert "draft" not in catalog["sitemap"] and "hidden" not in catalog["sitemap"]

    def change(provider, action, offline=False, revision=None):
        return client.post(
            A + "/search",
            headers=AUTH,
            json={
                "provider": provider,
                "action": action,
                "outage": offline,
                "revision": revision or catalog["revision"],
            },
        )

    for provider in ("google", "naver", "daum"):
        action = "manual" if provider == "daum" else "submit"
        assert change(provider, action).status_code == 409
        assert change(provider, "verify").status_code == 200
        assert change(provider, action, True).status_code == 503
        assert (
            change(provider, "submit" if action == "manual" else "manual").status_code
            == 409
        )
        row = change(provider, action).json()["search"]["providers"][provider]
        assert row["indexed"] is None
        assert row["state"] == ("requested" if action == "manual" else "submitted")
    body = {
        "path": "open",
        "releaseId": "v1",
        "title": "<제목>",
        "description": '소개 "문구"',
        "listed": False,
    }
    updated = client.post(A + "/metadata", headers=AUTH, json=body).json()["search"]
    assert (
        "noindex" in updated["pages"][1]["head"]
        and "&quot;" in updated["pages"][1]["head"]
    )
    urls = ElementTree.fromstring(updated["sitemap"]).findall(".//{*}loc")
    assert len(urls) == 1 and urls[0].text == updated["pages"][0]["canonical"]
    assert urls[0].text in updated["pages"][0]["head"]
    assert all(row["state"] == "off" for row in updated["providers"].values())
    assert change("google", "submit").status_code == 409
    publish("v2")
    again = client.get(A, headers=AUTH).json()["search"]
    assert again["revision"] != updated["revision"]
    assert again["pages"][1]["head"] == updated["pages"][1]["head"]
    assert again["sitemap"] == updated["sitemap"]
    assert again["pages"][1]["releaseId"] == "v2"
    assert client.post(A + "/metadata", headers=AUTH, json=body).status_code == 409
    assert change("google", "verify", revision=updated["revision"]).status_code == 409
    assert (
        client.post(
            A + "/metadata",
            headers=AUTH,
            json=body | {"path": "draft", "releaseId": "v2"},
        ).status_code
        == 409
    )


def test_disabled_untrusted_and_cross_owner_requests_fail(client, monkeypatch):
    assert client.get(A).status_code == 401
    assert client.get(B, headers=AUTH).status_code == 403
    assert (
        client.get(A, headers=AUTH | {"Origin": "https://else.test"}).status_code == 403
    )
    assert TestClient(client.app).get(A, headers=AUTH).status_code == 404
    for name, value in (
        ("GRIGO_TRIAL_CONNECTIONS", "0"),
        ("GRIGO_FOUNDER_AUTH_MODE", "oauth"),
        ("GRIGO_PUBLISH_STACK", "foreign"),
    ):
        with monkeypatch.context() as m:
            m.setenv(name, value)
            assert client.get(A, headers=AUTH).status_code == 404
