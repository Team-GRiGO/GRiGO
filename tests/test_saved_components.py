import json
import sqlite3
import subprocess
import sys
from contextlib import closing, contextmanager, nullcontext
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace

import pytest
import releases
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient
from main import app

from packages import stock_photos
from packages.local import db, get, put
from packages.sitespec import A
from scripts import check_saved_components as saved

PHOTO = "stock_class__01.webp"


@pytest.fixture
def release(tmp_path, monkeypatch):
    monkeypatch.setattr(saved, "ROOT", tmp_path)
    monkeypatch.setattr(saved, "RDS_REQUIRED", tmp_path / "90-rds-required.conf")
    monkeypatch.setattr(stock_photos, "ROOT", tmp_path)
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    for name in ("GRIGO_PUBLISH_DIR", "GRIGO_PUBLISH_STACK", "GRIGO_SPLIT_DB_TEST", "GRIGO_PREFLIGHT_STORAGE"):
        monkeypatch.delenv(name, raising=False)
    lock = {"photos": {"count": 1}}
    (tmp_path / "components.lock.json").write_text(json.dumps(lock))
    (tmp_path / ".local-data").mkdir()
    receipt = {"lock": lock, "web": {"studio": {"photos/" + PHOTO: sha256(b"approved").hexdigest()}}}
    (tmp_path / ".local-data/component-release.json").write_text(json.dumps(receipt))
    folder = tmp_path / "apps/studio/out/sections/photos"
    folder.mkdir(parents=True)
    (folder / PHOTO).write_bytes(b"approved")
    database = tmp_path / "mock.sqlite"
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("CREATE TABLE records(site TEXT,kind TEXT,id TEXT,data TEXT)")
        conn.execute("CREATE TABLE logins(secret TEXT)")
        conn.execute("INSERT INTO logins VALUES ('private')")
    return database


def insert(database, kind, value):
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("INSERT INTO records VALUES ('private-site',?,'key',?)", (kind, json.dumps(value)))


def test_ec2_module_command_uses_release_packages(release, tmp_path):
    for name in ("scripts/check_saved_components.py", "packages/__init__.py", "packages/stock_photos.py",
                 "workers/ai/sections/legacy.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        copyfile(Path(__file__).resolve().parents[1] / name, tmp_path / name)
    insert(release, "job", {"spec": {"image": "assets/stock_held.svg"}})
    result = subprocess.run(
        [sys.executable, "-E", "-s", "-m", "scripts.check_saved_components"],
        cwd=tmp_path, capture_output=True, text=True, check=True, timeout=10,
    )
    assert "job=1" in result.stdout and "stock_held" not in result.stdout


@pytest.mark.parametrize("kind", saved.PAGE_KINDS + saved.HISTORICAL)
@pytest.mark.parametrize("ref", [
    {"type": "ToolCards"}, {"type": "ServiceTiles"},
    {"props": {"links": [{"target": "OverviewBand"}]}},
])
def test_retired_sections_block_even_restore_inputs_before_switch(release, kind, ref):
    insert(release, kind, {"pages": [{"spec": {"schemaVersion": 2, "blocks": [ref]}}]})
    original = release.read_bytes()
    with pytest.raises(SystemExit, match="Migrate retired sections") as exc:
        saved.main()
    assert f"{kind}=1" in str(exc.value) and "private" not in str(exc.value)
    assert release.read_bytes() == original


def test_retired_names_in_text_and_other_tables_do_not_block(release):
    insert(release, "draft", {"blocks": [{"type": "Text", "text": "ToolCards"}]})
    insert(release, "visit", {"blocks": [{"type": "ServiceTiles"}]})
    saved.main()


@pytest.mark.parametrize("kind", saved.PAGE_KINDS)
def test_published_pages_stop_deployment(release, kind):
    insert(release, "active", {"spec": {"image": "assets/stock_class__01.svg"}})
    insert(release, kind, {"pages": [{"spec": {"props": {"src": "assets/stock_held.svg"}}}]})
    original = release.read_bytes()
    with pytest.raises(SystemExit) as exc:
        saved.main()
    assert f"{kind}=1" in str(exc.value)
    assert "private" not in str(exc.value) and "stock_held" not in str(exc.value)
    assert release.read_bytes() == original


@pytest.mark.parametrize("kind", saved.HISTORICAL)
def test_historical_photo_only_warns_without_revealing_data(release, kind, capsys):
    insert(release, "active", {"spec": {"image": "assets/stock_class__01.svg"}})
    insert(release, kind, {"spec": {"image": "assets/stock_held.svg"}})
    original = release.read_bytes()
    saved.main()
    output = capsys.readouterr().out
    assert f"{kind}=1" in output and "Warning" in output
    assert "private" not in output and "stock_held" not in output
    assert release.read_bytes() == original


def section(photo):
    return {
        "schemaVersion": 2, "pageType": "landing", "theme": "clean-blue", "siteName": "Example",
        "blocks": [{"id": "cards", "type": "ClassCards", "variant": "basic",
                    "props": {"image": f"assets/{photo}.svg"}}],
    }


@pytest.mark.parametrize("action", ["reopen", "restore"])
def test_shared_header_counts_toward_photo_warning(release, tmp_path, monkeypatch, action):
    from packages import page_links

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "app"))
    site = "founder-a"
    home = section("stock_class__01")
    header = dict(id="top", type="SiteHeader", variant="basic", props={"title": "Header"})
    footer = dict(id="end", type="SiteFooter", variant="basic", props={"title": "Footer"})
    first = dict(id="intro", type="Cards", variant="basic", props={"title": "Intro"})
    home["blocks"] = [header, first, footer]
    child = section("stock_held")
    child["blocks"] = [header, first, *child["blocks"], footer]
    page = page_links.compact(home, {
        "pageId": "p_about", "kind": "page", "path": "about", "title": "About", "spec": child,
    })
    assert page["inheritsHome"] and len(page["spec"]["blocks"]) == 2
    with db() as conn:
        releases.archive(conn, site, 1, "old", home, pages=[page])
        old = get(conn, site, "release-history", "1")
        current = {"spec": home, "releaseId": "old"}
        if action == "reopen":
            put(conn, site, "publication", "reopenUntil", 4102444800)
            put(conn, site, "published-pages", "current", [page])
        else:
            releases.archive(conn, site, 2, "current", home)
            current["releaseId"] = "current"
        put(conn, site, "active", "current", current)
    with TestClient(app) as client:
        root = f"/v1/sites/{site}/"
        headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": action}
        if action == "reopen":
            response = client.post(root + "reopen", headers=headers)
        else:
            response = client.post(root + "releases", headers=headers, json={
                "expectedGeneration": 2, "targetGeneration": 1, "targetHash": old["specHash"],
            })
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == "STOCK_PHOTO_UNAVAILABLE:about:3"
    with db() as conn:
        assert get(conn, site, "release-history", "1") == old
        assert get(conn, site, "active", "current") == current


def test_only_real_text_pages_skip_checks(release):
    insert(release, "draft", {"schemaVersion": 1, "pageType": "landing", "blocks": [{"text": "stock_held"}]})
    saved.main()
    page = section("stock_held")
    page["blocks"][0]["props"].update({"schemaVersion": 1, "pageType": "landing", "blocks": []})
    insert(release, "active", page)
    with pytest.raises(SystemExit, match="active=1"):
        saved.main()


@pytest.mark.parametrize("extra", [False, True])
def test_restore_checks_old_versions_without_rewriting_history(release, tmp_path, monkeypatch, extra):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "app"))
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    site = "founder-a"
    path = "/v1/sites/founder-a/releases"
    headers = {"Authorization": "Bearer dev-a"}
    approved = section("stock_class__01")
    withheld = section("stock_held")
    with db() as conn:
        pages = [{"title": "Other", "path": "other", "spec": withheld}] if extra else []
        releases.archive(conn, site, 1, "old", approved if extra else withheld, pages=pages)
        releases.archive(conn, site, 2, "safe", approved)
        releases.archive(conn, site, 3, "current", A["spec"])
        current = {"spec": A["spec"], "releaseId": "current"}
        put(conn, site, "active", "current", current)
        old = get(conn, site, "release-history", "1")
        safe = get(conn, site, "release-history", "2")
    saved.main()
    with TestClient(app) as client:
        def restore(entry):
            return client.post(path, headers={**headers, "Idempotency-Key": entry["releaseId"]}, json={
                "expectedGeneration": 3, "targetGeneration": entry["generation"], "targetHash": entry["specHash"],
            })

        denied = restore(old)
        expected = "STOCK_PHOTO_UNAVAILABLE:other:1" if extra else "STOCK_PHOTO_UNAVAILABLE"
        assert denied.status_code == 409 and denied.json()["detail"] == expected
        with db() as conn:
            assert get(conn, site, "active", "current") == current
            assert get(conn, site, "release-pending", "current") is None
            assert get(conn, site, "release-generation", "current") == 3
        assert restore(safe).status_code == 202
    with db() as conn:
        assert get(conn, site, "release-generation", "current") == 4
        assert get(conn, site, "active", "current")["spec"] == approved
        assert get(conn, site, "release-history", "1") == old
        assert get(conn, site, "release-history", "2") == safe


@pytest.mark.parametrize("missing,code", [(False, 409), (True, 503)])
def test_delivered_receipt_survives_photo_approval_change(release, tmp_path, monkeypatch, missing, code):
    """Simulate only the outbox receipt, without a real worker or a second database."""
    site, request = "founder-a", "req-1"
    page = section("stock_class__01")
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "1")
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE TABLE records(site TEXT,kind TEXT,id TEXT,data TEXT,PRIMARY KEY(site,kind,id))")
        conn.execute("ATTACH DATABASE ':memory:' AS grigo_delivery")
        conn.execute("CREATE TABLE grigo_delivery.outbox(request_id TEXT PRIMARY KEY, delivered INTEGER)")
        accepted = releases.accept(
            conn, site, request, BackgroundTasks(), spec=page, pages=[], source={},
            releaseId="v1", baseRelease=None, baseGeneration=0,
        )
        assert accepted["status"] == "pending"
        conn.execute("INSERT INTO grigo_delivery.outbox VALUES (?,0)", (request,))
        assert releases.pending_request(conn, site) == request
        assert get(conn, site, "active", "current") is None
        conn.execute("UPDATE grigo_delivery.outbox SET delivered=1 WHERE request_id=?", (request,))
        if missing:
            (tmp_path / ".local-data/component-release.json").write_text("{}")
        else:
            (tmp_path / "apps/studio/out/sections/photos" / PHOTO).write_bytes(b"changed")

        # A receipt acknowledges an already visible release exactly once,
        # even if a link target has also closed after the switch.
        def closed(*args, **kwargs):
            raise releases.page_links.LinkUnavailable("FEATURE_UNAVAILABLE")

        with monkeypatch.context() as changed:
            changed.setattr(releases.page_links, "prepare", closed)
            assert releases.pending_request(conn, site) is None
            assert releases.pending_request(conn, site) is None
        assert get(conn, site, "release", request)["status"] == "live"
        assert get(conn, site, "release-generation", "current") == 1
        assert get(conn, site, "release-history", "1")["spec"] == page
        assert get(conn, site, "active", "current")["spec"] == page
        # A new request and a not-yet-sent snapshot must still pass the photo check.
        with pytest.raises(HTTPException) as denied:
            releases.accept(conn, site, "req-2", BackgroundTasks(), spec=page, pages=[], source={})
        assert denied.value.status_code == code
        next_snapshot = dict(get(conn, site, "release-input", request), releaseId="v2",
                             baseRelease="v1", baseGeneration=1)
        with pytest.raises(HTTPException) as denied:
            releases.activate(conn, site, "req-2", next_snapshot)
        assert denied.value.status_code == code


@pytest.mark.parametrize("deadline", [1, 4102444800])
@pytest.mark.parametrize("kind", saved.PAGE_KINDS)
def test_offline_pages_warn_but_live_sites_still_block(release, kind, deadline, capsys):
    insert(release, kind, section("stock_held"))
    with closing(sqlite3.connect(release)) as conn, conn:
        conn.execute("INSERT INTO records VALUES ('private-site','publication','reopenUntil',?)", (json.dumps(deadline),))
    original = release.read_bytes()
    saved.main()
    output = capsys.readouterr().out
    assert f"{kind}=1" in output and "Warning" in output
    assert "private" not in output and "stock_held" not in output
    assert release.read_bytes() == original
    with closing(sqlite3.connect(release)) as conn, conn:
        conn.execute("INSERT INTO records VALUES ('other',?,'key',?)", (kind, json.dumps(section("stock_held"))))
    with pytest.raises(SystemExit, match=f"{kind}=1"):
        saved.main()
    with closing(sqlite3.connect(release)) as conn, conn:
        conn.execute("UPDATE records SET data='null' WHERE kind='publication'")
    with pytest.raises(SystemExit, match=f"{kind}=2"):
        saved.main()


def test_two_withheld_pages_can_be_renamed_then_removed_separately(release, tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "offline-pages"))
    monkeypatch.setenv("GRIGO_ROLE", "all")
    pages = [dict(path=path, title=path, spec=section("stock_held")) for path in ("one", "two")]
    with db() as conn:
        put(conn, "founder-a", "page-drafts", "current", pages)
        put(conn, "founder-a", "draft", "current", {"spec": section("stock_held")})
    auth = {"Authorization": "Bearer dev-a"}
    url = "/v1/sites/founder-a/pages"
    with TestClient(app) as client:
        pages[1]["title"] = "Updated"
        pages[1]["spec"]["siteName"] = "Updated"
        renamed = client.post(url, json=dict(pages=pages, version=0), headers=auth)
        assert renamed.status_code == 200, renamed.text
        deleted = client.post(url, json=dict(pages=pages[1:], version=1), headers=auth)
        assert deleted.status_code == 200 and deleted.json()["pages"] == pages[1:]
        with pytest.raises(HTTPException) as error:
            stock_photos.require_available(deleted.json()["pages"])
        assert error.value.detail == "STOCK_PHOTO_UNAVAILABLE"
        denied = client.post(url, json=dict(pages=pages, version=2), headers=auth)
        assert denied.status_code == 409 and denied.json()["detail"] == "STOCK_PHOTO_UNAVAILABLE:one:1"
        assert client.post(url, json=dict(pages=[], version=2), headers=auth).status_code == 200


def test_manual_additional_photo_survives_only_in_its_saved_slot(release, tmp_path, monkeypatch):
    from packages import section_images

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "manual-extra"))
    choices = {"asset_stock_class__01": ("Class", False)}
    monkeypatch.setattr(section_images, "_stock", lambda: choices)
    held = "asset_stock_class__01"

    def page(path, first="asset_first", second="asset_second", title="Before"):
        spec = section("unused")
        spec["blocks"][0]["props"] = {"title": title, "cards": [{"image": first}, {"image": second}]}
        return dict(path=path, title=path, spec=spec)

    site, url = "founder-a", "/v1/sites/founder-a/"
    original = page("home")["spec"]
    job = dict(jobId="prior", revision=1, spec=original)
    with db() as conn:
        put(conn, site, "job", "prior", {**job, "status": "succeeded"})
        put(conn, site, "draft", "current", {**job, "version": 1})

    with TestClient(app, headers={"Authorization": "Bearer dev-a"}) as client:
        def save(version, *pages):
            return client.post(url + "pages", json=dict(pages=pages, version=version))

        def denied(reply, path):
            assert reply.status_code == 409 and reply.json()["detail"] == f"STOCK_PHOTO_UNAVAILABLE:{path}:1"

        # The AI original has no stock image. The owner selects an approved
        # photo on /about before the next release withdraws it.
        other = page("news")
        assert save(0, page("about"), other).status_code == 200
        chosen = page("about", held)
        assert save(1, chosen, other).status_code == 200
        choices.clear()
        receipt = tmp_path / ".local-data/component-release.json"
        receipt.write_text(receipt.read_text().replace(PHOTO, "stock_other.webp"))
        revised = page("about", held, title="After")
        assert save(2, revised, other).json()["version"] == 3
        # The other page can still be edited and removed independently.
        assert save(3, revised, page("news", title="News")).json()["version"] == 4
        assert save(4, revised).json()["version"] == 5
        assert save(4, revised).json()["version"] == 5
        assert save(3, revised).json()["detail"] == "PAGES_CHANGED"
        proof = receipt.read_bytes()
        receipt.write_text("{}")
        assert save(4, chosen).json()["detail"] == "PAGES_CHANGED"
        for attempt in (save(4, revised), save(5, chosen)):
            assert attempt.status_code == 503 and attempt.json()["detail"] == "STOCK_PHOTO_CHECK_FAILED"
        receipt.write_bytes(proof)
        denied(save(5, revised, page("copy", held)), "copy")
        denied(save(5, page("moved", held)), "moved")
        denied(save(5, page("about", held, held)), "about")
        denied(save(5, page("about", second=held)), "about")
        # Neither an implicit nor an explicit batch can publish the exception.
        for key, body in (("saved", job), ("sent", {**job, "pages": [revised], "pagesVersion": 5})):
            denied(client.post(url + "releases", json=body, headers={"Idempotency-Key": key}), "about")
        assert save(5, page("about")).json()["version"] == 6
        stale = save(5, revised)
        assert stale.status_code == 409 and stale.json()["detail"] == "PAGES_CHANGED"
        denied(save(6, revised), "about")
        assert save(6).json()["version"] == 7
        denied(save(7, revised), "about")
        assert client.get(url + "pages").json()["pages"] == []
    with db() as conn:
        assert get(conn, site, "active", "current") is None
        assert get(conn, site, "page-version", "current") == 7


def test_main_page_request_can_replace_all_held_photos(release):
    stock_photos.check_photo_edit(section("stock_held"), "메인 페이지 사진을 모두 바꿔줘", None)


@pytest.mark.parametrize("kind", ["ToolCards", "ServiceTiles", "OverviewBand"])
def test_unavailable_section_stops_before_model_and_charge(release, tmp_path, monkeypatch, kind):
    import jobs

    from workers.ai.sections import legacy

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "retired-edit"))
    monkeypatch.setenv("GRIGO_ROLE", "all")
    for name in ("claim", "consume_generation", "finish"):
        monkeypatch.setattr(jobs, name, lambda *a, **kw: pytest.fail("started an impossible edit"))
    page = section("stock_held")
    page["blocks"][0]["type"] = kind
    assert not legacy.needs_migration(page["blocks"], {kind: {}})
    monkeypatch.setitem(sys.modules, "workers.ai.sections.parts", SimpleNamespace(catalog=lambda: {"$defs": {}}))
    with db() as conn:
        put(conn, "founder-a", "job", "prior", dict(jobId="prior", revision=1, status="succeeded", spec=page))
    with TestClient(app) as client:
        result = client.post(
            "/v1/sites/founder-a/generations/prior/edits",
            headers={"Authorization": "Bearer dev-a", "Idempotency-Key": "retired"},
            json=dict(spec=page, revision=1, request="공용 사진을 모두 바꿔줘"),
        )
        assert result.status_code == 409 and result.json() == {"detail": "RETIRED_SECTION_MIGRATION_REQUIRED"}


def test_main_draft_can_keep_but_not_restore_or_publish_a_held_photo(release, tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "held-main"))
    monkeypatch.setenv("GRIGO_ROLE", "all")
    page = section("stock_held")
    page["blocks"][0]["props"]["title"] = "Before"
    page["blocks"].append(dict(id="info", type="FactCards", variant="basic", props={"title": "Info"}))
    job = dict(jobId="prior", revision=1, spec=page)
    with db() as conn:
        for key in ("prior", "other"):
            put(conn, "founder-a", "job", key, {**job, "jobId": key, "status": "succeeded"})
        put(conn, "founder-a", "draft", "current", dict(jobId="prior", spec=page, version=1, savedAt="2027-01-01T00:00:00Z"))
    auth = {"Authorization": "Bearer dev-a", "Idempotency-Key": "publish-held"}
    url = "/v1/sites/founder-a/"
    page["blocks"][0]["props"]["title"] = "After"
    with TestClient(app) as client:
        def save(version, **changes):
            return client.post(url + "draft", headers=auth, json={**job, "version": version, **changes})

        assert save(1, jobId="other").status_code == 409
        saved = save(1)
        assert saved.status_code == 200 and saved.json()["version"] == 2
        assert client.get(url + "draft", headers=auth).json()["spec"] == page
        assert save(1).json()["version"] == 2  # Same payload retry.
        response = client.post(url + "releases", headers=auth, json=job)
        assert response.status_code == 409 and response.json()["detail"] == "STOCK_PHOTO_UNAVAILABLE"
        removed = save(2, spec={**page, "blocks": page["blocks"][1:]})
        assert removed.status_code == 200 and removed.json()["version"] == 3
        # Tab A still has the old photo. Tab B removed it, so the appropriate
        # recovery is the draft conflict prompt, not another photo selection.
        stale = save(2)
        assert stale.status_code == 409 and stale.json()["detail"] == "draft changed elsewhere"
        assert save(2, spec=removed.json()["spec"]).json()["version"] == 3
        denied = save(3)
        assert denied.status_code == 409 and denied.json()["detail"] == "STOCK_PHOTO_UNAVAILABLE"
    with db() as conn:
        assert get(conn, "founder-a", "job", "prior")["spec"]["blocks"][0]["props"]["title"] == "Before"
        assert get(conn, "founder-a", "draft", "current")["version"] == 3
        assert get(conn, "founder-a", "active", "current") is None


def test_private_photos_must_stay_in_same_slot_with_valid_receipt(release, tmp_path):
    page = section("stock_held")
    block = page["blocks"][0]
    held = block["props"]["image"]
    for props in ({"photo": held}, {"image": held, "extra": held}, {"image": "asset_stock_held"},
                  {"image": "assets/stock_other.svg"}):
        with pytest.raises(HTTPException, match="STOCK_PHOTO_UNAVAILABLE"):
            stock_photos.check_page_changes(page, {**page, "blocks": [{**block, "props": props}]})
    with pytest.raises(HTTPException, match="STOCK_PHOTO_UNAVAILABLE"):
        stock_photos.check_page_changes(page, {**page, "blocks": [{**block, "id": "other"}]})
    stock_photos.check_page_changes(page, section("stock_class__01"))
    valid = section("stock_class__01")
    (tmp_path / "apps/studio/out/sections/photos" / PHOTO).write_bytes(b"changed")
    with pytest.raises(HTTPException, match="STOCK_PHOTO_UNAVAILABLE"):
        stock_photos.check_page_changes(valid, valid)
    (tmp_path / ".local-data/component-release.json").unlink()
    with pytest.raises(HTTPException, match="STOCK_PHOTO_CHECK_FAILED"):
        stock_photos.check_page_changes(page, page)


def test_hidden_held_photo_can_be_replaced_and_published(release, tmp_path, monkeypatch):
    """빼 둔 사진도 쓸 수 없게 되면 공개를 막고, 뺀 채로 바꾸면 공개된다."""
    from packages import section_images

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "hidden-held"))
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.setattr(section_images, "_stock", lambda: {"asset_stock_class__01": ("Class", False)})

    def cards(photo):
        page = section("unused")
        page["blocks"][0] |= {"props": {"title": "Class", "cards": [{"image": photo}, {"title": "Two"}]}, "hidden": ["cards.0"]}
        return page

    old, new = cards("asset_stock_withdrawn__01"), cards("asset_stock_class__01")
    with db() as conn:
        put(conn, "founder-a", "job", "prior", dict(jobId="prior", revision=1, status="succeeded", spec=old))
        put(conn, "founder-a", "draft", "current", dict(jobId="prior", spec=old, version=1, savedAt="2027-01-01T00:00:00Z"))
    url = "/v1/sites/founder-a/"
    with TestClient(app) as client:
        def send(path, key, **body):
            headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": key}
            return client.post(url + path, headers=headers, json=dict(jobId="prior", revision=1, **body))

        denied = send("releases", "old", spec=old)
        assert denied.status_code == 409 and denied.json()["detail"] == "STOCK_PHOTO_UNAVAILABLE"
        saved = send("draft", "save", spec=new, version=1)
        assert saved.status_code == 200 and saved.json()["spec"]["blocks"][0]["hidden"] == ["cards.0"]
        assert send("releases", "new", spec=new).status_code in (200, 201, 202)


def test_manually_chosen_photo_later_held_is_retained_only_in_its_current_home_slot(release, tmp_path, monkeypatch):
    import jobs

    from packages import section_images

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "manual-before-hold"))
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.setattr(jobs, "claim", lambda *a, **kw: pytest.fail("started a new AI job"))
    choices = {"asset_stock_class__01": ("Class", False)}
    monkeypatch.setattr(section_images, "_stock", lambda: choices)

    def cards(first, second="asset_second", title="Before"):
        page = section("unused")
        page["blocks"][0]["props"] = {"title": title, "cards": [{"image": first}, {"image": second}]}
        return page

    original = cards("asset_first")
    held = "asset_stock_class__01"
    with db() as conn:
        for key in ("prior", "other"):
            put(conn, "founder-a", "job", key, dict(jobId=key, revision=1, status="succeeded", spec=original))
    headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": "no-reuse"}
    url = "/v1/sites/founder-a/"
    with TestClient(app) as client:
        def save(spec, version, job="prior"):
            body = dict(jobId=job, revision=1, version=version, spec=spec)
            return client.post(url + "draft", headers=headers, json=body)

        # The owner chose a valid stock image after generation. The next
        # approved release withdraws it while the draft is still private.
        assert save(cards(held), 0).status_code == 200
        choices.clear()
        receipt = tmp_path / ".local-data/component-release.json"
        receipt.write_text(receipt.read_text().replace(PHOTO, "stock_other.webp"))
        revised = cards(held, title="After")
        assert save(revised, 1).status_code == 200
        assert client.get(url + "draft", headers=headers).json()["spec"] == revised
        proof = receipt.read_bytes()
        receipt.unlink()
        denied = save(revised, 2)
        assert denied.status_code == 503 and denied.json()["detail"] == "STOCK_PHOTO_CHECK_FAILED"
        receipt.write_bytes(proof)
        for attempted in (cards(held, held), cards("asset_first", held)):
            denied = save(attempted, 2)
            assert denied.status_code == 409 and denied.json()["detail"] == "STOCK_PHOTO_UNAVAILABLE"
        other = save(revised, 2, "other")
        assert other.status_code == 409 and other.json()["detail"] == "STOCK_PHOTO_UNAVAILABLE"
        # The draft exception is not authority for a new AI input or release.
        for request in ("제목을 고쳐줘", "공용 사진을 모두 바꿔줘"):
            edit = client.post(url + "generations/prior/edits", headers=headers,
                               json=dict(revision=1, spec=revised, request=request))
            assert edit.status_code == 409 and edit.json()["detail"] == "STOCK_PHOTO_UNAVAILABLE"
        public = client.post(url + "releases", headers=headers, json=dict(jobId="prior", revision=1, spec=revised))
        assert public.status_code == 409 and public.json()["detail"] == "STOCK_PHOTO_UNAVAILABLE"
        assert save(original, 2).status_code == 200
        stale = save(revised, 2)
        assert stale.status_code == 409 and stale.json()["detail"] == "draft changed elsewhere"
        undone = save(revised, 3)
        assert undone.status_code == 409 and undone.json()["detail"] == "STOCK_PHOTO_UNAVAILABLE"
    with db() as conn:
        assert get(conn, "founder-a", "job", "prior")["spec"] == original
        assert get(conn, "founder-a", "draft", "current")["spec"] == original
        assert get(conn, "founder-a", "active", "current") is None


@pytest.mark.parametrize(("request_text", "selected"), [
    ("제목만 바꿔줘", None), ("대표 색상을 바꿔줘", None), ("첫 화면 사진을 바꿔줘", None),
    ("메인 사진을 바꿔줘", None), ("메인 페이지의 첫 화면 사진을 바꿔줘", None),
    ("맨 위 사진을 바꿔줘", None), ("첫 섹션 이미지를 바꿔줘", None),
    ("사진을 바꿔줘", "cards"), ("사진을 바꿔줘", ["hero/title"]),
])
def test_narrow_edits_stop_before_charge(release, tmp_path, monkeypatch, request_text, selected):
    import jobs

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "blocked-edit"))
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.setattr(jobs, "claim", lambda *args, **kwargs: pytest.fail("claimed a slot"))
    monkeypatch.setattr(jobs, "consume_generation", lambda *args, **kwargs: pytest.fail("charged"))
    page = section("stock_held")
    page["blocks"][:0] = [
        dict(id="top", type="SiteHeader", variant="basic", props={}),
        dict(id="hero", type="HeroStats", variant="basic", props={"title": "Welcome"}),
    ]
    with db() as conn:
        put(conn, "founder-a", "job", "prior", dict(jobId="prior", revision=1, status="succeeded", spec=page))
    with TestClient(app) as client:
        response = client.post(
            "/v1/sites/founder-a/generations/prior/edits",
            headers={"Authorization": "Bearer dev-a", "Idempotency-Key": "narrow"},
            json={**dict(spec=page, revision=1, request=request_text),
                  ("parts" if isinstance(selected, list) else "selected"): selected},
        )
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == "STOCK_PHOTO_REPLACE_FIRST:3"


@pytest.mark.parametrize("missing", [False, True])
def test_generation_requires_current_approval_before_charge(release, tmp_path, monkeypatch, missing):
    import jobs

    monkeypatch.setenv("GRIGO_SECTIONS", "1")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "no-charge"))
    monkeypatch.setattr(jobs, "claim", lambda *args, **kw: pytest.fail("claimed a slot"))
    monkeypatch.setattr(jobs, "consume_generation", lambda *args, **kw: pytest.fail("charged"))
    if missing:
        (tmp_path / ".local-data/component-release.json").unlink()
    else:
        (tmp_path / "components.lock.json").write_text("{}")
    with TestClient(app) as client:
        result = client.post(
            "/v1/sites/founder-a/generations", json={"prompt": "새 페이지"},
            headers={"Authorization": "Bearer dev-a", "Idempotency-Key": "no-charge"},
        )
    assert result.status_code == 503 and result.json()["detail"] == "STOCK_PHOTO_CHECK_FAILED"


def test_page_positions_do_not_leak_photo_names(release):
    spec = section("stock_held")
    spec["blocks"].extend([section("stock_class__01")["blocks"][0], section("stock_held")["blocks"][0]])
    with pytest.raises(HTTPException) as problem:
        stock_photos.require_publishable(A["spec"], [{"path": "about", "spec": spec}])
    assert problem.value.detail == "STOCK_PHOTO_UNAVAILABLE:about:1,3"


def test_withheld_photos_are_not_edit_candidates(release):
    allowed = {"asset_stock_class__01": "current", "asset_local": "owner"}
    candidates = {**allowed, "asset_stock_held": "old draft", "stock_held": "old catalog"}
    assert stock_photos.edit_choices(candidates) == allowed


@pytest.mark.parametrize("replacement,expected", [("stock_class__01", "succeeded"), ("stock_held", "failed")])
def test_edit_can_replace_withheld_photo_but_cannot_resave_it(release, tmp_path, monkeypatch, replacement, expected):
    from types import SimpleNamespace

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "owner-edit"))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    job = {"jobId": "prior", "status": "succeeded", "revision": 1, "spec": section("stock_held")}
    with db() as conn:
        put(conn, "founder-a", "job", "prior", job)

    def edit(**kwargs):
        assert kwargs["spec"] == job["spec"]
        return {"spec": section(replacement), "reason": None}

    monkeypatch.setitem(sys.modules, "workers.ai.sections.edit", SimpleNamespace(edit=edit))
    headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": "edit-old"}
    with TestClient(app) as client:
        response = client.post(
            "/v1/sites/founder-a/generations/prior/edits",
            json={"spec": job["spec"], "revision": 1, "request": "Replace this photo"}, headers=headers,
        )
        assert response.status_code == 202
    with db() as conn:
        result = get(conn, "founder-a", "job", response.json()["jobId"])
        assert result["status"] == expected
        assert get(conn, "founder-a", "job", "prior") == job
        if expected == "succeeded":
            assert result["spec"] == section(replacement)
        else:
            assert result["errorCode"] == "STOCK_PHOTO_UNAVAILABLE"
            assert get(conn, "founder-a", "draft", "current") is None


@pytest.mark.parametrize("before", [True, False])
def test_approval_check_outage_is_actionable_and_blocks_early(release, tmp_path, monkeypatch, before):
    from types import SimpleNamespace

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "owner-outage"))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    job = {"jobId": "prior", "status": "succeeded", "revision": 1, "spec": section("stock_class__01")}
    with db() as conn:
        put(conn, "founder-a", "job", "prior", job)

    proof = tmp_path / ".local-data/component-release.json"
    calls = []

    def edit(**kwargs):
        calls.append(True)
        proof.write_text("{}")
        return {"spec": job["spec"], "reason": None}

    if before:
        proof.write_text("{}")
    monkeypatch.setitem(sys.modules, "workers.ai.sections.edit", SimpleNamespace(edit=edit))
    headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": "edit-outage"}
    with TestClient(app) as client:
        url = "/v1/sites/founder-a/generations/"
        response = client.post(
            url + "prior/edits", json={"spec": job["spec"], "revision": 1, "request": "Change title"}, headers=headers,
        )
        if before:
            assert not calls and response.status_code == 503
            assert response.json()["detail"] == "STOCK_PHOTO_CHECK_FAILED"
        else:
            assert response.status_code == 202
            result = client.get(url + response.json()["jobId"], headers=headers)
            assert result.status_code == 200
            assert result.json()["errorCode"] == "STOCK_PHOTO_CHECK_FAILED"
    with db() as conn:
        assert get(conn, "founder-a", "draft", "current") is None


def test_completed_job_cannot_reintroduce_withheld_image(release, tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "app"))
    job = {"jobId": "prior", "revision": 1, "spec": section("stock_held")}
    with db() as conn:
        put(conn, "founder-a", "job", "prior", {**job, "status": "succeeded"})
    saved.main()
    headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": "reuse"}
    with TestClient(app) as client:
        for route, body in (
            ("draft", {**job, "version": 0}), ("releases", job),
        ):
            result = client.post("/v1/sites/founder-a/" + route, json=body, headers=headers)
            assert result.status_code == 409 and result.json()["detail"] == "STOCK_PHOTO_UNAVAILABLE"
    with db() as conn:
        assert get(conn, "founder-a", "job", "prior") == {**job, "status": "succeeded"}
        assert get(conn, "founder-a", "draft", "current") is None
        assert get(conn, "founder-a", "active", "current") is None


@pytest.mark.parametrize("changed,code", [
    ("apps/studio/out/sections/photos/" + PHOTO, 409),
    (".local-data/component-release.json", 503),
    ("components.lock.json", 503),
])
def test_prior_approval_cannot_mask_lost_proof_or_changed_file(release, tmp_path, changed, code):
    from fastapi import HTTPException

    approved = section("stock_class__01")
    stock_photos.require_available(approved)
    (tmp_path / changed).write_bytes(b"changed")
    with pytest.raises(HTTPException) as exc:
        stock_photos.require_available(approved)
    assert exc.value.status_code == code


def test_approved_history_remains_available_and_no_database_is_created(release, tmp_path, monkeypatch):
    insert(release, "release-history", {"sections": [{"image": "assets/stock_class__01.svg"}]})
    insert(release, "draft", {"id": "asset_stock_class__01"})
    insert(release, "page-drafts", {"photo": "/sections/photos/stock_class__01.webp"})
    insert(release, "job-prompt", "asset_stock_ignored")
    insert(release, "draft", None)
    original = release.read_bytes()
    saved.main()
    assert release.read_bytes() == original
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "missing"))
    with pytest.raises(FileNotFoundError):
        saved.main()
    assert not (tmp_path / "missing").exists()


def test_dev_reads_current_public_but_release_verifies_compiled_export(release, tmp_path, monkeypatch):
    public = tmp_path / "apps/studio/public/sections/photos"
    public.mkdir(parents=True)
    (public / PHOTO).write_bytes(b"approved")
    (tmp_path / "apps/studio/out/sections/photos" / PHOTO).write_bytes(b"old")
    monkeypatch.setenv("GRIGO_DEV_STUDIO_PUBLIC", "1")
    monkeypatch.setenv("GRIGO_CONTROL_ORIGIN", "http://127.0.0.1:8000")
    stock_photos.require_available(section("stock_class__01"))
    monkeypatch.setenv("GRIGO_CONTROL_ORIGIN", "https://studio.example.test")
    with pytest.raises(HTTPException, match="STOCK_PHOTO_UNAVAILABLE"):
        stock_photos.require_available(section("stock_class__01"))


def test_static_and_live_exports_must_both_match(release, tmp_path, monkeypatch):
    insert(release, "published-pages", {"logo": "asset_stock_class__01"})
    monkeypatch.setenv("GRIGO_PUBLISH_DIR", str(tmp_path / "static"))
    folder = tmp_path / "static/sections/photos"
    folder.mkdir(parents=True)
    with pytest.raises(SystemExit, match="absent from the static"):
        saved.main()
    (folder / PHOTO).write_bytes(b"approved")
    saved.main()
    extra = folder / "stock_held.webp"
    extra.write_bytes(b"private")
    with pytest.raises(SystemExit, match="Unapproved"):
        saved.main()
    extra.unlink()
    (tmp_path / "apps/studio/out/sections/photos" / PHOTO).write_bytes(b"changed")
    with pytest.raises(SystemExit, match="absent or changed"):
        saved.main()


@pytest.mark.parametrize("key,value", [
    ("GRIGO_STORAGE", "postgres-test"), ("GRIGO_DATA", "relative"), ("GRIGO_SPLIT_DB_TEST", "1"),
    ("GRIGO_PUBLISH_STACK", "missing-directory"),
])
def test_unverified_configuration_blocks_switch(release, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit):
        saved.main()


def test_direct_checker_never_uses_an_old_sqlite_after_cutover(release, monkeypatch):
    saved.RDS_REQUIRED.write_text("[Service]\nEnvironmentFile=/etc/grigo/rds.env\n")
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: pytest.fail("opened stale SQLite"))
    with pytest.raises(SystemExit, match="cutover marker"):
        saved.main()
    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.setattr(saved, "maintenance_lock", None)
    with pytest.raises(SystemExit, match="cannot verify RDS"):
        saved.main()
    saved.RDS_REQUIRED.unlink()
    with pytest.raises(SystemExit, match="cutover marker"):
        saved.main()


@pytest.fixture
def rds_release(release, tmp_path, monkeypatch):
    saved.RDS_REQUIRED.write_text("[Service]\nEnvironmentFile=/etc/grigo/rds.env\n")
    monkeypatch.setattr(saved, "maintenance_lock", nullcontext)
    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.setenv("GRIGO_RDS_HOST", "local.invalid")
    monkeypatch.setenv("GRIGO_RDS_CONTROL_PASSWORD", release.name)
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: pytest.fail("opened stale SQLite"))
    ca = tmp_path / "ca.pem"
    ca.write_text("test")
    rows = []

    def execute(query, kinds):
        assert kinds == saved.PAGE_KINDS + saved.HISTORICAL
        assert query.count("%s") == len(kinds) and "?" not in query
        assert "s.site=p.site" in query and "s.id='reopenUntil'" in query
        return rows

    @contextmanager
    def transaction(role, *, read_only):
        assert role == "control" and read_only is True
        yield SimpleNamespace(execute=execute)

    module = SimpleNamespace(SEOUL_CA=ca, transaction=transaction)
    monkeypatch.setitem(sys.modules, "packages.rds", module)
    return rows, module


def test_rds_uses_same_active_offline_history_and_retirement_checks(rds_release, capsys):
    rows, _ = rds_release
    held = json.dumps({"image": "asset_stock_held"})
    rows.extend([("draft", held, None), ("published-pages", held, "1234"),
                 ("active", json.dumps({"image": "asset_stock_class__01"}), None)])
    saved.main()
    out = capsys.readouterr().out
    assert "draft=1, published-pages=1" in out and "1 distinct files" in out
    assert "stock_held" not in out
    rows.append(("published-pages", held, None))
    with pytest.raises(SystemExit, match="unapproved photos.*published-pages=1"):
        saved.main()
    rows.append(("release-input", json.dumps({"blocks": [{"type": "ToolCards"}]}), None))
    with pytest.raises(SystemExit, match="Migrate retired sections.*release-input=1"):
        saved.main()


@pytest.mark.parametrize("error", ["module", "host", "password", "ca", "connect", "query", "mode", "rollback"])
def test_rds_check_fails_closed_without_disclosing_errors(rds_release, monkeypatch, capsys, error):
    _, module = rds_release

    def fail(*args, **kwargs):
        raise RuntimeError("private connection details")

    if error == "module":
        monkeypatch.setitem(sys.modules, "packages.rds", None)
    elif error in ("host", "password"):
        monkeypatch.delenv("GRIGO_RDS_HOST" if error == "host" else "GRIGO_RDS_CONTROL_PASSWORD")
    elif error == "ca":
        module.SEOUL_CA.unlink()
    elif error == "connect":
        module.transaction = fail
    elif error == "mode":
        monkeypatch.setenv("GRIGO_PREFLIGHT_STORAGE", "sqlite")
    else:
        @contextmanager
        def transaction(*args, **kwargs):
            yield SimpleNamespace(execute=fail if error == "query" else lambda *a: [])
            saved.RDS_REQUIRED.unlink()

        module.transaction = transaction
    with pytest.raises(SystemExit, match="cutover marker|Cannot verify saved pages") as exc:
        saved.main()
    out = capsys.readouterr()
    assert "private" not in str(exc.value) + out.out + out.err
