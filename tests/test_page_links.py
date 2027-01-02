"""#229. Old pages, stable destinations and whole-site release snapshots."""

import json
import subprocess
from copy import deepcopy

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime

from packages import catalog, domains, incidents, page_links
from packages.local import db, get, put
from packages.sitespec import PAGE, A
from workers.checks import main as worker

SITE = A["siteId"]
ROOT = f"/v1/sites/{SITE}/"
AUTH = {"Authorization": "Bearer dev-a"}
FORM = {
    "title": "문의", "purpose": "답변", "doneMessage": "접수", "submitLabel": "보내기",
    "fields": [{"id": "contact", "type": "email", "label": "이메일", "required": True}],
}


def catalog_row(name, price, visible=True):
    return dict(name=name, description="private", price=price, category=None, image=None, visible=visible, createdAt="")


@pytest.fixture
def clients(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.setenv("GRIGO_AI_MODE", "mock")
    monkeypatch.setenv("GRIGO_PAGE_LINKS", "1")
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    for name in ("GRIGO_PUBLISH_STACK", "GRIGO_PUBLISH_DIR", "GRIGO_AUTH_MODE", "GRIGO_FOUNDER_AUTH_MODE"):
        monkeypatch.delenv(name, raising=False)
    with db() as conn:
        put(conn, SITE, "forms", "open", True)
        put(conn, SITE, "catalog-item", "item_one", catalog_row("오전 프로그램", 24000))
    with TestClient(app, headers=AUTH) as owner, TestClient(runtime) as visitor:
        yield owner, visitor


def button(name, **target):
    return dict(id=name, label="열기", target=target)


def article(path="more", **changes):
    return {**dict(path=path, title="More", spec=deepcopy(A["spec"]), pageId="p_more", kind="article"), **changes}


def publish(owner, name, pages, links, version=0, home=None):
    spec = dict(home or A["spec"], form=FORM, links=links)
    if links is None:
        spec.pop("links")
    with db() as conn:
        prior = get(conn, SITE, "active", "current") or {}
        put(conn, SITE, "job", name, dict(jobId=name, revision=1, spec=spec, status="succeeded",
                                        baseRelease=prior.get("releaseId")))
        put(conn, SITE, "draft", "current", dict(spec=spec, jobId=name, version=1))
    return owner.post(
        ROOT + "releases", headers={"Idempotency-Key": name},
        json=dict(jobId=name, revision=1, spec=spec, pages=pages, pagesVersion=version),
    )


@pytest.mark.parametrize("feature", ["apply", "booking"])
def test_reopen_keeps_closed_feature_and_published_page(clients, feature):
    from packages import booking, customers, forms

    owner, visitor = clients
    module = booking if feature == "booking" else forms
    with db() as conn:
        if feature == "booking":
            customers.set_open(conn, SITE, True)
        module.set_open(conn, SITE, True)
    links = [button("ask", kind="feature", feature=feature)]
    assert publish(owner, "with-feature", [], links).status_code == 202
    before = visitor.get("/sites/" + SITE).json()
    assert owner.post(ROOT + "unpublish", headers={"Idempotency-Key": "hide"}).status_code == 200
    with db() as conn:
        module.set_open(conn, SITE, False)
    reopened = owner.post(ROOT + "reopen", headers={"Idempotency-Key": "back"})
    assert reopened.status_code == 200, reopened.text
    after = visitor.get("/sites/" + SITE).json()
    assert after["spec"]["links"] == links
    assert after["releaseId"] == before["releaseId"]
    with db() as conn:
        assert not module.accepting(conn, SITE)
    if feature == "apply":
        assert "formVersion" not in after


@pytest.mark.parametrize("removed", [False, True])
def test_reopen_works_after_a_linked_item_is_hidden_or_removed(clients, removed):
    owner, visitor = clients
    links = [button("details", kind="item", pageId="p_more", itemId="item_one")]
    assert publish(owner, "with-item", [article(kind="detail")], links).status_code == 202
    release = visitor.get("/sites/" + SITE).json()["releaseId"]
    assert owner.post(ROOT + "unpublish", headers={"Idempotency-Key": "hide"}).status_code == 200
    with db() as conn:
        if removed:
            catalog.remove(conn, SITE, "item_one")
        else:
            put(conn, SITE, "catalog-item", "item_one", catalog_row("오전 프로그램", 24000, visible=False))
    reopened = owner.post(ROOT + "reopen", headers={"Idempotency-Key": "back"})
    assert reopened.status_code == 200, reopened.text
    after = visitor.get("/sites/" + SITE).json()
    assert after["releaseId"] == release and "items" not in after


def test_reader_rollout_does_not_enable_writes(clients, monkeypatch):
    owner, visitor = clients
    assert owner.get(ROOT + "pages").json()["linksEnabled"] is True
    assert publish(owner, "published", [article()], []).status_code == 202
    monkeypatch.delenv("GRIGO_PAGE_LINKS")
    previous = owner.get(ROOT + "pages").json()
    assert "linksEnabled" not in previous
    assert previous["pages"][0]["pageId"] == "p_more"
    assert visitor.get("/sites/" + SITE).json()["pages"][0]["pageId"] == "p_more"
    rejected = owner.post(ROOT + "pages", json=dict(version=previous["version"], pages=[article("elsewhere")]))
    assert rejected.status_code == 409 and rejected.json()["detail"] == "PAGE_LINKS_NOT_ENABLED"
    cleared = owner.post(ROOT + "pages", json=dict(version=previous["version"], pages=[]))
    assert cleared.status_code == 409 and cleared.json()["detail"] == "PAGE_LINKS_NOT_ENABLED"
    blocked = publish(owner, "new-write", [article("new")], [], previous["version"])
    assert blocked.status_code == 409 and blocked.json()["detail"] == "PAGE_LINKS_NOT_ENABLED"
    assert owner.get(ROOT + "pages").json() == previous
    assert len(owner.get(ROOT + "releases").json()) == 1


@pytest.mark.parametrize("enabled", [True, False])
def test_identity_survives_address_and_order_changes_and_restore_preserves_answers(clients, monkeypatch, enabled):
    owner, visitor = clients
    links = [button("read", kind="page", pageId="p_more"), button("apply", kind="feature", feature="apply")]
    pages = [article(), article("news", title="News", pageId="p_news")]
    assert publish(owner, "first", pages, links).status_code == 202
    live = visitor.get("/sites/" + SITE).json()
    assert live["spec"]["links"] == links
    assert live["pages"][0]["pageId"] == "p_more"
    assert visitor.post(
        f"/sites/{SITE}/submissions", headers={"Idempotency-Key": "answer-one"},
        json=dict(formVersion=live["formVersion"], answers={"contact": "nobody@example.test"}, consent=True),
    ).status_code == 201
    pending = owner.get(ROOT + "pages").json()
    assert pending["changed"] is False
    pages = [pages[1], article("new-path")]
    assert publish(owner, "second", pages, links, pending["version"]).status_code == 202
    after = visitor.get("/sites/" + SITE).json()
    assert {p["pageId"]: p["path"] for p in after["pages"]}["p_more"] == "new-path"
    assert after["spec"]["links"] == links
    history = owner.get(ROOT + "releases").json()
    assert len(history) == 2
    if not enabled:
        monkeypatch.delenv("GRIGO_PAGE_LINKS")
        with db() as conn:
            put(conn, SITE, "forms", "open", False)
        denied = owner.post(
            ROOT + "releases", headers={"Idempotency-Key": "restore"},
            json=dict(expectedGeneration=2, targetGeneration=1, targetHash=history[1]["specHash"]),
        )
        assert denied.status_code == 422 and denied.json()["detail"] == "FEATURE_UNAVAILABLE"
        assert visitor.get("/sites/" + SITE).json()["pages"] == after["pages"]
        with db() as conn:
            put(conn, SITE, "forms", "open", True)
    result = owner.post(
        ROOT + "releases", headers={"Idempotency-Key": "restore"},
        json=dict(expectedGeneration=2, targetGeneration=1, targetHash=history[1]["specHash"]),
    )
    assert result.status_code == 202, result.text
    restored = visitor.get("/sites/" + SITE).json()
    assert restored["pages"] == live["pages"] and restored["spec"] == live["spec"]
    assert restored["releaseId"] != live["releaseId"]
    assert "nobody@example.test" in owner.get(ROOT + "submissions").text


@pytest.mark.parametrize(("target", "detail"), [
    (dict(kind="section", sectionId="absent"), "SECTION_NOT_FOUND"),
    (dict(kind="page", pageId="absent"), "PAGE_NOT_FOUND"),
    (dict(kind="item", pageId="p_more", itemId="item_one"), "DETAIL_NOT_FOUND"),
    (dict(kind="feature", feature="booking"), "FEATURE_UNAVAILABLE"),
])
def test_broken_targets_do_not_change_a_release(clients, target, detail):
    owner, visitor = clients
    assert publish(owner, "first", [article()], []).status_code == 202
    before = visitor.get("/sites/" + SITE).json()
    version = owner.get(ROOT + "pages").json()["version"]
    invalid = publish(owner, "invalid", [article()], [button("link", **target)], version)
    assert invalid.status_code == 422 and invalid.json()["detail"] == detail
    assert visitor.get("/sites/" + SITE).json() == before
    assert len(owner.get(ROOT + "releases").json()) == 1


def test_legacy_pages_remain_editable_without_page_links(clients, monkeypatch):
    owner, visitor = clients
    monkeypatch.delenv("GRIGO_PAGE_LINKS")
    for version, path in enumerate(("more", "renamed")):
        legacy = {"path": path, "title": "More", "spec": A["spec"]}
        saved = owner.post(ROOT + "pages", json=dict(pages=[legacy], version=version))
        assert saved.status_code == 200 and saved.json()["pages"] == [legacy]
    result = publish(owner, "legacy", [legacy], None, version=2)
    assert result.status_code == 202, result.text
    assert "pages" not in visitor.get("/sites/" + SITE).json()
    with db() as conn:
        assert domains.published_pages(conn, SITE) == [legacy]


def test_xn_prefix_is_a_legacy_page_path_but_never_a_host(clients):
    owner, visitor = clients
    path = "xn--news"
    legacy = {"path": path, "title": "News", "spec": A["spec"]}
    assert publish(owner, "legacy", [legacy], None).status_code == 202
    with db() as conn:
        assert domains.unavailable(conn, SITE, path) == "invalid"
        domains.bind(conn, SITE, ["demo-one"])
    assert visitor.get("/hosts/demo-one/" + path).status_code == 200
    version = owner.get(ROOT + "pages").json()["version"]
    for bad in ("api", "sections", path + "/extra", path + "-"):
        invalid = owner.post(ROOT + "pages", json=dict(pages=[article(bad)], version=version))
        assert invalid.status_code == 422
    links = [button("read", kind="page", pageId="p_more")]
    assert publish(owner, "upgrade", [article(path)], links, version).status_code == 202
    live = visitor.get("/sites/" + SITE).json()
    assert live["spec"]["links"] == links
    assert live["pages"][0]["path"] == path
    assert visitor.get("/hosts/demo-one/" + path).status_code == 200


def test_legacy_upgrade_duplicate_id_and_disabled_forms(clients):
    owner, visitor = clients
    url = ROOT + "pages"
    legacy = {"path": "more", "title": "More", "spec": A["spec"]}
    saved = owner.post(url, json=dict(pages=[legacy], version=0))
    assert saved.status_code == 200 and saved.json()["pages"] == [legacy]
    assert owner.post(url, json=dict(pages=[article()], version=1)).status_code == 200
    for bad in ([article(pageId="home")], [article(), article("second")], [article(pageId="replacement")],
                [article(pageId="http://example.test")], [article(kind=None)]):
        assert owner.post(url, json=dict(pages=bad, version=2)).status_code == 422
    with db() as conn:
        put(conn, SITE, "forms", "open", False)
    invalid = publish(owner, "closed", [article()], [button("form", kind="feature", feature="apply")], 2)
    assert invalid.status_code == 422 and invalid.json()["detail"] == "FEATURE_UNAVAILABLE"
    assert visitor.get("/sites/" + SITE).status_code == 404


def assert_history_preview(owner, expected):
    history = owner.get(ROOT + "releases").json()
    url = ROOT + "releases/1/preview"
    assert owner.get(url, params={"targetHash": "0" * 64}).status_code == 409
    response = owner.get(url, params={"targetHash": history[-1]["specHash"]})
    assert response.status_code == 200, response.text
    assert response.json()["pages"] == expected
    assert owner.get(ROOT + "releases").json() == history


def test_item_lookup_is_site_owned_and_release_bound(clients, monkeypatch):
    owner, visitor = clients
    pages = [article(kind="detail")]
    links = [button("details", kind="item", pageId="p_more", itemId="item_one")]
    with db() as conn:
        with pytest.raises(HTTPException, match="ITEM_NOT_FOUND"):
            page_links.prepare(conn, "another", dict(A["spec"], links=links), pages)
        with monkeypatch.context() as static:
            static.setenv("GRIGO_PUBLISH_STACK", "test")
            with pytest.raises(HTTPException, match="ITEM_CATALOG_UNAVAILABLE"):
                page_links.prepare(conn, SITE, dict(A["spec"], links=links), pages)
    assert publish(owner, "open", pages, links).status_code == 202
    with db() as conn:
        home, detail = incidents.views(conn, SITE)
        assert detail["url"] == home["url"] + "&page=more&item=item_one"
        domains.bind(conn, SITE, ["demo-one"])
    live = visitor.get("/sites/" + SITE).json()
    expected = dict(id="item_one", name="오전 프로그램", price=24000)
    assert live["items"] == [expected] and "entries" not in live["pages"][0]
    assert_history_preview(owner, live["pages"])
    response = visitor.get("/hosts/demo-one/more?item=item_one")
    assert response.status_code == 200 and response.json()["item"] == expected
    for suffix in ("/more", "/more?item=missing", "?item=item_one"):
        assert visitor.get("/hosts/demo-one" + suffix).status_code == 404
    with db() as conn:
        put(conn, SITE, "catalog-item", "item_one", catalog_row("오전 프로그램", 30000))
    assert visitor.get("/hosts/demo-one/more?item=item_one").json()["item"]["price"] == 30000
    # Hiding it takes effect without publishing again.
    with db() as conn:
        put(conn, SITE, "catalog-item", "item_one", catalog_row("오전 프로그램", 30000, visible=False))
        assert len(incidents.views(conn, SITE)) == 1
    assert "items" not in visitor.get("/sites/" + SITE).json()
    assert visitor.get("/hosts/demo-one/more?item=item_one").status_code == 404
    version = owner.get(ROOT + "pages").json()["version"]
    assert publish(owner, "closed", pages, links, version).json()["detail"] == "ITEM_NOT_FOUND"


def test_regenerated_footer_avoids_child_ids_and_preserves_each_button(clients):
    owner, visitor = clients

    def generated(count):
        kinds = ["SiteHeader", *(["Cards"] * (count - 2)), "SiteFooter"]
        return dict(
            schemaVersion=2, pageType="landing", theme="clean-blue", siteName="Studio",
            blocks=[dict(id=f"el_{i:03}", type=kind, variant="basic", props={"title": f"{count}-{i}"})
                    for i, kind in enumerate(kinds, 1)],
        )

    home = generated(7)
    links = [button("body", kind="section", sectionId="el_005"),
             button("bottom", kind="section", sectionId="el_007")]
    extra = article(spec=dict(home, links=links))
    assert publish(owner, "initial", [extra], [], home=home).status_code == 202
    shorter = generated(5)
    current = owner.get(ROOT + "pages").json()
    result = publish(owner, "shorter", current["pages"], [], current["version"], shorter)
    assert result.status_code == 202, result.text
    visible = visitor.get("/sites/" + SITE).json()["pages"][0]["spec"]
    assert visible["blocks"][4] == home["blocks"][4]
    assert visible["blocks"][-1] == dict(shorter["blocks"][-1], id="shared_1")
    assert [link["target"]["sectionId"] for link in visible["links"]] == ["el_005", "shared_1"]
    assert owner.get(ROOT + "pages").json()["pages"][0]["spec"] == visible
    assert shorter["blocks"][-1]["id"] == "el_005"

    # Removing the collision later frees the original footer ID. The next
    # edit must still be validated against the server's trusted original.
    current = owner.get(ROOT + "pages").json()
    spec = current["pages"][0]["spec"]
    spec["blocks"].pop(4)
    spec["links"].pop(0)
    result = publish(owner, "removed", current["pages"], [], current["version"], shorter)
    assert result.status_code == 202, result.text
    current = owner.get(ROOT + "pages").json()
    spec = current["pages"][0]["spec"]
    assert spec["blocks"][-1]["id"] == spec["links"][0]["target"]["sectionId"] == "el_005"
    spec["blocks"][1]["props"]["title"] = "Next"
    result = owner.post(ROOT + "pages", json={"pages": current["pages"], "version": current["version"]})
    assert result.status_code == 200, result.text


def test_shared_frame_skips_already_used_aliases():
    home = {"blocks": [
        {"type": "SiteHeader", "id": "a"}, {"type": "SiteHeader", "id": "shared_2"},
        {"type": "SiteFooter", "id": "c"},
    ]}
    body = [{"id": "a"}, {"id": "c"}, {"id": "shared_1"}]
    assert [b["id"] for b in page_links.shared_frame(home, body)] == ["shared_3", "shared_2", "shared_4"]


def test_home_leaving_photo_set_preserves_the_published_child_answer(clients):
    owner, visitor = clients
    home = dict(
        schemaVersion=2, pageType="landing", theme="clean-blue", siteName="Studio", set="photo",
        blocks=[
            dict(id="top", type="SiteHeader", variant="basic", props={"title": "Logo"}),
            dict(id="copy", type="Faq", variant="basic", props={"items": [{"question": "When?", "answer": "Now"}]}),
            dict(id="end", type="SiteFooter", variant="basic", props={"title": "Help"}),
        ],
    )
    initial = publish(owner, "photo", [article(spec=deepcopy(home))], [], home=home)
    assert initial.status_code == 202, initial.text
    current = owner.get(ROOT + "pages").json()
    current["pages"][0]["spec"]["blocks"][1]["props"]["items"][0]["answer"] = "Tomorrow"
    edited = owner.post(ROOT + "pages", json={"pages": current["pages"], "version": current["version"]})
    assert edited.status_code == 200, edited.text
    plain = deepcopy(home)
    plain.pop("set")
    current = owner.get(ROOT + "pages").json()
    moved = publish(owner, "plain", current["pages"], [], current["version"], plain)
    assert moved.status_code == 202, moved.text
    current = owner.get(ROOT + "pages").json()
    child = current["pages"][0]["spec"]
    assert "set" not in child
    assert child["blocks"][1]["props"]["items"][0]["answer"] == "Tomorrow"
    assert visitor.get("/sites/" + SITE).json()["pages"][0]["spec"] == child
    again = owner.post(ROOT + "pages", json={"pages": current["pages"], "version": current["version"]})
    assert again.status_code == 200, again.text
    result = publish(owner, "again", current["pages"], [], again.json()["version"], plain)
    assert result.status_code == 202, result.text
    current = owner.get(ROOT + "pages").json()
    current["pages"][0]["spec"]["blocks"][1]["props"]["items"][0]["answer"] = "A new, unchecked edit"
    refused = owner.post(ROOT + "pages", json={"pages": current["pages"], "version": current["version"]})
    assert refused.status_code == 422 and refused.json()["detail"] == "unexpected section edit"


def test_scene_stores_frame_once_and_checks_inherited_section_ids(clients):
    def section(key, name):
        return dict(id=key, type=name, variant="basic", props={"title": key})

    home = dict(
        schemaVersion=2, pageType="landing", theme="clean-blue", siteName="Studio", brandColor="#123456",
        blocks=[section("top", "SiteHeader"), section("middle", "Cards"), section("end", "SiteFooter")],
    )
    extra = deepcopy(home)
    extra["blocks"][1]["props"]["title"] = "Another"
    extra["links"] = [button("go", kind="section", sectionId="middle")]
    owner, visitor = clients
    result = publish(owner, "framed", [article(spec=extra)], [], home=home)
    assert result.status_code == 202, result.text
    with db() as conn:
        stored = domains.published_pages(conn, SITE)[0]
        assert stored["inheritsHome"] is True
        assert "brandColor" not in stored["spec"]
        assert [b["id"] for b in stored["spec"]["blocks"]] == ["middle"]
    assert visitor.get("/sites/" + SITE).json()["pages"][0]["spec"] == extra
    assert owner.get(ROOT + "pages").json()["changed"] is False
    assert PAGE.validate_python(extra).model_dump(exclude_none=True) == extra
    assert_history_preview(owner, [article(spec=extra)])

    # Rebuilding the home changes both the shared settings and the header ID.
    changed = deepcopy(home)
    changed.update(theme="warm-paper", brandColor="#774466")
    changed["blocks"][0]["id"] = "newheader"
    current = owner.get(ROOT + "pages").json()
    accepted = publish(owner, "redesigned", current["pages"], [], current["version"], changed)
    assert accepted.status_code == 202, accepted.text
    current = owner.get(ROOT + "pages").json()
    spec = current["pages"][0]["spec"]
    assert spec["theme"] == "warm-paper" and spec["blocks"][0]["id"] == "newheader"
    assert_history_preview(owner, [article(spec=extra)])
    spec["blocks"][1]["props"]["title"] = "A third title"
    updated = owner.post(ROOT + "pages", json={"pages": current["pages"], "version": current["version"]})
    assert updated.status_code == 200, updated.text
    saved = updated.json()
    assert publish(owner, "again", saved["pages"], [], saved["version"], changed).status_code == 202
    with db() as conn:
        entry = get(conn, SITE, "release-history", "2")
        put(conn, SITE, incidents.CHECK, "2", {"status": "passed", "specHash": entry["specHash"]})
        assert incidents.good_version(conn, SITE, 3)["generation"] == 2
        assert incidents.views(conn, SITE)[1]["spec"]["blocks"][0]["id"] == "newheader"


def test_hidden_parts_of_extra_pages_stay_private(clients):
    """추가 페이지와 이어받은 메뉴에서 뺀 글도 방문자 응답에 남지 않는다. 창업자는 그대로 본다."""
    owner, visitor = clients

    def section(key, name, **more):
        return dict(id=key, type=name, variant="basic", props={"title": key, "description": f"비공개 {key} 설명"}, **more)

    home = dict(
        schemaVersion=2, pageType="landing", theme="clean-blue", siteName="Studio",
        blocks=[section("top", "SiteHeader", hidden=["description"]), section("middle", "Cards"), section("end", "SiteFooter")],
    )
    extra = deepcopy(home)
    extra["blocks"][1]["props"]["description"] = "비공개 inner 설명"
    extra["blocks"][1]["hidden"] = ["description"]
    result = publish(owner, "hidden", [article(spec=extra)], [], home=home)
    assert result.status_code == 202, result.text
    with db() as conn:
        domains.bind(conn, SITE, ["hiddenparts"])
    page = visitor.get("/sites/" + SITE).json()["pages"][0]["spec"]
    for seen in (page, visitor.get("/hosts/hiddenparts/more").json()["spec"]):
        text = json.dumps(seen, ensure_ascii=False)
        assert [b["id"] for b in seen["blocks"]] == ["top", "middle", "end"]
        assert "비공개 inner" not in text and "비공개 top" not in text
        assert "비공개 end" in text
    assert "비공개 inner" in json.dumps(owner.get(ROOT + "pages").json(), ensure_ascii=False)


@pytest.mark.parametrize("static", [False, True])
@pytest.mark.parametrize("managed", [False, True])
def test_check_visits_only_reachable_pages_and_opens_form_only_at_home(clients, monkeypatch, static, managed):
    owner, visitor = clients
    home = deepcopy(A["spec"])
    home["blocks"][1]["targetId"] = "open-apply"
    copy = article(spec=dict(home, form=FORM))
    if not managed:
        copy.pop("pageId")
        copy.pop("kind")
    assert publish(owner, "copied-form", [copy], [], home=home).status_code == 202
    monkeypatch.delenv("GRIGO_PAGE_LINKS")
    public = visitor.get("/sites/" + SITE).json()
    assert public["formVersion"] and bool(public.get("pages")) == managed
    with db() as conn:
        if static:
            domains.bind(conn, SITE, ["test-shop"])
            monkeypatch.setenv("GRIGO_PUBLISH_STACK", "test")
        views = incidents.views(conn, SITE)
    assert len(views) == (2 if static or managed else 1)
    if len(views) == 2:
        assert views[1]["url"].endswith("/more" if static else "&page=more")
        assert views[1]["spec"]["form"] == FORM

    jobs = []

    def run(command, **kwargs):
        jobs.append(json.loads(kwargs["input"]))
        return subprocess.CompletedProcess(command, 0, stdout='{"ok":true,"reasons":[]}')

    monkeypatch.setattr(worker.subprocess, "run", run)
    for view in views:
        assert worker.browse(SITE, view) == []
    assert jobs[0]["cta"] == [{"id": "details", "form": True}]
    if len(views) == 2:
        assert jobs[1]["cta"] == [{"id": "details", "form": False}]


def test_check_visits_both_detail_entries_and_skips_empty_template(clients, monkeypatch):
    owner, _ = clients
    pages = [article(kind="detail")]
    assert publish(owner, "template", pages, []).status_code == 202
    with db() as conn:
        assert len(incidents.views(conn, SITE)) == 1
        put(conn, SITE, "catalog-item", "item_two", catalog_row("오후 프로그램", 30000))
    links = [button(key, kind="item", pageId="p_more", itemId=key) for key in ("item_one", "item_two")]
    version = owner.get(ROOT + "pages").json()["version"]
    assert publish(owner, "listed", pages, links, version).status_code == 202
    with db() as conn:
        dynamic = incidents.views(conn, SITE)
        assert dynamic[1]["url"].endswith("?site=founder-a&page=more&item=item_one")
        domains.bind(conn, SITE, ["test-shop"])
        monkeypatch.setenv("GRIGO_PUBLISH_STACK", "test")
        urls = [view["url"] for view in incidents.views(conn, SITE)]
        assert urls == [urls[0], urls[0] + "more?item=item_one", urls[0] + "more?item=item_two"]


def test_check_samples_detail_boundaries_without_skipping_other_pages(clients, monkeypatch):
    owner, visitor = clients
    # Home and twelve pages can each point to twelve different items.
    keys = [f"item_{i}" for i in range(13 * 12)]
    with db() as conn:
        for key in keys:
            put(conn, SITE, "catalog-item", key, catalog_row("안내", 12000))
    links = [button(key, kind="item", pageId="p_more", itemId=key) for key in keys]
    pages = [article(kind="detail")] + [article(f"info-{i}", pageId=f"p_info_{i}") for i in range(11)]
    for i, page in enumerate(pages, 1):
        page["spec"]["links"] = links[i * 12:(i + 1) * 12]
    assert publish(owner, "many-items", pages, links[:12]).status_code == 202
    published = visitor.get("/sites/" + SITE).json()
    assert [item["id"] for item in published["items"]] == keys
    with db() as conn:
        dynamic = incidents.views(conn, SITE)
        # A hidden item in between changes nothing the worker samples.
        put(conn, SITE, "catalog-item", keys[1], catalog_row("안내", 12000, visible=False))
    probes = []

    def browse(site, view):
        probes.append((site, view))
        return []

    monkeypatch.setattr(worker, "browse", browse)
    worker.run_once()
    assert probes == [(SITE, view) for view in dynamic]
    assert {view["releaseId"] for view in dynamic} == {published["releaseId"]}
    base = dynamic[0]["url"]
    assert [view["url"] for view in dynamic] == [
        base, base + "&page=more&item=item_0", base + "&page=more&item=item_155",
        *(base + f"&page=info-{i}" for i in range(11)),
    ]
    with db() as conn:
        domains.bind(conn, SITE, ["test-shop"])
        monkeypatch.setenv("GRIGO_PUBLISH_STACK", "test")
        urls = [view["url"] for view in incidents.views(conn, SITE)]
        assert urls == [
            urls[0], urls[0] + "more?item=item_0", urls[0] + "more?item=item_155",
            *(urls[0] + f"info-{i}" for i in range(11)),
        ]
        assert [item["id"] for item in page_links.visible_items(domains.published_pages(conn, SITE))] == keys
