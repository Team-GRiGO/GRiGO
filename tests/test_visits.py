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
    body = dict(consent=True, eventId=event, visitorId=visitor, releaseId=release, type=kind, **extra)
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


def test_sessions_require_consent_and_order():
    live()
    body = dict(eventId="n", visitorId="v", releaseId="r1", type="visit", consent=False)
    assert public.post("/sites/founder-a/events", json=body).status_code == 422
    for i in range(3):
        send(f"v{i}", visitId=f"s{i}")
    for i in range(2):
        send(f"s{i}", kind="seen", block="details", visitId=f"s{i}", sequence=1)
    for _ in range(2):
        send("click", kind="click", block="details", visitId="s0", sequence=2)
    path = report().json()["journey"]
    step = path["steps"][1]
    assert (path["visits"], step["seen"], step["clicked"]) == (3, 2, 1)
    assert "30회" in step["advice"]
    send("missing", kind="click", block="details", visitId="s2", sequence=1)
    assert report().json()["journey"]["steps"][1]["missing"] == 1
    live("r2")
    assert "journey" not in report().json()


def prior_visitors(monkeypatch, count=9):
    with monkeypatch.context() as clock:
        at(clock, "2026-12-28T10:00:00+09:00")
        for i in range(count):
            assert send(f"prior{i}", f"person{i}") == 204


def test_move_requires_a_prior_day_and_ten_daily_visitors(monkeypatch):
    title, button, course = PAGE["blocks"]
    live(spec={**PAGE, "blocks": [title, course, button]})
    for i in range(30):
        send(f"v{i}", f"person{i}", visitId=f"s{i}")
        send(f"s{i}", f"person{i}", kind="seen", block="title", visitId=f"s{i}", sequence=1)
    first = report().json()["journey"]
    assert not first.get("move")  # first day, even with 30 people
    assert "조금 더" in first["steps"][2]["advice"]
    with db() as c:
        c.execute("UPDATE visits SET visitor_id='same' WHERE site='founder-a'")
    prior_visitors(monkeypatch, 8)
    assert not report().json()["journey"].get("move")
    send("tenth", "other")
    assert report().json()["journey"]["move"] == "details"


@pytest.mark.parametrize("destination, expected", [("course", None), ("title", "second")])
def test_only_first_button_for_each_destination_can_move(monkeypatch, destination, expected):
    title, button, course = PAGE["blocks"]
    second = dict(button, id="second", targetId=destination)
    live(spec={**PAGE, "blocks": [title, button, course, second]})
    prior_visitors(monkeypatch)
    for i in range(30):
        send(f"v{i}", visitId=f"s{i}")
        for seq, block in enumerate(("title", "details"), 1):
            send(f"{block}{i}", kind="seen", block=block, visitId=f"s{i}", sequence=seq)
    assert report().json()["journey"].get("move") == expected
    response = control.get(
        "/v1/sites/founder-a/reports/visits-founder-a/proposal?base=r1",
        headers={"Authorization": "Bearer dev-a"},
    )
    assert response.status_code == (200 if expected else 409)


def test_reach_offer_requires_owner_approval_and_fresh_release(monkeypatch):
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    title, button, course = PAGE["blocks"]
    live(spec={**PAGE, "blocks": [title, course, button]})
    for i in range(30):
        send(f"v{i}", visitId=f"s{i}", device="mobile", source="external")
        send(f"s{i}", kind="seen", block="title", visitId=f"s{i}", sequence=1)
    headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": "first"}
    root = "/v1/sites/founder-a/"
    prior_visitors(monkeypatch)
    send("orphan", kind="seen", block="title", visitId="lost", sequence=1)
    journey = report().json()["journey"]
    assert journey["visits"] == 30 and journey["move"]
    for days in (7, 30):
        period = control.get(
            f"/v1/sites/founder-a/journey?base=r1&days={days}",
            headers={"Authorization": "Bearer dev-a"},
        ).json()
        assert period["visits"] == 30
        assert period["steps"] == journey["steps"]
        assert "빠져" not in period["steps"][2]["advice"]
    offer = control.get(
        root + "reports/visits-founder-a/proposal?base=r1", headers=headers
    )
    assert offer.status_code == 200, offer.text
    assert report().json()["baseRelease"] == "r1"
    with monkeypatch.context() as quota:
        quota.setattr(visits, "DAILY_EVENTS", 60)
        path = report().json()["journey"]
        assert path["limited"] and not path.get("move")
        assert "집계" in path["summary"]["lines"][1]
        assert control.get(root + "reports/visits-founder-a/proposal?base=r1", headers=headers).status_code == 409
    assert offer.json()["candidate"]["blocks"][1] == button
    approval = {
        key: offer.json()[key] for key in ("candidateHash", "proposalId", "baseRelease")
    }
    with monkeypatch.context() as clock:
        at(clock, "2027-01-09T10:00:00+09:00")
        stale = {**headers, "Idempotency-Key": "expired"}
        assert control.post(root + "releases", json=approval, headers=stale).status_code == 409
    assert (
        control.post(root + "releases", json=approval, headers=headers).status_code
        == 202
    )
    assert report().json()["baseRelease"] != "r1"
    version = report().json()["baseRelease"]
    from admin import tasks

    with db() as c:
        assert all(task.id != version for task in tasks(c) if task.kind == "job")
    at(monkeypatch, "2027-01-05T10:00:00+09:00")
    for i in range(30):
        send(
            f"new{i}",
            visitId=f"n{i}",
            device="mobile",
            source="external",
            release=version,
        )
        send(
            f"seen{i}",
            kind="seen",
            block="details",
            visitId=f"n{i}",
            sequence=1,
            release=version,
        )
    matched = report().json()["journey"]["comparison"]["groups"]
    assert (
        len(matched) == 1
        and matched[0]["seenBefore"] == 0
        and matched[0]["seenAfter"] == 30
    )
    at(monkeypatch, "2027-01-06T10:00:00+09:00")
    send("day8", visitId="later", release=version, device="mobile", source="external")
    assert not report().json()["journey"].get("comparison")
    headers["Idempotency-Key"] = "second"
    assert (
        control.post(root + "releases", json=approval, headers=headers).status_code
        == 409
    )


def test_visit_order_audience_and_summary(monkeypatch):
    live()
    send("v", visitId="s", source="instagram", audience="returning")
    send("click", kind="click", block="details", visitId="s", sequence=3)
    send("seen", kind="seen", block="details", visitId="s", sequence=2)
    send("first", kind="seen", block="title", visitId="s", sequence=1)
    send("legacy", visitId="old")
    path = report().json()["journey"]
    assert path["sources"]["instagram"] == 1
    assert path["audience"] == {"returning": 1, "unknown": 1}
    assert path["routes"] == [dict(count=1, events=[
        dict(type="seen", id="title"), dict(type="seen", id="details"), dict(type="click", id="details")
    ])]
    assert len(path["summary"]["lines"]) == 3
    assert "100.0%" in path["summary"]["lines"][1]
    assert send("bad", visitId="bad", source="https://example.org/private") == 422

    import json
    from workers.ai import provider
    calls = []

    def fake(rules, message, check, *args, **kwargs):
        calls.append(message)
        assert "instagram" not in message
        text = json.dumps({"lines": [g[0] for g in json.loads(message)]})
        return check(json.dumps({"stopReason":"end_turn","output":{"message":{"content":[{"text":text}]}}}).encode())

    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setenv("GRIGO_AI_SUMMARY", "1")
    monkeypatch.setattr(provider, "ask", fake)
    for _ in range(2):
        assert report().json()["journey"]["summary"]["mode"] == "ai"
    assert len(calls) == 1
    send("more", visitId="more")
    assert report().json()["journey"]["summary"]["mode"] == "basic"
    assert len(calls) == 1


def test_invalid_model_summary_falls_back(monkeypatch):
    from workers.ai import provider
    live()
    send("v", visitId="s")
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setenv("GRIGO_AI_SUMMARY", "1")
    monkeypatch.setattr(provider, "ask", lambda r, m, check, *a, **kw: check(b'{"lines":["999"]}'))
    brief = report().json()["journey"]["summary"]
    assert brief["mode"] == "basic"
    assert "계산할 수 없어요" in brief["lines"][1]


def test_section_impression_is_not_an_individual_button_view():
    live(spec=SECTIONS)
    with visits.visit_store() as c:
        for n in range(30):
            for seq, block in enumerate([None, "menu"]):
                visits.record(c, "founder-a", visits.Event(
                    eventId=f"e{n}-{seq}", visitId=f"v{n}", visitorId="v", consent=True,
                    sequence=seq, releaseId="r1", blockId=block, type="seen" if block else "visit",
                ))
    path = report().json()["journey"]
    assert path["sectionBased"] is True
    assert not path.get("move")
    assert "구간" in path["summary"]["lines"][1]


@pytest.mark.parametrize("separate_draft", [True, False])
def test_move_keeps_editable_draft_and_republish(monkeypatch, separate_draft):
    from jobs import save_draft
    from copy import deepcopy

    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    site = "founder-a"
    root = "/v1/sites/founder-a/"
    headers = {"Authorization": "Bearer dev-a"}
    title, button, course = PAGE["blocks"]
    page = {**PAGE, "blocks": [title, course, button]}
    live(spec=page)
    prior_visitors(monkeypatch)
    draft = deepcopy(page)
    if separate_draft:
        draft["blocks"][0]["text"] = "아직 공개하지 않은 초안"
    with db() as c:
        put(c, site, "job", "old", dict(jobId="old", spec=page, revision=2,
                                         baseRelease="r1", status="succeeded"))
        save_draft(c, site, "old", draft)
    for i in range(30):
        send(f"v{i}", visitId=f"s{i}")
        send(f"s{i}", kind="seen", block="title", visitId=f"s{i}", sequence=1)
    offer = control.get(root + "reports/visits-founder-a/proposal?base=r1", headers=headers).json()
    approval = {k: offer[k] for k in ("candidateHash", "proposalId", "baseRelease")}

    def post(path, data):
        return control.post(root + path, headers={**headers, "Idempotency-Key": path + str(len(data))}, json=data)

    assert post("releases", approval).status_code == 202
    saved = control.get(root + "draft", headers=headers).json()
    conflict = control.get(root + "generations/old", headers=headers).json()["conflict"]
    applied = control.get(root + "generations/" + conflict["jobId"], headers=headers).json()
    assert applied["spec"] == offer["candidate"]
    if separate_draft:
        assert saved["spec"] == draft
    else:
        assert saved["jobId"] == applied["jobId"] and saved["spec"] == applied["spec"]
    body = {key: applied[key] for key in ("jobId", "revision", "spec")}
    body["spec"]["blocks"][0]["text"] = "개선 후 수정"
    assert post("draft", dict(body, version=saved["version"])).status_code == 200
    edit = dict(spec=body["spec"], revision=body["revision"], request="더 짧게")
    assert post("generations/" + body["jobId"] + "/edits", edit).status_code == 202
    assert control.post(root+"releases", headers={**headers,"Idempotency-Key":"again"}, json=body).status_code == 202
    assert public.get("/sites/founder-a").json()["spec"] == body["spec"]


def test_period_releases_db_before_processing_each_day(monkeypatch):
    live()
    send("visit", visitId="one")
    original = visits.daily_paths
    processed = []

    def checked(*args):
        for batch in original(*args):
            with db() as other:
                put(other, "another-site", "draft", "current", {"ok": True})
            processed.append(1)
            yield batch

    monkeypatch.setattr(visits, "daily_paths", checked)
    response = control.get("/v1/sites/founder-a/journey?base=r1&days=30",
                           headers={"Authorization": "Bearer dev-a"})
    assert response.json()["visits"] == 1 and len(processed) == 30
