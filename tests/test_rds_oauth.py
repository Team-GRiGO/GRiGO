"""Disposable PostgreSQL 17 only. Run against local roles, never application DBs."""
import json
import os
import sqlite3
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import psycopg
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from psycopg import sql

from infra.postgres.migrate_web import migrate
from packages import login, oauth, rds
from packages.local import PostgresConnection, get, put

pytestmark = pytest.mark.skipif(not os.getenv("GRIGO_OAUTH_PG_PORT"), reason="needs disposable local PostgreSQL")
ROOT = Path(__file__).resolve().parents[1] / "infra/postgres"


@pytest.fixture
def cluster(monkeypatch):
    port = int(os.environ["GRIGO_OAUTH_PG_PORT"])
    name = "oauth_check_" + uuid4().hex

    def open_db(user="postgres", database=name):
        return psycopg.connect(
            host="127.0.0.1", port=port, dbname=database, user=user,
            options="-c search_path=pg_catalog,grigo", connect_timeout=4,
        )

    def connect(scope):
        return open_db("grigo_web_" + scope)

    def local_target(scope):
        return {"host": "127.0.0.1", "port": port, "dbname": name, "user": "grigo_web_" + scope}

    monkeypatch.setattr(rds, "connection_settings", local_target)
    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    with open_db(database="postgres") as admin:
        admin.autocommit = True
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        try:
            with open_db() as owner:
                owner.execute((ROOT / "web.sql").read_text(encoding="utf8"))
            yield open_db, connect
        finally:
            rds.close_pools()
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


STEPS = ("oauth.sql", "web_features.sql", "web_images.sql", "web_voice.sql", "web_catalog.sql", "web_orders.sql")
SITES = ("web_sites.sql",)  # after the import


def install(open_db, steps=STEPS):
    with open_db() as owner:
        owner.autocommit = True
        for name in steps:
            owner.execute((ROOT / name).read_text(encoding="utf8"))


def test_failed_orders_step_changes_nothing_and_can_be_repeated(cluster):
    open_db, _ = cluster
    install(open_db, STEPS[:-1])

    def state():
        with open_db() as owner:
            return owner.execute(
                "SELECT to_regclass('grigo.order_stock'), to_regclass('grigo.orders'), "
                "(SELECT qual LIKE '%orders%' FROM pg_policies WHERE policyname='runtime_public')"
            ).fetchone()

    with open_db() as owner:
        owner.execute("CREATE TABLE grigo.order_items ()")
    with pytest.raises(psycopg.errors.DuplicateTable):
        install(open_db, STEPS[-1:])
    assert state() == (None, None, False)
    with open_db() as owner:
        owner.execute("DROP TABLE grigo.order_items")
    install(open_db, STEPS[-1:])
    assert state() == ("order_stock", "orders", True)


@pytest.mark.parametrize("existing", ["session", "member"])
def test_failed_ddl_is_atomic(cluster, existing):
    open_db, _ = cluster
    with open_db() as owner:
        if existing == "session":
            owner.execute("INSERT INTO logins VALUES ('studio','session','s','google','x',4102444800)")
        else:
            owner.execute("""INSERT INTO records VALUES ('studio','member','k','"original"')""")
        oid = owner.execute("SELECT 'grigo.logins'::regclass::oid").fetchone()
    with pytest.raises(psycopg.errors.RaiseException):
        install(open_db)
    with open_db() as owner:
        assert owner.execute("SELECT 'grigo.logins'::regclass::oid").fetchone() == oid
        for table in ("accounts", "oauth_links", "pre_import_logins"):
            assert owner.execute("SELECT to_regclass(%s)", ("grigo." + table,)).fetchone() == (None,)
        assert owner.execute("SELECT count(*) FROM logins").fetchone() == (int(existing == "session"),)
        assert owner.execute("SELECT count(*) FROM records").fetchone() == (int(existing == "member"),)


def test_import_and_rollback(cluster, monkeypatch):
    open_db, connect = cluster
    install(open_db)
    key = login.digest("google:old")
    source = sqlite3.connect(":memory:")
    source.executescript("""
        CREATE TABLE records(site,kind,id,data);
        CREATE TABLE logins(site,kind,id,provider,value,expires);
        INSERT INTO logins VALUES ('studio','session','old','google','profile',4102444800);
        INSERT INTO logins VALUES ('admin','attempt','expired','','x',4102444800);
        INSERT INTO logins VALUES ('admin','session','ops','','x',4102444800);
    """)
    source.execute("INSERT INTO records VALUES ('studio','member',?,?)", (key, json.dumps("original")))
    migrate(source, connect)
    migrate(source, connect, apply=True)
    migrate(source, connect, apply=True)
    with connect("control") as conn:
        assert conn.execute("SELECT value FROM logins").fetchall() == [("profile",)]
        conn.execute("UPDATE oauth_links SET provider='kakao'")
    for apply in (False, True):
        with pytest.raises(ValueError, match="Unverified OAuth provider"):
            migrate(source, connect, apply)
    with connect("control") as conn:
        with pytest.raises(HTTPException, match="provider mismatch"):
            login.resolve_identity(PostgresConnection(conn), "studio", "google", key)
        conn.execute("UPDATE oauth_links SET provider=NULL")
    source.close()
    with connect("control") as conn:
        adapter = PostgresConnection(conn)
        assert login.resolve_identity(adapter, "studio", "google", key) == "original"
        assert conn.execute("SELECT provider FROM oauth_links").fetchone() == ("google",)
        # Same lookup and creation used by #135 while the old application runs.
        put(adapter, "studio", "member", login.digest("google:rollback"), "rolled-back")
    with connect("control") as conn:
        assert login.resolve_identity(PostgresConnection(conn), "studio", "google",
                                      login.digest("google:rollback")) == "rolled-back"

    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_CONTROL_ORIGIN", "https://control.test")
    monkeypatch.setenv("GRIGO_STUDIO_ORIGIN", "https://studio.test")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "fixture")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "fixture")
    monkeypatch.setattr(oauth, "exchange", lambda *args: ("new", "Test", None))
    app = FastAPI()
    app.include_router(login.login_router(founder=True))
    path = "/v1/auth/google"
    with TestClient(app, base_url="https://control.test", follow_redirects=False) as client:
        def sign_in():
            start = client.get(path + "/start")
            state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
            params = {"state": state, "code": "fixture"}
            assert client.get(path + "/callback", params=params).status_code == 307
            assert client.get(path + "/callback", params=params).status_code == 400
            return client.get("/v1/auth/me").json()["userId"]

        user = sign_in()
        monkeypatch.setenv("GRIGO_FOUNDER_A_USER_ID", user)
        with connect("control") as conn:
            assert get(PostgresConnection(conn), "studio", "member", login.digest("google:new")) == user
        def old_lookup(conn, site, provider, key):
            # #135 looks up only the legacy JSON, creating a new ID if missing.
            existing = get(conn, site, "member", key)
            if not existing:
                existing = uuid4().hex
                put(conn, site, "member", key, existing)
            return existing

        with monkeypatch.context() as rollback:
            rollback.setattr(login, "resolve_identity", old_lookup)
            assert sign_in() == user
            assert client.get("/v1/auth/me").json()["siteId"] == "founder-a"
        assert sign_in() == user
        assert client.get("/v1/auth/me").json()["siteId"] == "founder-a"
        assert client.post("/v1/auth/logout").status_code == 200
        assert client.get("/v1/auth/me").json() == {}
        sign_in()
        monkeypatch.setattr(login, "time", lambda: 4200000000)
        assert client.get("/v1/auth/me").json() == {}


def test_mapping_conflict_returns_safe_retry_without_a_login(cluster, monkeypatch, caplog):
    open_db, _ = cluster
    install(open_db)
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_CONTROL_ORIGIN", "https://control.test")
    monkeypatch.setenv("GRIGO_STUDIO_ORIGIN", "https://studio.test")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "fixture")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "fixture")
    monkeypatch.setattr(oauth, "exchange", lambda *args: ("private_id", "Test", None))

    def mismatched(*args):
        from fastapi import HTTPException

        raise HTTPException(403, "Member mapping mismatch")

    monkeypatch.setattr(login, "resolve_identity", mismatched)
    app = FastAPI()
    app.include_router(login.login_router(founder=True))
    path = "/v1/auth/google"
    with TestClient(app, base_url="https://control.test", follow_redirects=False) as client:
        for html in (True, False):
            start = client.get(path + "/start")
            state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
            result = client.get(
                path + "/callback", params={"code": "private_code", "state": state},
                headers={"Accept": "text/html" if html else "application/json"},
            )
            if html:
                assert result.status_code == 307
                assert result.headers["location"] == "https://studio.test/?loginError=1#login"
                assert result.headers["referrer-policy"] == "no-referrer"
                assert result.headers["cache-control"] == "no-store"
            else:
                assert result.status_code == 403
            assert client.get("/v1/auth/me").json() == {}
    failures = [s for s in caplog.messages if s.startswith("LOGIN_FAILED")]
    assert len(failures) == 2
    assert all("reason=identity_mismatch" in msg and "private" not in msg for msg in failures)


def test_operator_login(cluster, monkeypatch):
    # #132 is a separate pull request. Exercise its actual router when present.
    admin = pytest.importorskip("packages.admin_login")
    open_db, connect = cluster
    install(open_db)
    monkeypatch.setenv("GRIGO_ADMIN_ACCOUNTS", admin.entry("operator", "admin", "safe-test-password"))
    app = FastAPI()
    app.include_router(admin.router)
    root = "/v1/admin"
    with TestClient(app, base_url="https://control.test") as browser:
        def attempt(password):
            return browser.post(root + "/login", json={"id": "operator", "password": password})

        assert attempt("safe-test-password").status_code == 200
        with connect("control") as role:
            assert role.execute("SELECT count(*) FROM logins WHERE site='admin' AND kind='session'").fetchone() == (1,)
        with connect("runtime") as visitor:
            assert visitor.execute("SELECT count(*) FROM logins WHERE site='admin'").fetchone() == (0,)
        assert browser.post(root + "/logout").status_code == 200
        with connect("control") as role:
            assert role.execute("SELECT count(*) FROM logins WHERE site='admin' AND kind='session'").fetchone() == (0,)
        for _ in range(admin.ACCOUNT_LIMIT):
            assert attempt("invalid").status_code == 401
        assert attempt("safe-test-password").status_code == 429
        with connect("runtime") as visitor:
            assert visitor.execute("DELETE FROM logins WHERE site='admin' RETURNING id").fetchall() == []
        with connect("control") as role:
            assert role.execute("SELECT count(*) FROM logins WHERE site='admin' AND kind='attempt'").fetchone()[0] >= admin.ACCOUNT_LIMIT


def test_rehearse_after_control_commit_and_full_import(cluster):
    open_db, connect = cluster
    install(open_db)
    source = sqlite3.connect(":memory:")
    source.executescript("""
        CREATE TABLE records(site,kind,id,data);
        CREATE TABLE logins(site,kind,id,provider,value,expires);
        INSERT INTO records VALUES
          ('founder-b','active','current','{"version":1}'),
          ('founder-b','publication','flag','true'),
          ('founder-b','member','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa','"visitor"');
    """)
    migrate(source, connect)
    with connect("control") as conn:
        assert conn.execute("SELECT count(*) FROM records").fetchone() == (0,)

    def fail_second_scope(scope):
        if scope == "runtime":
            raise RuntimeError("runtime interrupted")
        return connect(scope)

    with pytest.raises(RuntimeError, match="runtime interrupted"):
        migrate(source, fail_second_scope, apply=True)
    migrate(source, connect)
    with connect("runtime") as conn:
        assert conn.execute("SELECT count(*) FROM records").fetchone() == (2,)
    migrate(source, connect, apply=True)
    migrate(source, connect)
    with connect("runtime") as conn:
        assert conn.execute("SELECT count(*) FROM records").fetchone() == (3,)
    for change in (
        """UPDATE records SET data='false' WHERE kind='publication'""",
        """INSERT INTO records VALUES ('founder-b','active','extra','{}')""",
    ):
        with open_db() as conn:
            conn.execute(change)
        with pytest.raises(ValueError, match="Target differs"):
            migrate(source, connect)
        with open_db() as conn:
            conn.execute("DELETE FROM records WHERE id='extra'")
            conn.execute("UPDATE records SET data='true' WHERE kind='publication'")
    source.close()

def test_role_boundaries_for_members_and_published_records(cluster):
    open_db, connect = cluster
    install(open_db)
    with connect("control") as control:
        control.execute("INSERT INTO records VALUES ('founder-b','active','current','{}')")
        control.execute("INSERT INTO records VALUES ('studio','member','one','{}')")
        control.execute("INSERT INTO records VALUES ('founder-a','job','one','{}')")
    with connect("runtime") as visitor:
        assert visitor.execute("SELECT kind FROM records").fetchall() == [("active",)]
        assert visitor.execute("UPDATE records SET data='false' WHERE kind='active' RETURNING id").fetchall() == []
    for scope, site, kind in (
        ("runtime", "studio", "member"),
        ("control", "founder-b", "member"),
        ("runtime", "founder-a", "job"),
        ("runtime", "founder-b", "active"),
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with connect(scope) as writer:
                writer.execute("INSERT INTO records VALUES (%s,%s,'denied','{}')", (site, kind))
    with connect("control") as control:
        assert control.execute("SELECT data FROM records WHERE kind='active'").fetchone() == ("{}",)
