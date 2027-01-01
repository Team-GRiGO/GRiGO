from contextlib import contextmanager
from types import SimpleNamespace

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout, TooManyRequests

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
    monkeypatch.setattr(rds, "monotonic", lambda: 10.0)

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


@pytest.mark.parametrize("error", [PoolTimeout, TooManyRequests])
def test_pool_overflow_has_retry_guidance_on_both_apis(monkeypatch, error):
    from main import app as control
    from runtime import app as runtime

    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "0")
    monkeypatch.setattr(rds, "connection_settings", lambda role: {})

    def overloaded(*args, **kwargs):
        raise error("connection details must stay private")

    monkeypatch.setattr(rds, "_borrow", overloaded)
    for app, path in (
        (control, "/v1/sites/founder-a/publication"),
        (runtime, "/sites/founder-a"),
        (control, "/v1/auth/google/start"),
    ):
        response = TestClient(app).get(path, headers={"Authorization": "Bearer dev-a"}, follow_redirects=False)
        assert response.status_code == 503, response.text
        assert response.headers["Retry-After"] == "1"
        assert response.json() == {"detail": "DATABASE_BUSY"}


@pytest.mark.parametrize("wait", [None, 0.5, 30])
def test_only_the_initial_lock_failure_gets_a_generic_retry_response(monkeypatch, wait):
    from fastapi import HTTPException

    @contextmanager
    def lease(*args, **kwargs):
        yield SimpleNamespace(execute=lambda *args: None)

    def blocked(*args, **kwargs):
        raise psycopg.errors.LockNotAvailable("private host, site and SQL")

    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "0")
    monkeypatch.setattr(rds, "connection_settings", lambda role: {})
    monkeypatch.setattr(rds, "_borrow", lease)
    with monkeypatch.context() as initial:
        initial.setattr(rds, "lock", blocked)
        with pytest.raises(HTTPException) as caught, local.db(wait=wait):
            pytest.fail("the request must not run")
    assert caught.value.status_code == 503 and caught.value.detail == "DATABASE_BUSY"
    assert caught.value.headers == {"Retry-After": "1"}
    assert caught.value.__suppress_context__
    with pytest.raises(psycopg.errors.LockNotAvailable), local.db(wait=wait):
        blocked()


def test_pool_wait_is_subtracted_before_taking_the_writer_lock(monkeypatch):
    calls = []
    clock = [10.0]

    @contextmanager
    def borrow(lane, *, deadline, **settings):
        assert lane == "control" and deadline == 10.5
        clock[0] += 0.375
        yield SimpleNamespace(execute=lambda sql, params: calls.append(params))

    monkeypatch.setattr(rds, "monotonic", lambda: clock[0])
    monkeypatch.setattr(rds, "_borrow", borrow)
    monkeypatch.setattr(rds, "connection_settings", lambda role: {})
    with rds.transaction("control", wait=0.5):
        assert calls[0] == ("125ms",)


def test_pool_registry_wait_also_uses_the_request_budget(monkeypatch):
    monkeypatch.setattr(rds, "connection_settings", lambda role: {})
    with rds._POOL_LOCK, pytest.raises(PoolTimeout), rds.transaction("control", wait=0.02):
        pytest.fail("a blocked pool registry returned a lease")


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


@pytest.mark.parametrize("storage", [None, "sqlite", "postgres-test"])
def test_non_web_commands_cannot_open_old_sqlite_after_cutover(monkeypatch, tmp_path, storage, capsys):
    import sys

    from packages import cutover, edge_recovery
    from workers.checks import main as checker

    marker = tmp_path / "90-rds-required.conf"
    marker.touch()
    monkeypatch.setattr(cutover, "RDS_REQUIRED", marker)
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    if storage is None:
        monkeypatch.delenv("GRIGO_STORAGE", raising=False)
    else:
        monkeypatch.setenv("GRIGO_STORAGE", storage)
    with pytest.raises(RuntimeError, match="cutover"), local.db():
        pytest.fail("stale SQLite was opened")
    with pytest.raises(RuntimeError, match="cutover"):
        edge_recovery.recover("founder-a", check_only=True)
    monkeypatch.setattr(sys, "argv", ["edge_recovery", "founder-a", "--check"])
    with pytest.raises(SystemExit) as result:
        edge_recovery.main()
    assert result.value.code != 0 and "idle" not in capsys.readouterr().out
    monkeypatch.setattr(checker, "run_once", lambda: pytest.fail("checker started"))
    monkeypatch.setattr(sys, "argv", ["checks", "--loop"])
    with pytest.raises(RuntimeError, match="cutover"):
        checker.main()
    assert not (tmp_path / "mock.sqlite").exists()
    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    assert cutover.storage_mode() == "rds"


@pytest.mark.parametrize("units,exit_code", [("grigo-check.service", 1), ("", 0), ("", 2), ("", 1)])
def test_cutover_requires_quiet_services_and_standalone_tools(monkeypatch, units, exit_code):
    from infra.postgres import migrate_web

    def list_units(command, **kwargs):
        assert "grigo-web*" in command and "grigo-check*" in command and "grigo-worker*" in command
        return units

    def processes(command, **kwargs):
        assert command[:2] == ["pgrep", "-f"]
        assert "workers" in command[-1] and "edge_recovery" in command[-1]
        return SimpleNamespace(returncode=exit_code)

    monkeypatch.setattr(migrate_web.subprocess, "check_output", list_units)
    monkeypatch.setattr(migrate_web.subprocess, "run", processes)
    if not units and exit_code == 1:
        migrate_web.ensure_stopped()
    else:
        with pytest.raises(SystemExit):
            migrate_web.ensure_stopped()


@pytest.mark.parametrize("migrating", [True, False])
def test_migration_and_worker_lock_the_same_directory(monkeypatch, tmp_path, migrating):
    import sys

    from packages import cutover

    held = {}

    def acquire(fd, flags):
        assert flags & 4  # nonblocking
        if held and (flags & 2 or any(x & 2 for x in held.values())):
            raise BlockingIOError
        held[fd] = flags

    def open_directory(path, flags):
        assert path == tmp_path
        return len(held) + 1

    # Exercise the Linux lock protocol even on the Windows rehearsal host.
    monkeypatch.setitem(sys.modules, "fcntl", SimpleNamespace(flock=acquire, LOCK_SH=1, LOCK_EX=2, LOCK_NB=4))
    monkeypatch.setattr(cutover, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(cutover, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(cutover, "os", SimpleNamespace(
        open=open_directory, close=lambda fd: held.pop(fd, None), O_RDONLY=0, O_DIRECTORY=1,
        getenv=lambda key, default: default,
    ))
    with cutover.maintenance_lock(migrating=migrating):
        with pytest.raises(RuntimeError, match="concurrently"), cutover.maintenance_lock(migrating=not migrating):
            pytest.fail("a competing process acquired the cutover lock")
    assert not held
    with cutover.maintenance_lock(migrating=not migrating):
        assert len(held) == 1
