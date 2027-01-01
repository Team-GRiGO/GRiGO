"""Integration check for a disposable, empty web.sql database with both API roles."""
import os
import sqlite3
from contextlib import contextmanager

import psycopg
import pytest

from infra.postgres.migrate_web import migrate
from packages import rds
from packages.login import login_store


@pytest.mark.skipif(not os.getenv("GRIGO_TEST_PG_PORT"), reason="requires disposable PostgreSQL")
def test_admin_login_boundary(monkeypatch):
    def connect(scope):
        return psycopg.connect(
            host="127.0.0.1", port=os.environ["GRIGO_TEST_PG_PORT"],
            dbname=os.getenv("GRIGO_TEST_PG_DB", "postgres"), user="grigo_web_" + scope,
            options="-c search_path=pg_catalog,grigo",
        )

    source = sqlite3.connect(":memory:")
    source.executescript("""
        CREATE TABLE records(site,kind,id,data);
        INSERT INTO records VALUES ('studio','job','one','{}');
        CREATE TABLE logins(site,kind,id,provider,value,expires);
        INSERT INTO logins VALUES
            ('studio','session','founder','','',4102444800),
            ('public','state','visitor','','',4102444800),
            ('admin','session','old','','',4102444800),
            ('admin','attempt','old','','',4102444800);
    """)
    migrate(source, connect)
    migrate(source, connect, apply=True)
    source.close()

    @contextmanager
    def transaction(scope, wait=None, *, read_only=False):
        assert not read_only
        with connect(scope) as conn:
            yield conn

    monkeypatch.setattr(rds, "transaction", transaction)
    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    with login_store("control") as control:
        assert control.execute("SELECT site FROM logins").fetchall() == [("studio",)]
        for kind in ("session", "attempt"):
            control.execute("INSERT INTO logins VALUES ('admin', ?, 'new', '', '', 4102444800)", (kind,))
    with login_store("runtime") as visitor:
        assert visitor.execute("SELECT site FROM logins").fetchall() == [("public",)]
        assert visitor.execute("DELETE FROM logins WHERE site='admin' RETURNING id").fetchall() == []
        for kind in ("session", "attempt"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with connect("runtime") as writer:
                    writer.execute("INSERT INTO logins VALUES ('admin', %s, 'fake', '', '', 4102444800)", (kind,))
    with login_store("control") as control:
        assert control.execute("DELETE FROM logins WHERE site='admin' RETURNING id").fetchall() == [("new",)] * 2
