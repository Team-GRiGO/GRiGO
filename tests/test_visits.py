from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from main import app
from runtime import app as public_app

from packages import visits
from packages.local import db, put
from packages.sitespec import A, B

control, public = TestClient(app), TestClient(public_app)
PAGE = A["spec"]  # title, details (button), course


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    at(monkeypatch, "2026-12-29T10:00:00+09:00")


def at(monkeypatch, moment):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(moment).astimezone(tz)

    monkeypatch.setattr(visits, "datetime", Clock)


def live(release="r1", spec=PAGE, site="founder-a"):
    with db() as c:
        put(c, site, "active", "current", {"siteId": site, "releaseId": release, "spec": spec})


def send(event, visitor="v1", kind="visit", block=None, release="r1", site="founder-a", **extra):
    body = dict(eventId=event, visitorId=visitor, releaseId=release, type=kind, **extra)
    if block:
        body["blockId"] = block
    return public.post(f"/sites/{site}/events", json=body).status_code


def report(site="a", owner=None):
    headers = {"Authorization": f"Bearer dev-{owner or site}"}
    return control.get(f"/v1/sites/founder-{site}/report", headers=headers)


def switch(on, site="a", owner=None):
    headers = {"Authorization": f"Bearer dev-{owner or site}"}
    return control.post(
        f"/v1/sites/founder-{site}/collect", headers=headers, json={"collect": on}
    )


def rows():
    with visits.visit_store() as c:
        return c.execute("SELECT COUNT(*) FROM visits").fetchone()[0]


def test_people_are_counted_once():
    live()
    for i, who in enumerate(["v1", "v1", "v2"]):
        assert send(f"visit{i}", who) == 204
        assert send(f"title{i}", who, "seen", "title") == 204
    for i in range(3):
        assert send(f"click{i}", "v1", "click", "details") == 204
    body = report().json()
    assert body == {
        "synthetic": False,
        "reportId": "visits-founder-a",
        "asOf": "2026-12-29",
        "timezone": "Asia/Seoul",
        "dailyVisitors": [0, 0, 0, 0, 0, 0, 2],
        "baseRelease": "r1",
        "siteName": PAGE["blocks"][0]["text"],
        # The click counts as seeing the button, so clicked is never above seen.
        "cta": {"seen": 1, "clicked": 1},
        "reach": [
            {"name": PAGE["blocks"][0]["text"], "seen": 2},
            {"name": PAGE["blocks"][1]["text"], "seen": 1},
            {"name": PAGE["blocks"][2]["text"], "seen": 0},
        ],
    }


def test_same_event_id_is_stored_once(monkeypatch):
    live()
    assert send("e1", "v1") == 204
    at(monkeypatch, "2026-12-30T00:10:00+09:00")
    assert send("e1", "v2", "seen", "title") == 204
    assert rows() == 1
    assert report().json()["dailyVisitors"] == [0, 0, 0, 0, 0, 1, 0]


def test_days_change_at_midnight_in_korea(monkeypatch):
    live()
    at(monkeypatch, "2026-12-29T14:59:00+00:00")
    send("e1", "v1", "click", "details")
    at(monkeypatch, "2026-12-29T15:01:00+00:00")
    send("e2", "v2", "seen", "title")
    body = report().json()
    assert (body["asOf"], body["dailyVisitors"][-2:]) == ("2026-12-30", [1, 1])
    assert body["cta"] == {"seen": 0, "clicked": 0}
    assert body["before"]["cta"] == {"seen": 1, "clicked": 1}


def test_eighth_day_is_left_out(monkeypatch):
    live()
    send("e1")
    at(monkeypatch, (datetime(2026, 12, 29) + timedelta(days=7)).isoformat() + "+09:00")
    assert report().json()["dailyVisitors"] == [0] * 7


def test_reaction_follows_the_live_release(monkeypatch):
    live()
    send("e1", "v1", "click", "details")
    at(monkeypatch, "2026-12-30T10:00:00+09:00")
    live("r2")
    assert send("old", "v2", "seen", "title") == 409
    assert send("e2", "v2", "seen", "title", release="r2") == 204
    body = report().json()
    assert body["dailyVisitors"][-2:] == [1, 1]
    assert body["reach"][0]["seen"] == 1
    assert "before" not in body


SECTIONS = {
    "schemaVersion": 2,
    "pageType": "landing",
    "siteName": "공방",
    "theme": "clean-blue",
    "blocks": [
        {"id": i, "type": kind, "variant": "basic", "props": props}
        for i, kind, props in (
            ("menu", "SiteHeaderCta", {"button": {"label": "신청", "action": "open-apply"}}),
            ("hero", "HeroFull", {"title": {"line1": "첫 줄", "line2": "둘째 줄"}}),
            ("about", "AboutSection", {"segments": [{"text": "공방 "}, {"icon": "chart"}, {"text": " 소개"}]}),
            ("cards", "ToolCards", {
                "heading": {"title": "도구"},
                "cards": [{"button": {"label": "신청", "target": "open-apply"}}],
            }),
            ("news", "NewsCards", {
                "heading": {"title": "소식"}, "cards": [{"title": "open-apply", "target": "cards"}],
            }),
            ("photos", "PhotoStrip", {"images": []}),
            ("foot", "SiteFooter", {"links": []}),
        )
    ],
}


def test_section_page(monkeypatch):
    live(spec=SECTIONS)
    assert public.get("/sites/founder-a").json()["collect"] is True
    names = ["첫 줄 둘째 줄", "공방 소개", "도구", "소식", "사진", "맨 아래 정보"]
    body = report().json()
    assert body["siteName"] == "공방"
    assert body["reach"] == [{"name": n, "seen": 0} for n in names]
    assert body["cta"] == {"seen": 0, "clicked": 0}

    assert send("e1") == 204
    assert send("e2", kind="seen", block="hero") == 204
    assert send("e3", kind="click", block="cards") == 204
    assert send("e4", "v2", "click", "menu") == 204
    # Neither has a button to apply. The words of a card do not make one.
    assert send("e5", kind="click", block="hero") == 422
    assert send("e6", kind="click", block="news") == 422
    body = report().json()
    assert body["dailyVisitors"][-1] == 2
    assert body["cta"] == {"seen": 2, "clicked": 2}
    assert [p["seen"] for p in body["reach"]] == [1, 0, 1, 0, 0, 0]


def test_yesterday_with_visits_only_is_still_compared(monkeypatch):
    live()
    send("e1", "v1")
    at(monkeypatch, "2026-12-30T10:00:00+09:00")
    send("e2", "v2", "seen", "title")
    assert report().json()["before"]["reach"][0]["seen"] == 0


def test_page_without_button_has_no_cta():
    live(spec={**PAGE, "blocks": [PAGE["blocks"][0]]})
    assert "cta" not in report().json()


@pytest.mark.parametrize(
    "event",
    [
        dict(kind="seen", block="missing"),
        dict(kind="click", block="title"),
        dict(kind="seen"),
        dict(kind="visit", block="title"),
        dict(kind="scroll"),
        dict(name="홍길동"),
        dict(visitor="a@b.example"),
    ],
)
def test_bad_events_are_refused(event):
    live()
    assert send("e1", **event) == 422
    assert rows() == 0


def test_sites_that_are_not_public():
    assert send("e1") == 404
    assert send("e1", site="nobody") == 404
    assert report().status_code == 404
    live()
    with db() as c:
        put(c, "founder-a", "publication", "reopenUntil", 1)
    assert send("e1") == 404
    assert report().status_code == 404


def test_switch_applies_at_once_and_keeps_old_events():
    live()
    assert public.get("/sites/founder-a").json()["collect"] is True
    send("e1", "v1")
    assert switch(False).json() == {"collect": False}
    assert public.get("/sites/founder-a").json()["collect"] is False
    assert send("e2", "v2") == 403
    headers = {"Authorization": "Bearer dev-a"}
    assert control.get("/v1/sites/founder-a/collect", headers=headers).json() == {"collect": False}
    switch(True)
    assert send("e3", "v3") == 204
    assert report().json()["dailyVisitors"][-1] == 2


def test_sites_stay_apart():
    live()
    assert send("e1", "v1", site="founder-b", release="v1") == 204
    # The same event id in another site is another event.
    assert send("e1", "v1") == 204
    switch(False, "b")
    assert public.get("/sites/founder-a").json()["collect"] is True
    assert report().json()["dailyVisitors"][-1] == 1
    assert report("a", owner="b").status_code == 403
    assert switch(False, "a", owner="b").status_code == 403


def test_founder_b_keeps_the_prepared_report():
    send("e1", site="founder-b", release="v1")
    body = report("b").json()
    assert body["synthetic"] is True
    assert body["dailyVisitors"] == B["dailyVisitors"]
    assert body["incidents"] == B["incidents"]
    assert not {"cta", "reach", "before", "siteName"} & set(body)


def test_daily_limit(monkeypatch):
    monkeypatch.setattr(visits, "DAILY_EVENTS", 2)
    live()
    assert [send(f"e{i}", f"v{i}") for i in range(3)] == [204, 204, 429]
    # An event already stored is not a new one.
    assert send("e1", "v1") == 204
    assert send("b1", site="founder-b", release="v1") == 204


def test_split_databases_do_not_collect(monkeypatch):
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "1")
    assert send("e1") == 501
    assert switch(False).status_code == 501


def test_hidden_buttons_are_not_expected():
    """뺀 신청 버튼은 누를 수 있는 버튼으로 세지 않는다. 공개 점검도 같은 함수를 쓴다."""
    button = {"label": "신청", "action": "open-apply"}
    block = {"id": "a", "type": "Cards", "props": {"button": button, "cards": [{"title": "가", "button": button}]}}
    assert visits.has_button(block)
    assert visits.has_button({**block, "hidden": ["button.label"]})
    assert visits.has_button({**block, "hidden": ["cards.0"]})
    assert not visits.has_button({**block, "hidden": ["button.label", "cards.0"]})
    assert not visits.has_button({**block, "hidden": ["button.label", "cards.0.button.label"]})
