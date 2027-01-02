"""#228 synthetic backup rehearsal. No production mapping or external clients."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
import releases
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime

from infra.smoke.retired_sections import RETIRED, inventory, readonly, trial_copy
from packages import domains, page_links
from packages.incidents import good_version
from packages.local import db, get, put
from packages.sitespec import B, Sections, release_hash, spec_hash

SITE = "founder-a"
API = "/v1/sites/founder-a/"
AUTH = {"Authorization": "Bearer dev-a"}
REPORT = "infra/smoke/retired_sections.py"


def example(kind):
    # The same word in literal text must survive. Only structural links change.
    blocks = [
        {"id": "top", "type": "SiteHeader", "variant": "menu",
         "props": {"menu": [{"target": kind, "label": kind}]}},
        {"id": "item", "type": kind, "variant": "basic", "props": {"title": "fixture-only"}},
    ]
    page = {"schemaVersion": 2, "pageType": "landing", "theme": "clean-blue", "siteName": "Demo", "blocks": blocks}
    if "set" in Sections.model_fields:  # Also exercise the #227 reader once available.
        page["set"] = "photo"
        blocks.extend({"id": f"x{i}", "type": "ClassCards", "variant": "basic", "props": {}} for i in range(10))
    return page


def substitute(block):
    # A deliberately tiny stand-in for the designer's missing prop conversion.
    # It recognizes only these synthetic fixtures and is never imported by the app.
    assert block["props"] == {"title": "fixture-only"} and block["type"] in RETIRED
    return {**block, "type": "CategoryCards", "variant": "grid"}


@pytest.fixture
def backup(monkeypatch, tmp_path):
    for name in ("GRIGO_PUBLISH_STACK", "GRIGO_PUBLISH_DIR", "GRIGO_SPLIT_DB_TEST", "GRIGO_CONTROL_ORIGIN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "original"))
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    old, main, extra = (example(name) for name in RETIRED)
    pages = [{"title": "More", "path": "other", "spec": extra}]
    with db() as conn:
        releases.archive(conn, SITE, 1, "old", old, pages=pages)
        releases.archive(conn, SITE, 2, "new", main, pages=pages)
        put(conn, SITE, "release-check", "1", {"status": "passed", "specHash": release_hash(old, pages)})
        put(conn, SITE, "active", "current", {"siteId": SITE, "releaseId": "new", "spec": main})
        put(conn, SITE, "release-input", "request", {
            "spec": main, "pages": pages, "specHash": release_hash(main, pages), "source": {"jobId": "demo"},
        })
        put(conn, SITE, "release-pending", "current", "request")
        put(conn, SITE, "release", "request", {"requestId": "request", "status": "live", "releaseId": "new"})
        put(conn, SITE, "published-pages", "current", pages)
        put(conn, SITE, "page-originals", "current", {"other": extra})
        put(conn, SITE, "page-drafts", "current", pages)
        put(conn, SITE, "page-version", "current", 3)
        put(conn, SITE, "job", "demo", {
            "jobId": "demo", "revision": 1, "spec": main, "published": main, "status": "succeeded",
        })
        put(conn, SITE, "draft", "current", {
            "jobId": "demo", "spec": main, "version": 1, "savedAt": "2027-01-01T00:00:00Z",
        })
        put(conn, SITE, "job-prompt", "demo", "PRIVATE_TEXT")
        put(conn, B["siteId"], "proposal", B["reportId"], {
            "current": B["current"], "candidate": extra, "candidateHash": spec_hash(extra),
            "proposalId": "ai-" + spec_hash(extra)[:12], "prepared": False, "baseRelease": B["baseRelease"],
        })
        domains.bind(conn, SITE, ["sample"])
    snapshot = tmp_path / "snapshot.sqlite"
    with readonly(tmp_path / "original/mock.sqlite") as original, closing(sqlite3.connect(snapshot)) as dest:
        original.backup(dest)
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "candidate"))
    return snapshot


def inspect(path):
    return subprocess.run(
        [sys.executable, "-I", str(Path(__file__).resolve().parents[1] / REPORT), str(path)],
        capture_output=True, text=True, timeout=10, check=False,
    )


def test_read_only_cli_reports_only_counts_and_never_creates_a_missing_db(backup, tmp_path):
    original = backup.read_bytes()
    result = inspect(backup)
    assert result.returncode == 0
    report = json.loads(result.stdout)
    assert report["affectedPages"] == 14 and report["pages"] == 15 and not report["inFlight"]
    assert report["byKind"] == {
        "draft": 1, "active": 1, "job": 2, "proposal": 1, "page-originals": 1,
        "page-drafts": 1, "published-pages": 1, "release-history": 4, "release-input": 2,
    }
    assert report["sections"] == report["links"] and set(report["sections"]) == set(RETIRED)
    assert all(value not in result.stdout for value in (SITE, "PRIVATE_TEXT", "fixture-only"))
    assert backup.read_bytes() == original
    path = tmp_path / "secret.sqlite"
    missing = inspect(path)
    assert missing.returncode != 0 and "secret" not in missing.stderr and not path.exists()


def test_copy_only_migration_preserves_the_backup_and_restores_both_pages(backup, tmp_path):
    source = tmp_path / "original/mock.sqlite"
    untouched = (source.read_bytes(), backup.read_bytes())
    with readonly(backup) as original, trial_copy(original, substitute) as candidate:
        before = inventory(original)
        after = inventory(candidate)
        assert before["pages"] == after["pages"] and after["affectedPages"] == 0
        assert not after["links"] and not after["sections"]
        assert get(candidate, SITE, "job-prompt", "demo") == "PRIVATE_TEXT"
        previous_hash = get(original, SITE, "release-history", "1")["specHash"]
        assert good_version(candidate, SITE, 2) is None  # Do not transfer a prior successful check.
        approved = get(candidate, SITE, "release-history", "1")
        assert approved["mainSpecHash"] == spec_hash(approved["spec"])
        assert approved["specHash"] == release_hash(approved["spec"], approved["pages"]) != previous_hash
        proposal = get(candidate, B["siteId"], "proposal", B["reportId"])
        assert proposal["candidateHash"] == spec_hash(proposal["candidate"])
        assert proposal["proposalId"] == "ai-" + proposal["candidateHash"][:12]
        assert proposal["candidateHash"] != spec_hash(example("OverviewBand"))
        assert get(candidate, SITE, "page-originals", "current")["other"] == approved["pages"][0]["spec"]
        # Only the synthetic pytest database receives the in-memory copy.
        (tmp_path / "candidate").mkdir()
        with closing(sqlite3.connect(tmp_path / "candidate/mock.sqlite")) as dest:
            candidate.backup(dest)

    with TestClient(app) as control, TestClient(runtime) as public:
        draft = control.get(API + "draft", headers=AUTH).json()
        assert draft["spec"] == public.get("/sites/founder-a").json()["spec"]
        assert draft["spec"]["blocks"][0]["props"]["menu"] == [{"target": "CategoryCards", "label": "ServiceTiles"}]
        extra = control.get(API + "pages", headers=AUTH).json()
        assert extra["version"] == 3 and not extra["changed"]
        assert extra["pages"][0]["spec"] == public.get("/hosts/sample/other").json()["spec"]
        if "set" in Sections.model_fields:
            assert draft["spec"]["set"] == "photo" and len(draft["spec"]["blocks"]) == 12
            response = control.get(f"/v1/sites/founder-b/reports/{B['reportId']}/proposal",
                                   headers={"Authorization": "Bearer dev-b"})
            assert response.json()["candidate"] == proposal["candidate"]
        path = API + "releases"
        target = {"expectedGeneration": 2, "targetGeneration": 1, "targetHash": previous_hash}
        headers = {**AUTH, "Idempotency-Key": "restore"}
        assert control.post(path, headers=headers, json=target).status_code == 409
        target["targetHash"] = approved["specHash"]
        accepted = control.post(path, headers=headers, json=target)
        assert accepted.status_code == 202
        assert control.post(path, headers=headers, json=target).json() == accepted.json()
        assert public.get("/hosts/sample").json()["spec"] == approved["spec"]
        assert public.get("/hosts/sample/other").json()["spec"] == approved["pages"][0]["spec"]
        history = control.get(path, headers=AUTH).json()
        assert [h["generation"] for h in history] == [3, 2, 1]
        assert history[0]["restoredFrom"] == 1 and history[0]["specHash"] == approved["specHash"]
    assert (source.read_bytes(), backup.read_bytes()) == untouched
    print("synthetic backup intact | affected pages 14 -> 0 | stale hash 409 | restore 202 | generations 3,2,1")


@pytest.fixture
def framed_backup(monkeypatch, tmp_path):
    """Two synthetic releases with distinct shared settings, plus a later draft."""
    for name in ("GRIGO_PUBLISH_STACK", "GRIGO_PUBLISH_DIR", "GRIGO_CONTROL_ORIGIN", "GRIGO_SPLIT_DB_TEST",
                 "GRIGO_PAGE_LINKS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "original"))
    with db() as conn:
        for generation, kind in enumerate(("ToolCards", "ServiceTiles"), 1):
            version = f"v{generation}"
            home = dict(example(kind), siteName=f"Name {generation}", brandColor=f"#{generation}23456")
            home["blocks"][0]["id"] = "header_" + version
            home["blocks"][-1] = {
                "id": "footer_" + version, "type": "SiteFooter", "variant": "basic",
                "props": {"note": version},
            }
            child = example("OverviewBand")
            child["blocks"][-1] = {**home["blocks"][-1], "id": "old_footer"}
            child["links"] = [{"id": "go", "label": "End", "target": {"kind": "section", "sectionId": "old_footer"}}]
            pages = [page_links.compact(home, {
                "pageId": "p_news", "path": "news", "title": "News", "kind": "article", "spec": child,
            })]
            releases.archive(conn, SITE, generation, version, home, pages=pages)
            put(conn, SITE, "release-input", version, {
                "spec": home, "pages": pages, "specHash": release_hash(home, pages), "source": {"jobId": "demo"},
            })
        put(conn, SITE, "active", "current", {"siteId": SITE, "releaseId": version, "spec": home})
        put(conn, SITE, "published-pages", "current", pages)
        put(conn, SITE, "draft", "current", {"spec": {**home, "siteName": "Draft only"}})
        domains.bind(conn, SITE, ["sample"])
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "candidate"))
    return tmp_path / "original/mock.sqlite"


def test_compact_copy_keeps_each_generations_frame_and_restores_it(framed_backup, tmp_path):
    untouched = framed_backup.read_bytes()
    with readonly(framed_backup) as original, trial_copy(original, substitute) as candidate:
        assert inventory(candidate)["affectedPages"] == 0
        for generation in (1, 2):
            version = f"v{generation}"
            archived = get(candidate, SITE, "release-history", str(generation))
            request = get(candidate, SITE, "release-input", version)
            assert request["pages"] == archived["pages"]
            assert request["specHash"] == archived["specHash"] == release_hash(archived["spec"], archived["pages"])
            assert archived["mainSpecHash"] == spec_hash(archived["spec"])
            [saved] = archived["pages"]
            assert saved["inheritsHome"] and saved["pageId"] == "p_news"
            assert not set(saved["spec"]).intersection(page_links.APPEARANCE)
            assert len(saved["spec"]["blocks"]) == 10
            assert not any(map(page_links.framing, saved["spec"]["blocks"]))
            assert saved["spec"]["blocks"][0]["type"] == "CategoryCards"
            assert saved["spec"]["links"][0]["target"]["sectionId"] == "footer_" + version
        assert get(candidate, SITE, "published-pages", "current") == archived["pages"]
        old = get(candidate, SITE, "release-history", "1")
        previous_hash = get(original, SITE, "release-history", "1")["specHash"]
        (tmp_path / "candidate").mkdir()
        with closing(sqlite3.connect(tmp_path / "candidate/mock.sqlite")) as dest:
            candidate.backup(dest)

    with TestClient(app) as control, TestClient(runtime) as public:
        def check_frame(generation):
            spec = public.get("/hosts/sample/news").json()["spec"]
            assert (spec["siteName"], spec["brandColor"]) == (f"Name {generation}", f"#{generation}23456")
            assert spec["set"] == "photo" and len(spec["blocks"]) == 12
            header, *body, footer = spec["blocks"]
            assert header["id"] == f"header_v{generation}" and header["props"]["menu"][0]["target"] == "CategoryCards"
            assert footer["id"] == f"footer_v{generation}" == spec["links"][0]["target"]["sectionId"]
            assert body[0]["type"] == "CategoryCards"

        check_frame(2)
        headers = {**AUTH, "Idempotency-Key": "restore-frame"}
        body = {"expectedGeneration": 2, "targetGeneration": 1, "targetHash": previous_hash}
        assert control.post(API + "releases", headers=headers, json=body).status_code == 409
        check_frame(2)
        body["targetHash"] = old["specHash"]
        assert control.post(API + "releases", headers=headers, json=body).status_code == 202
        check_frame(1)
        with db() as conn:
            restored = get(conn, SITE, "release-history", "3")
            assert restored["pages"] == old["pages"] and restored["specHash"] == old["specHash"]
            assert restored["restoredFrom"] == 1
            assert get(conn, SITE, "draft", "current")["spec"]["siteName"] == "Draft only"
    assert framed_backup.read_bytes() == untouched


@pytest.mark.parametrize(("kind", "key"), [("release-history", "1"), ("release-input", "v1")])
def test_compact_body_must_fit_its_own_home_not_the_current_set(framed_backup, kind, key):
    with closing(sqlite3.connect(framed_backup)) as conn, conn:
        entry = get(conn, SITE, kind, key)
        home = entry["spec"]
        # The older home fits in nine slots, but its body and frame need twelve.
        # Borrowing the current release's photo set would approve a broken restore.
        home.pop("set")
        home["blocks"] = [*home["blocks"][:2], home["blocks"][-1]]
        if kind == "release-history":
            entry["mainSpecHash"] = spec_hash(home)
        entry["specHash"] = release_hash(home, entry["pages"])
        put(conn, SITE, kind, key, entry)
    untouched = framed_backup.read_bytes()
    with readonly(framed_backup) as original, pytest.raises(ValueError, match="more than nine sections"), trial_copy(
        original, substitute
    ):
        pass
    assert framed_backup.read_bytes() == untouched


@pytest.mark.parametrize("kind,field", [
    ("release-history", "specHash"), ("release-history", "mainSpecHash"), ("release-input", "specHash"),
    ("proposal", "candidateHash"), ("proposal", "proposalId"), ("active", "releaseId"),
    ("release-history", "generation"),
])
def test_prior_hash_or_generation_mismatch_stops_before_transform(backup, kind, field):
    with closing(sqlite3.connect(backup)) as conn, conn:
        site, key, raw = conn.execute("SELECT site,id,data FROM records WHERE kind=? LIMIT 1", (kind,)).fetchone()
        put(conn, site, kind, key, {**json.loads(raw), field: "ai-wrong" if field == "proposalId" else "wrong"})
    with readonly(backup) as original, pytest.raises(ValueError), trial_copy(original, lambda _: pytest.fail()):
        pass


def test_consistent_but_old_active_generation_does_not_hide_a_newer_release(backup):
    with closing(sqlite3.connect(backup)) as conn, conn:
        first = get(conn, SITE, "release-history", "1")
        put(conn, SITE, "release-generation", "current", 1)
        put(conn, SITE, "active", "current", {"siteId": SITE, "releaseId": "old", "spec": first["spec"]})
    with readonly(backup) as original, pytest.raises(ValueError, match="Latest"), trial_copy(original, substitute):
        pass


def test_unapproved_rule_and_stale_targets_never_yield_a_partial_copy(backup):
    with readonly(backup) as original:
        with pytest.raises(ValueError), trial_copy(original, lambda block: block):
            pass
        with pytest.raises(ValueError), trial_copy(original, lambda block: {**substitute(block), "id": "changed"}):
            pass
        with pytest.raises(ValueError), trial_copy(original, lambda block: {**substitute(block), "type": "SiteHeader"}):
            pass
    with closing(sqlite3.connect(backup)) as conn, conn:
        draft = get(conn, SITE, "draft", "current")
        draft["spec"]["blocks"][0]["props"]["menu"][0]["target"] = "OverviewBand"
        put(conn, SITE, "draft", "current", draft)
    with readonly(backup) as original, pytest.raises(ValueError, match="Unresolved"), trial_copy(original, substitute):
        pass


@pytest.mark.parametrize("kind,key,value", [
    ("release-pending", "current", "waiting"),
    ("release", "request", {"requestId": "request", "status": "pending"}),
    ("release", "lost", {"requestId": "lost", "status": "pending"}),
    ("edge-switch", "current", {"requestId": "request"}),
    ("job-input", "working", {"prompt": "PRIVATE_TEXT"}),
    ("job", "working", {"status": "running"}),
])
def test_pending_work_blocks_conversion_even_if_latest_pointer_is_stale(backup, kind, key, value):
    with closing(sqlite3.connect(backup)) as conn, conn:
        put(conn, SITE, kind, key, value)
    with readonly(backup) as original, pytest.raises(ValueError, match="Unsettled"), trial_copy(original, substitute):
        pass
