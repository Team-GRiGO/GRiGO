import runpy
import subprocess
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
        event = {"consent": True, "eventId": visitor, "visitorId": visitor, "type": "visit", "releaseId": "v1"}
        assert public.post(f"/sites/founder-{site}/events", json=event).status_code == 204
    recorded = act(client, save(client), "preview")
    assert recorded["metrics"]["visitors"] == 2
    event = {"consent": True, "eventId": "four", "visitorId": "four", "type": "visit", "releaseId": "v1"}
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


def decide(client, state, field, action="approve", *, expected=200, headers=None, **changes):
    card = state["cards"][0]
    body = {
        "version": state["version"], "noticeId": card["id"], "field": field,
        "action": action, **card["review"][field], "confirmed": True, **changes,
    }
    response = client.post(PATH + "/copy", json=body, headers=headers)
    assert response.status_code == expected, response.text
    return response.json()


@pytest.mark.parametrize("profile", [{}, {"industry": "소매", "region": "누리시", "interests": ["매장 안내"]}])
def test_trial_wording_requires_individual_review_and_never_edits_live_data(client, profile):
    site = A["siteId"]
    live = {"siteId": site, "releaseId": "sample", "spec": A["spec"]}
    with db() as conn:
        put(conn, site, "draft", "current", {"unchanged": True})
        put(conn, site, "active", "current", live)
    saved = save(client, **profile)
    card = saved["cards"][0]
    assert "trialCopy" not in card
    attempted = {"version": saved["version"], "noticeId": card["id"], "field": "price",
                 "action": "approve", "before": "old", "after": "new", "confirmed": True}
    assert client.post(PATH + "/copy", json=attempted).status_code == 409
    preview = act(client, saved, "preview", card["id"])
    before = preview["cards"][0]["trialCopy"]
    assert set(before) == {"price", "refund", "terms"}
    decide(client, preview, "price", confirmed=False, expected=409)
    decide(client, preview, "price", confirmed=1, expected=422)
    decide(client, preview, "price", after="unreviewed", expected=409)
    decide(client, preview, "price", headers={"Authorization": "Bearer dev-b"}, expected=403)
    decide(client, preview, "price", action="undo", expected=409)
    assert client.get(PATH).json() == preview
    value = preview
    for field in before:
        updated = decide(client, value, field)
        after = updated["cards"][0]["trialCopy"]
        assert after == before | {field: preview["cards"][0]["review"][field]["after"]}
        assert client.get(PATH).json() == updated
        decide(client, value, field, expected=409)  # stale tab
        decide(client, updated, field, expected=409)  # already approved
        value = decide(client, updated, field, "undo")
        assert value["cards"][0]["trialCopy"] == before
    with db(read_only=True) as conn:
        assert get(conn, site, "draft", "current") == {"unchanged": True}
        assert get(conn, site, "active", "current") == live
        assert get(conn, site, "proposal", "current") is None
        assert not conn.execute("SELECT 1 FROM records WHERE kind LIKE 'trial-%' AND kind!='trial-briefing'").fetchone()


@pytest.mark.parametrize("change", ["amend", "expire", "withdraw", "dismiss", "profile"])
def test_new_evidence_or_hidden_preview_invalidates_the_copy(client, change):
    approved = decide(client, act(client, save(client), "preview"), "price")
    if change == "profile":
        current = save(client, approved["version"], staff=2)
    else:
        current = act(client, approved, change)
    assert all("trialCopy" not in card and not card["preview"] for card in current["cards"])
    decide(client, approved, "refund", expected=409)
    decide(client, {**approved, "version": current["version"]}, "refund", expected=409)


def test_trial_command_prepares_visits_and_startup_renews_saved_sites_only(client, monkeypatch):
    site = A["siteId"]
    live = {"siteId": site, "releaseId": "v1", "spec": A["spec"]}
    with db() as conn:
        put(conn, site, "active", "current", live)
    first = decide(client, act(client, save(client), "preview"), "refund")
    assert first["metrics"]["visitors"] == 0
    event = {"consent": True, "eventId": "first", "visitorId": "one", "type": "visit", "releaseId": "v1"}
    assert TestClient(runtime).post("/sites/founder-a/events", json=event).status_code == 204
    assert client.get(PATH).json() == first
    cmd = [sys.executable, str(ROOT / "scripts/refresh_trial_briefings.py")]
    done = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)
    assert "refreshed=1 failed=0" in done.stdout
    ready = client.get(PATH).json()
    assert ready["metrics"]["visitors"] == 1 and ready["cards"] == first["cards"]
    assert ready["version"] == first["version"] + 1
    # A new local source revision hides the old result before the startup pass.
    monkeypatch.setitem(trial_briefing.CATALOG["class"], "summary", "수정한 가상 공고")
    assert client.get(PATH).json()["cards"] == []
    decide(client, ready, "terms", expected=409)
    with browser() as restarted:
        monkeypatch.setattr(trial_briefing, "traffic", lambda *_: pytest.fail("login aggregated visits"))
        monkeypatch.setattr(trial_briefing, "prepare", lambda *_: pytest.fail("login generated cards"))
        current = restarted.get(PATH).json()
        assert current["version"] == ready["version"] + 1
        assert current["cards"][0]["preview"] is None and "trialCopy" not in current["cards"][0]
        assert current["sources"][0]["summary"] == "수정한 가상 공고"
        assert current["sources"][0]["deadline"] == ready["sources"][0]["deadline"]
        assert restarted.get(PATH).json() == current
    with db(read_only=True) as conn:
        assert get(conn, "founder-b", trial_briefing.KIND, "current") is None
    monkeypatch.setenv("GRIGO_TRIAL_BRIEFING", "0")
    denied = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)
    assert denied.returncode != 0 and "must be enabled" in denied.stderr


def test_clock_expiry_rejects_stale_confirmation_without_another_refresh(client, monkeypatch):
    price = decide(client, act(client, save(client), "preview"), "price")
    later = trial_briefing.now() + timedelta(days=21)
    monkeypatch.setattr(trial_briefing, "now", lambda: later)
    assert not client.get(PATH).json()["cards"]
    decide(client, price, "refund", expected=409)
    assert trial_briefing.refresh_saved() == (1, 0)
    assert not client.get(PATH).json()["cards"]


def test_failed_site_does_not_block_other_profiles_or_login(client, monkeypatch):
    first = save(client)
    with db() as conn:
        put(conn, "founder-b", trial_briefing.KIND, "current", {"profile": None})
    assert trial_briefing.refresh_saved() == (1, 1)
    ready = client.get(PATH).json()
    assert ready["version"] == first["version"] + 1
    with db(read_only=True) as conn:
        assert get(conn, "founder-b", trial_briefing.KIND, "current") == {"profile": None}
    for setting in ("GRIGO_AI_MODE", "GRIGO_FOUNDER_AUTH_MODE", "GRIGO_AUTH_MODE", "GRIGO_STORAGE"):
        with monkeypatch.context() as guarded:
            guarded.setenv(setting, "not-a-trial")
            with pytest.raises(ValueError, match="must be enabled"):
                trial_briefing.refresh_saved()
    assert client.get(PATH).json() == ready


def test_copy_cannot_cross_public_releases_or_collection_changes(client):
    site = A["siteId"]
    live = {"siteId": site, "releaseId": "v1", "spec": A["spec"]}
    with db() as conn:
        put(conn, site, "active", "current", live)
    current = save(client)
    for key, value in (("active", {**live, "releaseId": "v2"}), ("collect", False)):
        approved = decide(client, act(client, current, "preview"), "terms")
        with db() as conn:
            put(conn, site, key, "current", value)
        assert not client.get(PATH).json()["cards"]
        decide(client, approved, "price", expected=409)
        assert trial_briefing.refresh_saved() == (1, 0)
        current = client.get(PATH).json()
        assert not current["cards"][0]["preview"] and "trialCopy" not in current["cards"][0]
