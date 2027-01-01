from contextlib import contextmanager

import psycopg
import pytest

from packages import forms, local, rds
from packages.login import login_store


@pytest.mark.parametrize("scope", ["control", "runtime"])
def test_rds_backend(monkeypatch, scope):
    calls = []

    class Connection:
        def execute(self, query, params=()):
            calls.append((query, params))

    @contextmanager
    def connect(role, wait=None, *, read_only=False):
        assert not read_only
        assert role == scope
        yield Connection()

    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    monkeypatch.setattr(rds, "transaction", connect)
    with login_store(scope) as conn:
        local.put(conn, "studio", "job", "item", {"n": 1})
    assert len(calls) == 2
    assert "DELETE FROM logins" in calls[0][0]
    assert "ON CONFLICT" in calls[1][0]
    assert "?" not in calls[1][0]


@pytest.mark.parametrize(("wait", "timeout"), [(None, None), (0.5, "500ms"), (0, "1ms")])
def test_wait_applies_before_advisory_lock(monkeypatch, wait, timeout):
    calls = []

    class Recorder:
        def execute(self, query, params):
            calls.append((query, params))

    @contextmanager
    def record_connection(lane, **settings):
        assert lane == "control"
        assert settings["sslmode"] == "verify-full"
        assert "lock_timeout=6000" in settings["options"]
        yield Recorder()

    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    monkeypatch.setenv("GRIGO_RDS_HOST", "example.example.ap-northeast-2.rds.amazonaws.com")
    monkeypatch.setenv("GRIGO_RDS_CONTROL_PASSWORD", "fixture")
    monkeypatch.setattr(rds, "_borrow", record_connection)
    with local.db(wait=wait):
        pass
    assert "pg_advisory_xact_lock" in calls.pop()[0]
    if timeout is not None:
        assert calls == [("SELECT set_config('lock_timeout', %s, true)", (timeout,))]
    else:
        assert not calls


def test_static_origin_lookup_has_separate_short_read_only_limits(monkeypatch):
    from threading import BoundedSemaphore

    calls = []

    class Reader:
        def execute(self, query, params):
            calls.append(query)
            assert params == ("sample", "domains", "current")
            return self

        def fetchone(self):
            return ('["shop"]',)

    @contextmanager
    def connect(lane, **settings):
        assert lane == "origin"
        assert settings["sslmode"] == "verify-full" and settings["user"] == "grigo_web_runtime"
        assert settings["connect_timeout"] == 2
        for option in ("default_transaction_read_only=on", "statement_timeout=750", "lock_timeout=250"):
            assert option in settings["options"]
        yield Reader()

    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    monkeypatch.setenv("GRIGO_RDS_HOST", "example.example.ap-northeast-2.rds.amazonaws.com")
    monkeypatch.setenv("GRIGO_RDS_RUNTIME_PASSWORD", "fixture")
    monkeypatch.setattr(rds, "_borrow", connect)
    slot = BoundedSemaphore(1)
    monkeypatch.setattr(rds, "_ORIGIN_SLOTS", slot)
    with slot:
        assert not forms.static_origin_allowed("sample", "https://shop.grigo.site")
    assert forms.static_origin_allowed("sample", "https://shop.grigo.site")
    assert calls == ["SELECT data FROM records WHERE site=%s AND kind=%s AND id=%s"]


def test_waiting_origin_request_is_admitted_after_slot_release(monkeypatch, caplog):
    from threading import BoundedSemaphore, Event, Thread

    slot = BoundedSemaphore(1)
    waiting = Event()

    class Gate:
        def acquire(self, timeout):
            assert timeout == 0.5
            waiting.set()
            return slot.acquire(timeout=timeout)

        def release(self):
            slot.release()

    @contextmanager
    def connect(*args, **kwargs):
        yield object()

    monkeypatch.setattr(rds, "_ORIGIN_SLOTS", Gate())
    monkeypatch.setattr(rds, "_borrow", connect)
    monkeypatch.setattr(rds, "connection_settings", lambda role: {})
    slot.acquire()
    thread = Thread(target=lambda: (waiting.wait(timeout=2), slot.release()))
    thread.start()
    try:
        with rds.origin_reader() as conn:
            assert conn is not None
    finally:
        thread.join(timeout=3)
    assert not caplog.messages


def test_origin_refusals_distinguish_capacity_and_query_errors_without_request_data(monkeypatch, caplog):
    def queue_full():
        raise TimeoutError("private")

    def disconnected():
        raise psycopg.OperationalError("private")

    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    for failure in (queue_full, disconnected):
        monkeypatch.setattr(rds, "origin_reader", failure)
        assert not forms.static_origin_allowed("private", "https://private.grigo.site")
    assert "capacity" in caplog.messages[-2]
    assert "database" in caplog.messages[-1]
    assert "private" not in caplog.text
    assert not forms._ORIGIN_CHECKS


def test_publication_static_lock_covers_acceptance_and_failure(monkeypatch):
    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "isolated")
    monkeypatch.setattr(local, "db", lambda **kwargs: kwargs)
    assert local.publication_db() == {"wait": 30, "publish_lane": "publisher"}
    assert local.publication_db(journal=True) == {"wait": 30, "publish_lane": "journal"}
    monkeypatch.delenv("GRIGO_PUBLISH_STACK")
    assert local.publication_db() == {}


def test_publication_reacquisition_extends_only_the_lock_statement():
    calls = []

    class Recorder:
        def execute(self, query, params=()):
            calls.append((query, params))

    rds.reacquire_after_switch(Recorder())
    assert calls == [
        ("SET LOCAL statement_timeout = '35s'", ()),
        ("SELECT set_config('lock_timeout', %s, true)", ("30000ms",)),
        ("SELECT pg_advisory_xact_lock(%s)", (0x475249474F,)),
        ("SET LOCAL lock_timeout TO DEFAULT", ()),
        ("SET LOCAL statement_timeout TO DEFAULT", ()),
    ]


def test_no_rds_fallback(monkeypatch):
    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    monkeypatch.setenv("GRIGO_RDS_HOST", "localhost")
    with pytest.raises(RuntimeError, match="RDS"):
        with local.db():
            pytest.fail("Unexpected fallback")


@pytest.mark.parametrize("host", ["localhost", "a.b.us-east-1.rds.amazonaws.com",
                                  "bad,app.id.ap-northeast-2.rds.amazonaws.com"])
def test_import_rejects_invalid_endpoint(monkeypatch, host):
    from infra.postgres.migrate_web import connect

    monkeypatch.setenv("GRIGO_RDS_HOST", host)
    with pytest.raises(RuntimeError, match="Seoul RDS"):
        connect("control")

def test_migration_and_web_role_share_public_ca(monkeypatch):
    from infra.postgres.migrate_web import connect

    monkeypatch.setenv("GRIGO_RDS_HOST", "example.example.ap-northeast-2.rds.amazonaws.com")
    monkeypatch.setattr(psycopg, "connect", lambda **settings: settings)
    for role in ("control", "runtime"):
        monkeypatch.setenv("GRIGO_RDS_" + role.upper() + "_PASSWORD", "fixture")
        for settings in (connect(role), rds.connection_settings(role)):
            assert settings["sslmode"] == "verify-full"
            assert settings["sslrootcert"] == "/etc/pki/grigo/seoul.pem"
            assert settings["user"] == "grigo_web_" + role


def test_rds_dropin_fails_closed():
    from pathlib import Path

    units = Path(__file__).resolve().parents[1] / "infra/ec2"
    base = (units / "grigo-web@.service").read_text(encoding="utf-8")
    assert "EnvironmentFile=-/etc/grigo/rds.env" not in base
    override = (units / "rds-required.conf").read_text(encoding="utf-8").splitlines()
    assert "EnvironmentFile=/etc/grigo/rds.env" in override
    assert 'ExecStartPre=/usr/bin/test "${GRIGO_STORAGE}" = rds' in override
    assert "User=ssm-user" in base
    for check in ("-r", "-s"):
        assert f"ExecStartPre=/usr/bin/test {check} {rds.SEOUL_CA}" in override
