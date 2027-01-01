import json
import sqlite3
from contextlib import closing
from hashlib import sha256

import pytest

from scripts import check_saved_components as saved

PHOTO = "stock_class__01.webp"


@pytest.fixture
def release(tmp_path, monkeypatch):
    monkeypatch.setattr(saved, "ROOT", tmp_path)
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    for name in ("GRIGO_PUBLISH_DIR", "GRIGO_PUBLISH_STACK", "GRIGO_SPLIT_DB_TEST"):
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


@pytest.mark.parametrize("kind", saved.PAGE_KINDS)
def test_unavailable_saved_photo_stops_deployment_even_in_history(release, kind):
    insert(release, "active", {"spec": {"image": "assets/stock_class__01.svg"}})
    insert(release, kind, {"pages": [{"spec": {"props": {"src": "assets/stock_held.svg"}}}]})
    original = release.read_bytes()
    with pytest.raises(SystemExit) as exc:
        saved.main()
    assert f"{kind}=1" in str(exc.value)
    assert "private" not in str(exc.value) and "stock_held" not in str(exc.value)
    assert release.read_bytes() == original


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
