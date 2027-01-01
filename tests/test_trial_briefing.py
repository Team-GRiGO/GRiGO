import runpy
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import timedelta
from multiprocessing import get_context

import pytest
import trial_briefing
from fastapi.testclient import TestClient
from runtime import app as runtime

from packages.local import db, get, put
from packages.sitespec import ROOT, A

PATH = "/v1/sites/founder-a/trial/briefing"
PROFILE = {"industry": "교육", "region": "가온시", "staff": 4, "interests": ["예약 안내"]}


def browser():
    control = runpy.run_path(str(ROOT / "apps/control-api/main.py"))["app"]
    return TestClient(
        control,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 41582),
        headers={"Authorization": "Bearer dev-a"},
    )


def reopened():
    return browser().get(PATH).json()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("GRIGO_TRIAL_BRIEFING", "1")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "")
    monkeypatch.setenv("GRIGO_OAUTH_SECRET_ARN", "")
    return browser()


def save(client, version=0, **changes):
    result = client.post(PATH + "/profile", json={"version": version, "profile": {**PROFILE, **changes}})
    assert result.status_code == 200, result.text
    return result.json()


def act(client, state, action, key="class", expected=200):
    request = {"version": state["version"], "noticeId": key, "action": action}
    result = client.post(PATH + "/actions", json=request)
    assert result.status_code == expected, result.text
    return result.json()


def test_guards_and_owner_scope(client, monkeypatch):
    assert client.get(PATH).headers["cache-control"] == "no-store"
    assert client.get(PATH, headers={"Origin": "https://other.invalid"}).status_code == 403
    assert client.get(PATH, headers={"Host": "not-local.invalid"}).status_code == 404
    assert client.get(PATH, headers={"Authorization": "Bearer dev-b"}).status_code == 403
    profile = {**PROFILE, "exclusions": PROFILE["interests"]}
    assert client.post(PATH + "/profile", json={"version": 0, "profile": profile}).status_code == 422
    assert client.get(PATH).json()["version"] == 0
    save(client)
    other = client.get(PATH.replace("founder-a", "founder-b"), headers={"Authorization": "Bearer dev-b"})
    assert other.json()["profile"] is None
    monkeypatch.setenv("GRIGO_TRIAL_BRIEFING", "0")
    assert client.get(PATH).status_code == browser().get(PATH).status_code == 404
    monkeypatch.setenv("GRIGO_TRIAL_BRIEFING", "1")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    assert client.get(PATH).status_code == 404


def test_missing_local_catalog_disables_briefing_only(client, monkeypatch, tmp_path):
    monkeypatch.setattr("packages.sitespec.ROOT", tmp_path)
    monkeypatch.delitem(sys.modules, "trial_briefing")
    empty = browser()
    assert empty.get(PATH).status_code == 404
    assert empty.post(PATH + "/profile", json={"version": 0, "profile": PROFILE}).status_code == 404
    assert client.get(PATH).json()["version"] == 0


def test_frequency_alone_does_not_remove_a_preview(client):
    preview = act(client, save(client), "preview")
    saved = save(client, preview["version"], frequency="weekly")
    assert saved["profile"]["frequency"] == "weekly"
    assert saved["cards"] == preview["cards"] == client.get(PATH).json()["cards"]
    changed = save(client, saved["version"], frequency="weekly", staff=3)
    assert changed["cards"][0]["preview"] is None


def test_missing_qualification_preview_and_restart(client, monkeypatch):
    incomplete = save(client, staff=None, frequency="weekly")
    assert incomplete["cards"][0]["question"]
    act(client, incomplete, "preview", expected=409)
    ready = save(client, incomplete["version"], frequency="weekly")
    preview = act(client, ready, "preview")
    assert preview["cards"][0]["preview"]
    assert preview["metrics"] == {"state": "unpublished"}
    act(client, ready, "dismiss", expected=409)
    for action in ("approve", "apply", "publish"):
        act(client, preview, action, expected=422)
    with db() as conn:
        for kind in ("draft", "active", "proposal"):
            assert get(conn, A["siteId"], kind, "current") is None
    # A fresh process must restore the profile, evidence and preview from SQLite.
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as process:
        assert process.submit(reopened).result(timeout=30) == preview
    # A read never rebuilds cards or aggregates visits.
    monkeypatch.setattr(trial_briefing, "prepare", lambda *_: pytest.fail("recomputed on read"))
    monkeypatch.setattr(trial_briefing, "traffic", lambda *_: pytest.fail("read all visits"))
    assert client.get(PATH).json() == preview


def test_review_choices_and_source_changes(client):
    trial = save(client)
    preview = act(client, trial, "preview")
    changed = act(client, preview, "amend")
    assert changed["cards"][0]["preview"] is None
    notice = next(s for s in changed["sources"] if s["id"] == "class")
    assert notice["history"][0]["before"] < notice["deadline"]
    assert notice["url"].startswith("https://notices.example.invalid/")
    act(client, preview, "preview", expected=409)
    for choice in ("later", "dismiss"):
        hidden = act(client, changed, choice)
        assert client.get(PATH).json()["cards"][0]["choice"] == choice
        act(client, hidden, "preview", expected=409)
        changed = act(client, hidden, "restore")
    withdrawn = act(client, changed, "withdraw")
    assert withdrawn["cards"] == []
    assert client.get(PATH).json() == withdrawn
    act(client, withdrawn, "preview", expected=409)
    assert save(client, withdrawn["version"])["cards"] == []


def test_profile_replacement_and_expiry(client, monkeypatch):
    previous = act(client, save(client), "preview")
    store = {"industry": "소매", "region": "누리시", "interests": [], "exclusions": ["접근성"]}
    wrong = save(client, previous["version"], **store, staff=10)
    assert wrong["cards"] == []
    matched = save(client, wrong["version"], **store)
    assert [card["id"] for card in matched["cards"]] == ["store"]
    act(client, matched, "preview", expected=409)
    preview = act(client, matched, "preview", "store")
    expired = act(client, preview, "expire", "store")
    assert expired["cards"] == []
    all_topics = save(client, expired["version"], interests=[])
    assert all_topics["cards"]
    later = trial_briefing.now() + timedelta(days=31)
    monkeypatch.setattr(trial_briefing, "now", lambda: later)
    assert client.get(PATH).json()["cards"] == []
    act(client, all_topics, "preview", expected=409)


def test_visit_evidence_is_site_specific_and_respects_collection(client):
    live = {"siteId": A["siteId"], "releaseId": "v1", "spec": A["spec"]}
    with db() as conn:
        put(conn, A["siteId"], "active", "current", live)
    public = TestClient(runtime)
    for site, visitor in (("a", "one"), ("a", "one"), ("a", "two"), ("b", "three")):
        event = {"eventId": visitor, "visitorId": visitor, "type": "visit", "releaseId": "v1"}
        assert public.post(f"/sites/founder-{site}/events", json=event).status_code == 204
    recorded = act(client, save(client), "preview")
    assert recorded["metrics"]["visitors"] == 2
    event = {"eventId": "four", "visitorId": "four", "type": "visit", "releaseId": "v1"}
    assert public.post("/sites/founder-a/events", json=event).status_code == 204
    updated = save(client, recorded["version"], frequency="weekly")
    assert updated["metrics"]["visitors"] == 3
    assert updated["cards"][0]["preview"] == recorded["cards"][0]["preview"]
    assert updated["cards"][0]["preview"]
    # A refresh on the next day changes the observation date only.
    with db() as conn:
        state = get(conn, A["siteId"], "trial-briefing", "current")
        state["metrics"]["asOf"] = "2001-01-01"
        put(conn, A["siteId"], "trial-briefing", "current", state)
    assert client.get(PATH).json()["stale"]
    recorded = save(client, updated["version"], frequency="daily")
    assert recorded["metrics"]["asOf"] != "2001-01-01"
    assert recorded["cards"][0]["preview"] == updated["cards"][0]["preview"]
    assert client.post("/v1/sites/founder-a/collect", json={"collect": False}).status_code == 200
    stale = client.get(PATH).json()
    assert stale["stale"] and not stale["cards"] and not stale["metrics"]
    act(client, recorded, "preview", expected=409)
    refreshed = save(client, stale["version"])
    assert refreshed["metrics"] == {"state": "off"}
    assert refreshed["cards"][0]["preview"] is None
    assert public.get("/sites/founder-a").json()["spec"] == live["spec"]
