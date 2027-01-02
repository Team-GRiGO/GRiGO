"""Connection exercises use disposable data and never consume live notices."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from inspect import signature
from xml.etree import ElementTree

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from packages import modules
from packages.local import db, get, put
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


def published_catalog(client, release, *pages):
    publish(release)
    with db() as c:
        put(c, "founder-a", "published-pages", "current", list(pages))
        # Only items still in the site's catalog have a visitor page.
        for page in pages:
            for item in page.get("entries") or ():
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    put(c, "founder-a", "catalog-item", item["id"], {"visible": True})
    return client.get(A, headers=AUTH).json()["search"]


def save_search(client, release, path, *, listed=False, title="저장한 제목"):
    return client.post(
        A + "/metadata",
        json={
            "releaseId": release,
            "path": path,
            "title": title,
            "description": "별도 설명",
            "listed": listed,
        },
        headers=AUTH,
    )


def assert_search_urls(search, paths):
    locs = ElementTree.fromstring(search["sitemap"]).findall(".//{*}loc")
    root = search["pages"][0]["canonical"]
    assert [loc.text for loc in locs] == [root + path for path in paths]
    for page in search["pages"]:
        assert page["canonical"] == root + page["path"]
        assert f'<link rel="canonical" href="{page["canonical"]}">' in page["head"]
        assert ("noindex,nofollow" in page["head"]) == (page["path"] not in paths)


def test_search_identity_survives_rename_reuse_and_restore(client):
    original = {"pageId": "P_one", "kind": "article", "path": "events", "title": "소식"}
    published_catalog(client, "r1", original)
    first = save_search(client, "r1", "events").json()["search"]
    assert_search_urls(first, [""])
    changed = published_catalog(
        client,
        "r2",
        original | {"path": "news"},
        {"pageId": "P_two", "kind": "list", "path": "events", "title": "새 목록"},
    )
    assert changed["revision"] != first["revision"]
    assert_search_urls(changed, ["", "events"])
    _, moved, replacement = changed["pages"]
    assert moved["title"] == "저장한 제목" and moved["description"] == "별도 설명"
    assert replacement["title"] == replacement["description"] == "새 목록"
    assert save_search(client, "r1", "events").status_code == 409
    assert save_search(client, "r2", "events", title="목록 전용").status_code == 200
    restored = published_catalog(client, "r3", original)
    assert_search_urls(restored, [""])
    assert restored["pages"][1]["head"] == first["pages"][1]["head"]
    with db() as c:
        put(c, "founder-b", "published-pages", "current", [original])
    second = client.get(B, headers=SECOND).json()["search"]
    assert second["pages"][1]["title"] == "소식" and second["pages"][1]["listed"]
    assert second["pages"][1]["canonical"] != restored["pages"][1]["canonical"]


def test_legacy_opt_out_requires_review_without_transferring_text(client):
    publish()
    assert save_search(client, "v1", "open").status_code == 200
    moved = {
        "pageId": "pageA",
        "kind": "article",
        "path": "program",
        "title": "프로그램",
    }
    reused = {"pageId": "pageB", "kind": "article", "path": "open", "title": "소개"}
    review = published_catalog(client, "v2", moved, reused)
    assert_search_urls(review, [""])
    for page in review["pages"][1:]:
        assert page["title"] == page["description"] in {"프로그램", "소개"}
    old_address = {"path": "open", "title": "다른 일정"}
    assert_search_urls(published_catalog(client, "v2b", moved, old_address), [""])
    # Only the original identity in the same publication proves coexistence.
    same = published_catalog(client, "v2b2", moved, {"path": "open", "title": "일정"})
    assert_search_urls(same, ["", "program"])
    published_catalog(client, "v2c", moved, reused)
    confirmed = save_search(client, "v2c", "program", listed=True).json()["search"]
    assert_search_urls(confirmed, ["", "program"])
    assert_search_urls(
        published_catalog(client, "v3", moved | {"path": "session"}, reused),
        ["", "session"],
    )
    publish("v4")
    legacy = client.get(A, headers=AUTH).json()["search"]
    assert_search_urls(legacy, [""])
    assert legacy["pages"][1]["description"] == "별도 설명"


@pytest.mark.parametrize("path", ["events", "news"])
@pytest.mark.parametrize("previous", [False, True])
def test_restored_legacy_page_needs_review_after_an_id_exclusion(client, path, previous):
    legacy = {"path": "events", "title": "구형 일정"}
    published_catalog(client, "v1", legacy)
    if previous:
        assert save_search(client, "v1", "events", title="구형 정보", listed=True).status_code == 200
    current = {"pageId": "P_one", "kind": "article", "path": path, "title": "일정"}
    published_catalog(client, "v2", current)
    assert save_search(client, "v2", path, title="개별 페이지 정보").status_code == 200
    restored = published_catalog(client, "v3", legacy)
    assert_search_urls(restored, [""])
    page = restored["pages"][1]
    assert page["reviewRequired"]
    assert page["title"] == ("구형 정보" if previous else "구형 일정")
    assert page["description"] == ("별도 설명" if previous else "구형 일정")
    assert save_search(client, "v2", path, listed=True).status_code == 409
    confirmed = save_search(client, "v3", "events", title="복원 확인", listed=True).json()["search"]
    assert_search_urls(confirmed, ["", "events"])
    assert "reviewRequired" not in confirmed["pages"][1]
    again = published_catalog(client, "v4", current)
    assert_search_urls(again, [""])
    assert again["pages"][1]["title"] == "개별 페이지 정보"
    assert_search_urls(published_catalog(client, "v5", legacy), ["", "events"])


@pytest.mark.parametrize("last_listed", [True, False])
def test_reviewing_the_transition_releases_new_id_and_detail_defaults(client, last_listed):
    legacy = {"path": "events", "title": "구형 일정"}
    moved = {"path": "news", "title": "일정", "pageId": "P_one"}
    reused = {"path": "events", "title": "소식", "pageId": "P_two"}
    extra = {"path": "list", "title": "목록", "pageId": "P_three"}
    detail = {"path": "more", "title": "상세", "pageId": "P_more", "kind": "detail",
              "entries": [{"id": "one", "name": "첫 항목"}]}
    published_catalog(client, "r0", moved)
    assert save_search(client, "r0", "news", title="이전 정보", listed=True).status_code == 200
    published_catalog(client, "r1", legacy)
    assert save_search(client, "r1", "events").status_code == 200
    pending = published_catalog(client, "r2", moved, reused, detail)
    assert_search_urls(pending, [""])
    assert all(p["reviewRequired"] for p in pending["pages"][1:])
    assert pending["pages"][2]["description"] == "소식"
    partial = save_search(client, "r2", "news", listed=True).json()["search"]
    assert_search_urls(partial, ["", "news"])
    assert save_search(client, "r2", "events").status_code == 200
    confirmed = save_search(client, "r2", "more?item=one", listed=last_listed).json()["search"]
    assert not any(p.get("reviewRequired") for p in confirmed["pages"])
    detail["entries"].append({"id": "two", "name": "추가 항목"})
    later = published_catalog(client, "r3", moved, extra, detail)
    expected = ["", "news", "list"]
    if last_listed:
        expected.append("more?item=one")
    assert_search_urls(later, [*expected, "more?item=two"])
    restored = published_catalog(client, "r4", legacy)
    assert_search_urls(restored, [""])
    assert restored["pages"][1]["description"] == "별도 설명"
    # A fresh opt-out after the previous review starts a new confirmation.
    assert save_search(client, "r4", "events", listed=True).status_code == 200
    assert save_search(client, "r4", "events", listed=False).status_code == 200
    renewed = published_catalog(client, "r5", moved, extra, detail)
    assert_search_urls(renewed, [""])
    assert renewed["pages"][1]["reviewRequired"]


def legacy_page(text):
    return {
        "path": "about", "title": "소개",
        "spec": {"schemaVersion": 1, "pageType": "landing",
                 "blocks": [{"id": "copy", "type": "text", "text": text}]},
    }


@pytest.mark.parametrize("restore", [True, False])
def test_completed_review_does_not_move_back_after_a_partial_restore_or_edit(client, restore):
    first = legacy_page("A")
    second = {"path": "archive", "title": "자료"}
    known = {"pageId": "p_known", "path": "news", "title": "소식"}
    added = {"pageId": "p_new", "path": "events", "title": "행사"}
    default = {"pageId": "p_two", "path": "extra", "title": "안내"}
    detail = {"pageId": "p_more", "path": "details", "title": "상세", "kind": "detail",
              "entries": [{"id": "one", "name": "예약"}]}
    published_catalog(client, "a", first)
    assert save_search(client, "a", "about").status_code == 200
    published_catalog(client, "b", second, *([] if restore else [known]))
    assert save_search(client, "b", "archive").status_code == 200
    pending = published_catalog(client, "ids", known, added)
    assert_search_urls(pending, [""])
    assert save_search(client, "ids", "news", listed=True).status_code == 200
    assert save_search(client, "ids", "events", listed=True).status_code == 200
    expected = ["", "news", "events", "extra", "details?item=one"]
    assert_search_urls(published_catalog(client, "later", known, added, default, detail), expected)
    if restore:
        published_catalog(client, "back", first, second)
        assert save_search(client, "back", "archive", listed=True).status_code == 200
    else:
        assert save_search(client, "later", "news", listed=True, title="수정한 소식").status_code == 200
    final = published_catalog(client, "again", known, added, default, detail)
    assert_search_urls(final, expected)
    assert not any(p.get("reviewRequired") for p in final["pages"])
    with db() as c:
        from packages.trial_connections import _legacy_key

        initial = get(c, "founder-a", "trial-seo", _legacy_key(first))
        assert initial["reviewedForIds"] == initial["decision"] == 1


@pytest.mark.parametrize("include_old", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
def test_reviewing_one_converted_page_cannot_release_a_still_legacy_exclusion(client, include_old, reverse):
    about = legacy_page("본문")
    other = {"path": "old", "title": "기록"}
    known = dict(other, pageId="p_old")
    converted = dict(about, pageId="p_about")
    published_catalog(client, "legacy", about, other)
    for path in (["old", "about"] if reverse else ["about", "old"]):
        assert save_search(client, "legacy", path, listed=False).status_code == 200

    mixed = published_catalog(client, "mixed", about, known)
    assert mixed["pages"][2]["reviewRequired"]
    assert save_search(client, "mixed", "old", listed=include_old).status_code == 200
    # A previous application version may have left a global high-water mark.
    # It proves nothing about an individual page that was still legacy.
    with db() as c:
        put(c, "founder-a", "trial-seo-review", "ids", 2)
    later = published_catalog(client, "converted", converted, known)
    assert later["pages"][1]["reviewRequired"] and not later["pages"][1]["listed"]
    assert_search_urls(later, ["", "old"] if include_old else [""])
    final = save_search(client, "converted", "about", listed=True).json()["search"]
    assert_search_urls(final, ["", "about", "old"] if include_old else ["", "about"])


@pytest.mark.parametrize(("missing", "path", "title"), [
    (None, "about", "소개"),
    (None, "about", "새 이름"),
    (None, "moved", "소개"),
    (None, "moved", "새 이름"),
    ({"hidden": True}, "about", "소개"),
    ({"visible": False}, "moved", "새 이름"),
])
def test_reviewing_one_id_does_not_release_an_absent_legacy_page(client, missing, path, title):
    from packages.trial_connections import _legacy_key

    about = legacy_page("구형")
    old = {"path": "old", "title": "기록"}
    known = dict(old, pageId="p_old")
    published_catalog(client, "v1", about, old)
    for name in ("about", "old"):
        assert save_search(client, "v1", name).status_code == 200
    partial = [] if missing is None else [about | missing]
    published_catalog(client, "v2", *partial, known)
    assert save_search(client, "v2", "old", listed=True).status_code == 200
    with db() as c:
        saved = get(c, "founder-a", "trial-seo", _legacy_key(about))
        assert "reviewedForIds" not in saved
    converted = {"pageId": "p_about", "path": path, "title": title}
    pending = published_catalog(client, "v3", converted, known)
    assert_search_urls(pending, ["", "old"])
    page = pending["pages"][1]
    assert page["reviewRequired"] and page["title"] == page["description"] == title
    assert "noindex,nofollow" in page["head"]
    assert save_search(client, "v3", path, listed=True, title="새 결정").status_code == 200
    extra = {"pageId": "p_new", "path": "new", "title": "새 글"}
    later = published_catalog(client, "v4", converted | {"path": "next"}, known, extra)
    assert_search_urls(later, ["", "next", "old", "new"])
    assert later["pages"][1]["title"] == "새 결정"


def test_id_review_needs_new_proof_and_does_not_release_another_identity(client):
    from packages.trial_connections import _legacy_key

    old = legacy_page("본문")
    published_catalog(client, "one", old)
    assert save_search(client, "one", "about").status_code == 200
    with db() as c:
        key = _legacy_key(old)
        saved = get(c, "founder-a", "trial-seo", key)
        put(c, "founder-a", "trial-seo", key, {**saved, "reviewedForIds": saved["decision"]})
    current = dict(old, pageId="p_a")
    pending = published_catalog(client, "two", current)
    assert pending["pages"][1]["reviewRequired"]
    assert save_search(client, "two", "about", listed=True).status_code == 200
    reused = dict(current, pageId="p_other", title="다른 페이지")
    moved = dict(current, pageId="p_moved", path="more")
    new = dict(current, pageId="p_fresh", path="fresh", title="새 제목")
    result = published_catalog(client, "three", reused, moved, new)
    assert_search_urls(result, ["", "fresh"])
    assert all(page["reviewRequired"] for page in result["pages"][1:3])
    assert result["pages"][1]["title"] == result["pages"][1]["description"] == "다른 페이지"
    assert_search_urls(published_catalog(client, "back", current, new), ["", "about", "fresh"])


@pytest.mark.parametrize("hidden", [False, True])
def test_later_coexistence_disproves_a_reviewed_conversion(client, hidden):
    old = legacy_page("구형")
    published_catalog(client, "old", old)
    assert save_search(client, "old", "about").status_code == 200
    claimed = dict(old, pageId="p_first")
    published_catalog(client, "first", claimed)
    assert save_search(client, "first", "about", listed=True).status_code == 200
    separate = dict(claimed, path="another", title="별도 페이지")
    assert_search_urls(published_catalog(client, "both", dict(old, hidden=hidden), separate), ["", "another"])
    changed = dict(old, pageId="p_actual", path="moved", title="바뀐 제목")
    final = published_catalog(client, "new", changed, separate)
    assert_search_urls(final, ["", "another"])
    assert final["pages"][1]["reviewRequired"]


def test_same_legacy_path_requires_distinct_title_evidence_for_each_decision(client):
    from packages.trial_connections import _legacy_key

    first = legacy_page("첫 글")
    second = dict(first, title="다른 제목")
    for release, page in (("one", first), ("two", second)):
        published_catalog(client, release, page)
        assert save_search(client, release, "about").status_code == 200
    published_catalog(client, "id", dict(first, pageId="p_first"))
    assert save_search(client, "id", "about", listed=True).status_code == 200
    with db() as c:
        assert get(c, "founder-a", "trial-seo", _legacy_key(first))["reviewedByIdV2"] == "id:p_first"
        assert "reviewedByIdV2" not in get(c, "founder-a", "trial-seo", _legacy_key(second))
    moved = dict(second, path="moved", pageId="p_second", title="변경")
    now = published_catalog(client, "moved", moved)
    assert_search_urls(now, [""])
    assert now["pages"][1]["reviewRequired"]


def test_one_detail_template_cannot_consume_two_legacy_exclusions(client):
    first, second = legacy_page("본문"), {"path": "archive", "title": "기록"}
    published_catalog(client, "old", first, second)
    for path in ("archive", "about"):
        assert save_search(client, "old", path).status_code == 200
    detail = dict(second, pageId="p_log", kind="detail", entries=[{"id": "one"}, {"id": "two"}])
    published_catalog(client, "partial", detail)
    for item in ("one", "two"):
        assert save_search(client, "partial", "archive?item=" + item, listed=True).status_code == 200
    unreviewed = {"path": "moved", "title": "다른 이름", "pageId": "p_a"}
    later = published_catalog(client, "later", detail, unreviewed)
    assert_search_urls(later, ["", "archive?item=one", "archive?item=two"])
    assert later["pages"][-1]["reviewRequired"]


def test_later_coexistence_distinguishes_new_ids_without_reviewing_unknown_pages(client):
    old = legacy_page("원본")
    known = {"pageId": "p_new", "path": "news", "title": "소식"}
    detail = {"pageId": "p_detail", "path": "details", "title": "상세", "kind": "detail",
              "entries": [{"id": "one", "name": "예약"}]}
    published_catalog(client, "first", old)
    assert save_search(client, "first", "about", title="기존 소개").status_code == 200
    mixed = published_catalog(client, "mixed", legacy_page("본문 수정"), known, detail)
    assert_search_urls(mixed, ["", "news", "details?item=one"])
    assert mixed["pages"][1]["title"] == "기존 소개"
    assert mixed["pages"][2]["description"] == "소식"
    # Removing the legacy page must not revert the proof of coexistence.
    detail["entries"].append({"id": "two", "name": "항목"})
    unknown = {"pageId": "p_other", "path": "about", "title": "다른 페이지"}
    later = published_catalog(client, "later", known | {"path": "new"}, detail, unknown)
    assert_search_urls(later, ["", "new", "details?item=one", "details?item=two"])
    assert later["pages"][-1]["reviewRequired"]
    assert later["pages"][-1]["description"] == "다른 페이지"
    assert_search_urls(published_catalog(client, "back", old, known), ["", "news"])


def test_legacy_body_edits_keep_text_and_the_latest_search_decision(client, monkeypatch):
    from main import app

    from packages.sitespec import A as sample

    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_PAGE_LINKS", "0")
    control = browser(app)
    root = "/v1/sites/founder-a/"

    def release(key, body):
        response = control.post(root + "releases", json=body, headers=AUTH | {"Idempotency-Key": key})
        assert response.status_code == 202, response.text
        return client.get(A, headers=AUTH).json()["search"]

    def publish_body(version, text):
        created = control.post(
            root + "generations", json={"prompt": sample["prompt"]},
            headers=AUTH | {"Idempotency-Key": f"generate-{version}"},
        )
        job = control.get(root + "generations/" + created.json()["jobId"], headers=AUTH).json()
        draft = {field: job[field] for field in ("jobId", "revision", "spec")}
        return release(f"publish-{version}", dict(draft, pages=[legacy_page(text)], pagesVersion=version))

    first = publish_body(0, "처음")["pages"][1]["releaseId"]
    saved = save_search(client, first, "about").json()["search"]
    edited = publish_body(1, "본문 수정")
    assert_search_urls(edited, [""])
    assert edited["pages"][1]["head"] == saved["pages"][1]["head"]
    assert "reviewRequired" not in edited["pages"][1]
    assert edited["revision"] != saved["revision"]
    second = edited["pages"][1]["releaseId"]
    included = save_search(client, second, "about", listed=True, title="확인한 제목").json()["search"]
    changed = publish_body(2, "다시 수정")
    history = control.get(root + "releases", headers=AUTH).json()
    assert len(history) == 3
    restored = release("restore", {
        "expectedGeneration": 3, "targetGeneration": 1, "targetHash": history[-1]["specHash"]
    })
    assert restored["pages"][1]["releaseId"] not in (first, second, changed["pages"][1]["releaseId"])
    for current in [changed, restored]:
        assert_search_urls(current, ["", "about"])
        assert current["pages"][1]["head"] == included["pages"][1]["head"]
        assert "reviewRequired" not in current["pages"][1]
    assert save_search(client, second, "about").status_code == 409


@pytest.mark.parametrize("old_format", ["path", "snapshot"])
def test_legacy_metadata_migrates_only_matching_publications(client, old_format):
    keys = []
    with db() as c:
        for decision, text in [(2, "두 번째"), (1, "첫 번째")]:
            if old_format == "path" and decision == 1:
                continue
            page = legacy_page(text)
            key = "about"
            if old_format == "snapshot":
                digest = hashlib.sha256(json.dumps(page, sort_keys=True).encode()).hexdigest()
                key = f"legacy:about:{digest}"
            release = f"old-{decision}"
            keys.append(key)
            put(c, "founder-a", "release-history", str(decision), {"releaseId": release, "pages": [page]})
            put(c, "founder-a", "trial-seo", key, {
                "path": "about", "title": text, "description": "당시 설정", "releaseId": release,
                "listed": decision == 2, "decision": decision,
            })
    for release, text in [("new", "수정"), ("restored", "첫 번째")]:
        current = published_catalog(client, release, legacy_page(text))
        assert_search_urls(current, ["", "about"])
        page = current["pages"][1]
        assert (page["title"], page["description"]) == ("두 번째", "당시 설정")
    replacement = published_catalog(client, "different", legacy_page("수정") | {"title": "다른 안내"})
    assert_search_urls(replacement, ["", "about"])
    assert replacement["pages"][1]["description"] == "다른 안내"
    assert save_search(client, "different", "about", title="새 안내").status_code == 200
    with db() as c:
        assert all(get(c, "founder-a", "trial-seo", key) is None for key in keys)
    restored = published_catalog(client, "previous", legacy_page("재공개"))
    assert_search_urls(restored, [""])
    assert restored["pages"][1]["title"] == "두 번째"
    assert restored["pages"][1]["reviewRequired"]


@pytest.mark.parametrize("with_detail", [False, True], ids=["legacy", "with-detail"])
def test_read_only_preview_and_stale_save_do_not_migrate_metadata(client, with_detail):
    from packages import trial_connections

    publish("current")
    old = {"path": "open", "title": "일정"}
    stable = trial_connections._legacy_key(old)
    row = {"releaseId": "source", "path": "open", "listed": False, "title": "개별 제목", "description": "설명"}
    with db() as c:
        if not with_detail:
            put(c, "founder-a", "published-pages", "current", [old])
        put(c, "founder-a", "trial-seo", "open", row)
        put(c, "founder-a", "release-history", "1", {"releaseId": "source", "pages": [old]})
        preview = trial_connections.search(c, "founder-a")
        assert preview["pages"][1]["title"] == "개별 제목"
        assert_search_urls(preview, [""])
        assert get(c, "founder-a", "trial-seo", "open") == row
        assert get(c, "founder-a", "trial-seo", stable) is None
    assert save_search(client, "source", "open", listed=True).status_code == 409
    with db() as c:
        assert get(c, "founder-a", "trial-seo", "open") == row
        assert get(c, "founder-a", "trial-seo", stable) is None
    assert client.get(A, headers=AUTH).json()["search"] == preview
    with db() as c:
        assert get(c, "founder-a", "trial-seo", "open") is None
        # An empty detail template has no search URL, but its published ID
        # proves it is distinct from the legacy page beside it.
        expected = row | {"separate": ["id:p_detail"]} if with_detail else row
        assert get(c, "founder-a", "trial-seo", stable) == expected


def test_metadata_dashboard_caches_unmatched_history_until_a_new_archive_entry(client, monkeypatch):
    from packages import trial_connections

    about = legacy_page("본문")
    with db() as c:
        put(c, "founder-a", "trial-seo", "about", {
            "path": "about", "releaseId": "lost", "title": "보관한 설정",
            "description": "기존 정보", "listed": False,
        })
        put(c, "founder-a", "release-history", "1", {"releaseId": "different", "pages": [about]})
    reads = []
    records = trial_connections._records

    def track(c, site, kind):
        if kind == "release-history":
            reads.append(site)
        return records(c, site, kind)

    monkeypatch.setattr(trial_connections, "_records", track)
    initial = published_catalog(client, "current", about)
    assert_search_urls(initial, [""])
    assert initial["pages"][1]["title"] == "소개"
    assert client.get(A, headers=AUTH).json()["search"] == initial
    assert reads == ["founder-a"]
    with db() as c:
        before = get(c, "founder-a", "trial-seo", "about")
        assert before["checkedHistorySize"] == 1
    assert save_search(client, "stale", "", listed=True).status_code == 409
    with db() as c:
        assert get(c, "founder-a", "trial-seo", "about") == before
        put(c, "founder-a", "release-history", "2", {"releaseId": "lost", "pages": [about]})
    restored = client.get(A, headers=AUTH).json()["search"]
    assert_search_urls(restored, [""])
    assert restored["pages"][1]["title"] == "보관한 설정"
    assert client.get(A, headers=AUTH).json()["search"] == restored
    assert reads == ["founder-a", "founder-a"]
    with db() as c:
        assert get(c, "founder-a", "trial-seo", "about") is None
        stable = get(c, "founder-a", "trial-seo", trial_connections._legacy_key(about))
        assert stable["title"] == "보관한 설정" and not stable["listed"]


def test_mixed_search_exclusions_do_not_change_unrelated_legacy_pages(client):
    about = legacy_page("소개글")
    news = {"path": "news", "title": "소식", "pageId": "p_news", "kind": "article"}
    detail = {"path": "info", "title": "상세", "pageId": "p_info", "kind": "detail",
              "entries": [{"id": "item_one", "name": "오전"}]}
    published_catalog(client, "mix", about, news, detail)
    first = save_search(client, "mix", "news").json()["search"]
    assert_search_urls(first, ["", "about", "info?item=item_one"])
    assert save_search(client, "mix", "about", listed=True, title="소개글 설정").status_code == 200
    second = save_search(client, "mix", "info?item=item_one").json()["search"]
    assert_search_urls(second, ["", "about"])
    assert "reviewRequired" not in second["pages"][1]
    for version, rest in [("edit", [news, detail]), ("restore", []), ("again", [detail, news])]:
        current = published_catalog(client, version, legacy_page("수정"), *rest)
        assert_search_urls(current, ["", "about"])
        assert current["pages"][1]["title"] == "소개글 설정"


def test_existing_id_exclusion_in_a_mixed_release_is_not_a_rollback(client):
    # Older decisions didn't record which legacy pages were present.
    with db() as c:
        put(c, "founder-a", "trial-seo", "id:p_news", {
            "path": "news", "title": "기존 검색 정보", "description": "소식",
            "releaseId": "prior", "listed": False, "decision": 3,
        })
    news = {"path": "new-address", "title": "소식", "pageId": "p_news"}
    current = published_catalog(client, "mixed", legacy_page("본문"), news)
    assert_search_urls(current, ["", "about"])
    assert current["pages"][1]["title"] == "소개"
    assert current["pages"][2]["title"] == "기존 검색 정보"


def test_legacy_exclusion_skips_known_peers_but_does_not_approve_a_later_conversion(client):
    known = {"pageId": "p_known", "path": "news", "title": "소식"}
    published_catalog(client, "mix", legacy_page("본문"), known)
    saved = save_search(client, "mix", "about").json()["search"]
    assert_search_urls(saved, ["", "news"])
    assert save_search(client, "mix", "news", listed=True).status_code == 200
    converted = {"pageId": "p_new", "path": "about", "title": "새 소개"}
    changed = published_catalog(client, "converted", known, converted)
    assert_search_urls(changed, ["", "news"])
    assert changed["pages"][2]["reviewRequired"]


def test_legacy_path_reuse_does_not_copy_prior_text_or_opt_in(client):
    first = {"path": "events", "title": "소식"}
    replacement = {"path": "events", "title": "다른 페이지"}
    published_catalog(client, "old", first)
    assert save_search(client, "old", "events", title="기존 설정").status_code == 200
    changed = published_catalog(client, "new", replacement)
    assert_search_urls(changed, [""])
    assert changed["pages"][1]["title"] == changed["pages"][1]["description"] == "다른 페이지"
    assert save_search(client, "new", "events", title="별개", listed=True).status_code == 200
    # Reviewing another ID while a different title occupies the old URL
    # cannot resolve the original opt-out.
    mixed = published_catalog(client, "mixed", replacement, {"pageId": "p_new", "path": "new", "title": "새 소식"})
    assert mixed["pages"][2]["reviewRequired"]
    assert save_search(client, "mixed", "new", listed=True).status_code == 200
    restored = published_catalog(client, "restored", first)
    assert_search_urls(restored, [""])
    assert restored["pages"][1]["title"] == "기존 설정"
    converted = published_catalog(client, "converted", dict(first, pageId="p_first", kind="article"))
    assert_search_urls(converted, [""])
    assert converted["pages"][1]["reviewRequired"]
    assert converted["pages"][1]["title"] == converted["pages"][1]["description"] == "소식"
    assert save_search(client, "converted", "events", listed=True).status_code == 200
    other = published_catalog(client, "other", replacement)
    assert_search_urls(other, ["", "events"])
    assert other["pages"][1]["title"] == "별개"
    assert_search_urls(published_catalog(client, "original", first), [""])


def test_page_kind_changes_review_only_the_related_owner_decisions(client):
    article = {"pageId": "p_a", "kind": "article", "path": "news", "title": "소식"}
    detail = article | {"kind": "detail", "path": "more", "entries": [
        {"id": "one", "name": "첫 항목"}, {"id": "two", "name": "다른 항목"},
    ]}
    unrelated = dict(article, pageId="p_other", path="other")
    published_catalog(client, "detail0", detail)
    assert save_search(client, "detail0", "more?item=one", listed=True, title="이전 항목").status_code == 200
    published_catalog(client, "article1", article)
    assert save_search(client, "article1", "news", title="부모 페이지").status_code == 200
    held = published_catalog(client, "detail1", detail, unrelated)
    assert_search_urls(held, ["", "other"])
    assert all(p["reviewRequired"] for p in held["pages"][1:3])
    assert held["pages"][1]["title"] == "이전 항목"
    assert held["pages"][2]["title"] == held["pages"][2]["description"] == "다른 항목"
    listed = save_search(client, "detail1", "more?item=one", listed=True).json()["search"]
    assert_search_urls(listed, ["", "more?item=one", "other"])
    assert listed["pages"][2]["reviewRequired"]
    restored = published_catalog(client, "back", article)
    assert_search_urls(restored, [""])
    assert restored["pages"][1]["title"] == "부모 페이지"
    assert save_search(client, "back", "news", listed=True, title="단일 페이지").status_code == 200
    published_catalog(client, "detail2", detail)
    item = save_search(client, "detail2", "more?item=two", title="두 번째 설정").json()["search"]
    assert_search_urls(item, ["", "more?item=one"])
    review = published_catalog(client, "article2", article)
    assert_search_urls(review, [""])
    assert review["pages"][1]["reviewRequired"] and review["pages"][1]["title"] == "단일 페이지"
    override = save_search(client, "article2", "news", listed=True).json()["search"]
    assert_search_urls(override, ["", "news"])
    assert_search_urls(published_catalog(client, "again", detail), ["", "more?item=one"])


@pytest.mark.parametrize("missing", [
    {"kind": "detail", "entries": []},
    {"kind": "detail", "entries": [{"id": "one", "hidden": True}]},
    {"kind": "article", "hidden": True},
    {"kind": "article", "noindex": True},
])
def test_unlisted_page_id_does_not_finish_the_legacy_review(client, missing):
    from packages.trial_connections import _legacy_key

    old = legacy_page("소개")
    about = dict(old, pageId="p_about")
    news = {"pageId": "p_news", "path": "news", "title": "소식"}
    published_catalog(client, "old", old)
    assert save_search(client, "old", "about").status_code == 200
    published_catalog(client, "missing", about | missing, news)
    saved = save_search(client, "missing", "news", listed=True).json()["search"]
    assert_search_urls(saved, ["", "news"])
    with db() as c:
        row = get(c, "founder-a", "trial-seo", _legacy_key(old))
        assert "reviewedForIds" not in row
    detail = dict(about, kind="detail", entries=[{"id": "one", "name": "첫 항목"}])
    now = published_catalog(client, "ready", detail, news)
    assert_search_urls(now, ["", "news"])
    assert now["pages"][1]["reviewRequired"]
    assert now["pages"][1]["description"] == "첫 항목"
    allowed = save_search(client, "ready", "about?item=one", listed=True).json()["search"]
    assert_search_urls(allowed, ["", "about?item=one", "news"])


def test_metadata_from_the_old_path_key_requires_matching_publication(client):
    page = {"path": "events", "title": "소식"}
    with db() as c:
        put(c, "founder-a", "trial-seo", "events", {
            "releaseId": "v1", "path": "events", "listed": False, "title": "구형 제목", "description": "설명"
        })
    before = published_catalog(client, "v1", page)
    assert before["pages"][1]["title"] == "구형 제목"
    unknown = published_catalog(client, "v2", page | {"title": "새 행사"})
    assert_search_urls(unknown, [""])
    assert unknown["pages"][1]["description"] == "새 행사"
    with db() as c:
        put(c, "founder-a", "release-history", "1", {"releaseId": "v1", "pages": [page]})
    restored = published_catalog(client, "v3", page)
    assert_search_urls(restored, [""])
    assert restored["pages"][1]["title"] == "구형 제목"


@pytest.mark.parametrize(
    "entries", [None, [], [{"id": "x&other=1"}], [{"id": "a", "hidden": True}]]
)
def test_detail_template_without_public_items_has_no_search_route(client, entries):
    detail = {"pageId": "P_more", "kind": "detail", "path": "more", "title": "상세"}
    if entries is not None:
        detail["entries"] = entries
    search = published_catalog(client, "r1", detail)
    assert [page["path"] for page in search["pages"]] == [""]
    assert_search_urls(search, [""])
    assert save_search(client, "r1", "more").status_code == 409
    assert save_search(client, "r1", "more?item=a").status_code == 409


def test_detail_metadata_is_per_item_and_follows_only_the_public_snapshot(client):
    first = {"id": "item_one", "name": "가방 & 지갑", "price": 1000}
    second = {"id": "I" + "b" * 63, "name": "운동화", "price": 2000}
    detail = {
        "pageId": "product",
        "kind": "detail",
        "path": "products",
        "title": "상세",
        "entries": [
            first,
            second,
            first,
            {"id": "hidden", "visible": False},
            {"id": "../invalid"},
        ],
    }
    with db() as c:
        put(c, "founder-a", "catalog-item", "draft", {"visible": True})
    search = published_catalog(client, "r1", detail)
    assert_search_urls(
        search, ["", "products?item=item_one", "products?item=" + second["id"]]
    )
    assert "가방 &amp; 지갑" in search["pages"][1]["head"]
    for path in (
        "products",
        "products?item=draft",
        "products?item=hidden",
        "products?item=item_one&other=x",
    ):
        assert save_search(client, "r1", path).status_code == 409
    saved = save_search(client, "r1", "products?item=item_one").json()["search"]
    assert_search_urls(saved, ["", "products?item=" + second["id"]])
    moved = detail | {"path": "p" * 63, "entries": [second, first]}
    updated = published_catalog(client, "r2", moved)
    longest = moved["path"] + "?item=" + second["id"]
    assert_search_urls(updated, ["", longest])
    assert updated["pages"][1]["title"] == "운동화"
    assert updated["pages"][2]["title"] == "저장한 제목"
    assert (
        save_search(client, "r2", longest, title="운동화", listed=True).status_code
        == 200
    )
    hidden = published_catalog(
        client, "r3", detail | {"entries": [second], "noindex": True}
    )
    assert_search_urls(hidden, [""])
    assert len(hidden["pages"]) == 2
    assert save_search(client, "r3", "products?item=item_one").status_code == 409


@pytest.mark.parametrize("gone", [{"visible": False}, None])
def test_item_hidden_or_removed_after_publishing_leaves_search(client, gone):
    detail = {
        "pageId": "product", "kind": "detail", "path": "products", "title": "상세",
        "entries": [{"id": "item_one", "name": "가방"}, {"id": "item_two", "name": "운동화"}],
    }
    published_catalog(client, "r1", detail)
    assert save_search(client, "r1", "products?item=item_one", listed=True).status_code == 200
    with db() as c:
        if gone:
            put(c, "founder-a", "catalog-item", "item_one", gone)
        else:
            c.execute("DELETE FROM records WHERE kind='catalog-item' AND id='item_one'")
    search = client.get(A, headers=AUTH).json()["search"]
    assert_search_urls(search, ["", "products?item=item_two"])
    assert "item_one" not in json.dumps(search)
    assert save_search(client, "r1", "products?item=item_one").status_code == 409
    with db() as c:
        put(c, "founder-a", "catalog-item", "item_one", {"visible": True})
    back = client.get(A, headers=AUTH).json()["search"]
    assert back["pages"][1]["title"] == "저장한 제목"


def test_search_routes_do_not_trust_invalid_ids_or_hidden_content():
    from packages.trial_connections import _routes

    item = {"path": "valid", "title": "공개", "kind": "article", "pageId": "p_ok"}
    routes = _routes(
        {"hidden": True},
        [
            None,
            item | {"path": ""},
            item | {"pageId": "home"},
            item | {"pageId": "else:owner"},
            item | {"path": "xn--test"},
            item | {"hidden": True},
            item | {"visible": False},
            item,
        ],
    )
    assert list(routes) == [("id:p_ok", "valid", "공개", None)]


def test_search_canonical_matches_the_installed_visitor_api(client):
    from runtime import app as runtime
    from runtime import published_page
    from test_page_links import catalog_row

    from packages import domains
    from packages.sitespec import A as sample

    page = {"path": "events", "title": "소식", "spec": sample["spec"]}
    catalog = [page]
    paths = ["", "events"]
    # Both the legacy runtime and #294 must resolve every proposed location.
    if "item" in signature(published_page).parameters:
        catalog.append(
            page
            | {
                "pageId": "product",
                "kind": "detail",
                "path": "details",
                "entries": [{"id": "session", "name": "오전", "price": 1000}],
            }
        )
        paths.append("details?item=session")
    with db() as c:
        domains.bind(c, "founder-a", ["search-sample"])
        put(
            c,
            "founder-a",
            "active",
            "current",
            {"releaseId": "r1", "spec": sample["spec"]},
        )
        put(c, "founder-a", "published-pages", "current", catalog)
        put(c, "founder-a", "catalog-item", "session", catalog_row("오전", 1000))
    search = client.get(A, headers=AUTH).json()["search"]
    assert_search_urls(search, paths)
    visitor = TestClient(runtime)
    for path in paths:
        result = visitor.get("/hosts/search-sample" + ("/" + path if path else ""))
        assert result.status_code == 200 and result.json()["releaseId"] == "r1"
    if len(paths) > 2:
        assert visitor.get("/hosts/search-sample/details").status_code == 404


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
