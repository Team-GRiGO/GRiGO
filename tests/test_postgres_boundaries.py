"""Disposable local DB exercises; these do not provision production resources."""

import json
import os
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from main import app as control_app
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
from runtime import app as runtime_app

from infra.smoke.check_postgres_connection import validate_dsn
from infra.smoke.check_postgres_topology import inspect
from packages.release_delivery import ReleaseEvent, apply, checksum, deliver, enqueue
from packages.sitespec import A, B, spec_hash
from workers.release.worker import main as worker_main
from workers.release.worker import run_once

PROTOTYPE = Path(__file__).resolve().parents[1] / "infra" / "postgres" / "prototype"


@pytest.fixture
def isolated_databases():
    base = os.getenv("GRIGO_POSTGRES_INTEGRATION_URL")
    if not base:
        pytest.skip("Set GRIGO_POSTGRES_INTEGRATION_URL to a disposable local test DB")
    validate_dsn(base, local=True)
    prefix = "grigo_i_" + uuid4().hex[:12]
    roles = {env: f"{prefix}_{env}" for env in ("control", "sandbox", "live")}
    dbs = {env: f"{prefix}_{env}" for env in (*roles, "restore")}
    passwords = {env: uuid4().hex for env in roles}
    made_roles, made_dbs = [], []
    admin = psycopg.connect(base, autocommit=True)
    try:
        for env, role in roles.items():
            admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD {}")
                          .format(sql.Identifier(role), sql.Literal(passwords[env])))
            made_roles.append(role)
        for name in dbs.values():
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            made_dbs.append(name)
            admin.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))
        for env, role in roles.items():
            admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}")
                          .format(sql.Identifier(dbs[env]), sql.Identifier(role)))
            with psycopg.connect(make_conninfo(base, dbname=dbs[env]), autocommit=True) as conn:
                conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
                conn.execute("CREATE SCHEMA exercise")
                conn.execute("CREATE TABLE exercise.records (site text NOT NULL, kind text NOT NULL, id text NOT NULL, data text NOT NULL, PRIMARY KEY (site,kind,id))")
                conn.execute("ALTER TABLE exercise.records ENABLE ROW LEVEL SECURITY")
                conn.execute(sql.SQL("GRANT USAGE ON SCHEMA exercise TO {}").format(sql.Identifier(role)))
                conn.execute(sql.SQL("GRANT SELECT,INSERT ON exercise.records TO {}").format(sql.Identifier(role)))
                conn.execute(sql.SQL("CREATE POLICY tenant_scope ON exercise.records TO {} USING "
                                     "(site = NULLIF(current_setting('grigo.tenant_id', true), '')) "
                                     "WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''))")
                             .format(sql.Identifier(role)))
        yield base, dbs, roles, passwords
    finally:
        for name in reversed(made_dbs):
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        for role in reversed(made_roles):
            admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
        admin.close()


def connect_as(base, database, user, password):
    return psycopg.connect(make_conninfo(base, dbname=database, user=user, password=password), connect_timeout=5)


def test_worker_cli_rejects_remote_database(monkeypatch, capsys):
    monkeypatch.setenv("GRIGO_STORAGE", "postgres-test")
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "1")
    for target in ("CONTROL", "SANDBOX", "LIVE"):
        value = f"postgresql://u:secret@127.0.0.1/{target.lower()}"
        monkeypatch.setenv(f"GRIGO_TEST_{target}_URL", value)
        monkeypatch.setenv(f"GRIGO_TEST_WORKER_{target}_URL", value)
    monkeypatch.setenv("GRIGO_TEST_WORKER_LIVE_URL", "postgresql://u:secret@remote.example/live")
    monkeypatch.setattr("sys.argv", ["worker.py"])
    assert worker_main() == 1
    assert "secret" not in capsys.readouterr().out


def test_separate_database_role_and_rls(isolated_databases):
    base, dbs, roles, passwords = isolated_databases
    urls = {env: make_conninfo(base, dbname=dbs[env], user=role, password=passwords[env])
            for env, role in roles.items()}
    checks = inspect(urls, local=True)
    assert all(value for label, value in checks.items() if label != "TLS for all connections")
    same_connection = inspect({env: urls["control"] for env in roles}, local=True)
    assert not same_connection["three distinct databases"]
    assert not same_connection["three distinct roles"]
    for env in roles:
        for target in roles:
            if env != target:
                with pytest.raises(psycopg.OperationalError):
                    connect_as(base, dbs[target], roles[env], passwords[env])
        with connect_as(base, dbs[env], roles[env], passwords[env]) as conn:
            assert conn.execute("SELECT count(*) FROM exercise.records").fetchone()[0] == 0
            conn.execute("SELECT set_config('grigo.tenant_id', %s, true)", ("tenant-a",))
            conn.execute("INSERT INTO exercise.records VALUES (%s,%s,%s,%s)", ("tenant-a", "job", "1", "synthetic"))
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                conn.execute("INSERT INTO exercise.records VALUES (%s,%s,%s,%s)", ("tenant-b", "job", "2", "synthetic"))
            conn.commit()
            assert conn.execute("SELECT count(*) FROM exercise.records").fetchone()[0] == 0
            conn.execute("SELECT set_config('grigo.tenant_id', %s, true)", ("tenant-a",))
            assert conn.execute("SELECT count(*) FROM exercise.records").fetchone()[0] == 1
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                conn.execute("DELETE FROM exercise.records")


def test_synthetic_sqlite_copy_and_logical_restore(isolated_databases, tmp_path):
    base, dbs, _, _ = isolated_databases
    source = sqlite3.connect(tmp_path / "synthetic.sqlite")
    try:
        source.execute("CREATE TABLE records (site text, kind text, id text, data text, PRIMARY KEY(site,kind,id))")
        expected = [("tenant-a", "job", "1", '{"text":"합성 데이터"}'), ("tenant-b", "job", "2", '{"text":"example"}')]
        source.executemany("INSERT INTO records VALUES (?,?,?,?)", expected)
        source.commit()
        rows = source.execute("SELECT site,kind,id,data FROM records ORDER BY site,kind,id").fetchall()
    finally:
        source.close()
    with psycopg.connect(make_conninfo(base, dbname=dbs["control"])) as target:
        with target.cursor() as cur:
            cur.executemany("INSERT INTO exercise.records VALUES (%s,%s,%s,%s)", rows)
        copied = target.execute("SELECT site,kind,id,data FROM exercise.records ORDER BY site,kind,id").fetchall()
    assert copied == expected
    with psycopg.connect(make_conninfo(base, dbname=dbs["restore"])) as restored:
        restored.execute("CREATE TABLE records (site text, kind text, id text, data text, PRIMARY KEY (site,kind,id))")
        with restored.cursor() as cur:
            cur.executemany("INSERT INTO records VALUES (%s,%s,%s,%s)", copied)
        assert restored.execute("SELECT site,kind,id,data FROM records ORDER BY site,kind,id").fetchall() == expected


def test_release_delivery_retry_and_stale_fence(isolated_databases):
    base, dbs, _, _ = isolated_databases
    control_url = make_conninfo(base, dbname=dbs["control"])
    live_url = make_conninfo(base, dbname=dbs["live"])
    sandbox_url = make_conninfo(base, dbname=dbs["sandbox"])
    with (psycopg.connect(control_url, autocommit=True) as control,
          psycopg.connect(live_url, autocommit=True) as live,
          psycopg.connect(sandbox_url, autocommit=True) as sandbox):
        control.execute((PROTOTYPE / "control.sql").read_text(encoding="utf8"))
        for conn, target in ((live, "live"), (sandbox, "sandbox")):
            conn.execute((PROTOTYPE / "runtime.sql").read_text(encoding="utf8"))
            conn.execute("INSERT INTO grigo_delivery.environment(target) VALUES (%s)", (target,))
        event = ReleaseEvent(request_id="req-1", site_id="founder-a", target="live", expected_generation=0,
                             generation=1, release_id="v1", spec=A["spec"])
        with psycopg.connect(control_url) as pending:
            enqueue(pending, event)
            with pytest.raises(RuntimeError, match="open transaction"):
                deliver(pending, live, "req-1", target="live")
            pending.rollback()
        assert live.execute("SELECT count(*) FROM grigo_delivery.active").fetchone()[0] == 0
        enqueue(control, event)
        enqueue(control, event)
        with pytest.raises(ValueError):
            enqueue(control, event.model_copy(update={"release_id": "different"}))
        with pytest.raises(ValueError):
            apply(sandbox, event, checksum(event), target="sandbox")
        with pytest.raises(ValueError, match="environment mismatch"):
            apply(sandbox, event, checksum(event), target="live")
        with pytest.raises(ValueError, match="checksum"):
            apply(live, event, "0" * 64, target="live")
        # Simulate a crash after target commit and before control acknowledgment.
        apply(live, event, checksum(event), target="live")
        assert not control.execute("SELECT delivered FROM grigo_delivery.outbox WHERE request_id='req-1'").fetchone()[0]
        deliver(control, live, "req-1", target="live")
        deliver(control, live, "req-1", target="live")
        assert control.execute("SELECT delivered FROM grigo_delivery.outbox WHERE request_id='req-1'").fetchone()[0]
        assert live.execute("SELECT generation,release_id FROM grigo_delivery.active").fetchone() == (1, "v1")
        assert sandbox.execute("SELECT count(*) FROM grigo_delivery.active").fetchone()[0] == 0
        stale = event.model_copy(update={"request_id": "req-2", "release_id": "stale"})
        enqueue(control, stale)
        with pytest.raises(ValueError, match="stale generation"):
            deliver(control, live, "req-2", target="live")
        assert live.execute("SELECT generation,release_id FROM grigo_delivery.active").fetchone() == (1, "v1")


def test_pg_dump_restore_disposable_database(isolated_databases, tmp_path):
    if os.getenv("GRIGO_DOCKER_BACKUP_TEST") != "1":
        pytest.skip("Requires Docker access and GRIGO_DOCKER_BACKUP_TEST=1")
    base, dbs, _, _ = isolated_databases
    expected = ("site-a", "job", "1", '{"synthetic":true}')
    with psycopg.connect(make_conninfo(base, dbname=dbs["control"])) as conn:
        conn.execute("INSERT INTO exercise.records VALUES (%s,%s,%s,%s)", expected)
    backup = tmp_path / "synthetic.dump"
    with backup.open("wb") as stream:
        subprocess.run(["docker", "compose", "exec", "-T", "db", "pg_dump", "-U", "grigo",
                        "-d", dbs["control"], "--format=custom"], stdout=stream,
                       stderr=subprocess.PIPE, check=True, timeout=60)
    with backup.open("rb") as stream:
        subprocess.run(["docker", "compose", "exec", "-T", "db", "pg_restore", "-U", "grigo",
                        "-d", dbs["restore"], "--exit-on-error"], stdin=stream,
                       capture_output=True, check=True, timeout=60)
    with psycopg.connect(make_conninfo(base, dbname=dbs["restore"])) as conn:
        assert conn.execute("SELECT site,kind,id,data FROM exercise.records").fetchall() == [expected]


def test_competing_releases_only_one_activates(isolated_databases):
    base, dbs, _, _ = isolated_databases
    live_url = make_conninfo(base, dbname=dbs["live"])
    with psycopg.connect(live_url, autocommit=True) as conn:
        conn.execute((PROTOTYPE / "runtime.sql").read_text(encoding="utf8"))
        conn.execute("INSERT INTO grigo_delivery.environment(target) VALUES ('live')")
    barrier = Barrier(2)

    def submit(key):
        event = ReleaseEvent(request_id=key, site_id="founder-a", target="live", expected_generation=0,
                             generation=1, release_id=key, spec=A["spec"])
        with psycopg.connect(live_url, autocommit=True) as conn:
            barrier.wait(timeout=10)
            try:
                apply(conn, event, checksum(event), target="live")
                return "accepted"
            except ValueError:
                return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, ("first", "second"))) == ["accepted", "rejected"]


def test_worker_retries_failure_and_acknowledges_once(isolated_databases):
    base, dbs, _, _ = isolated_databases
    control_url = make_conninfo(base, dbname=dbs["control"])
    live_url = make_conninfo(base, dbname=dbs["live"])
    with (psycopg.connect(control_url, autocommit=True) as control,
          psycopg.connect(live_url, autocommit=True) as live):
        control.execute((PROTOTYPE / "control.sql").read_text(encoding="utf8"))
        live.execute((PROTOTYPE / "runtime.sql").read_text(encoding="utf8"))
        live.execute("INSERT INTO grigo_delivery.environment(target) VALUES ('live')")
        event = ReleaseEvent(request_id="worker-1", site_id="founder-a", target="live", expected_generation=0,
                             generation=1, release_id="v1", spec=A["spec"])
        enqueue(control, event)

        def unavailable(_target):
            raise RuntimeError("secret must not be stored")

        assert run_once(control, unavailable) == (0, 1)
        row = control.execute("SELECT attempts,last_error,delivered FROM grigo_delivery.outbox").fetchone()
        assert row == (1, "RuntimeError", False)
        # Target committed; the worker stopped before acknowledging control.
        apply(live, event, checksum(event), target="live")
        assert control.execute("SELECT delivered FROM grigo_delivery.outbox").fetchone() == (False,)
        control.execute("UPDATE grigo_delivery.outbox SET next_attempt_at=clock_timestamp()")
        assert run_once(control, lambda target: psycopg.connect(live_url)) == (1, 0)
        assert run_once(control, lambda target: psycopg.connect(live_url)) == (0, 0)
        assert live.execute("SELECT request_id FROM grigo_delivery.receipts").fetchall() == [("worker-1",)]
        assert live.execute("SELECT generation,release_id FROM grigo_delivery.active").fetchone() == (1, "v1")


def test_delivery_role_permissions(isolated_databases):
    base, dbs, roles, passwords = isolated_databases
    names = {"grigo_control_api": roles["control"], "grigo_delivery_worker": roles["sandbox"],
             "grigo_runtime_api": roles["live"]}

    def grants(filename):
        content = (PROTOTYPE / filename).read_text(encoding="utf8")
        for original, actual in names.items():
            content = content.replace(original, actual)
        return content

    with psycopg.connect(base, autocommit=True) as admin:
        for environment in ("control", "live"):
            admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}")
                          .format(sql.Identifier(dbs[environment]), sql.Identifier(roles["sandbox"])))
    with (psycopg.connect(make_conninfo(base, dbname=dbs["control"]), autocommit=True) as owner_control,
          psycopg.connect(make_conninfo(base, dbname=dbs["live"]), autocommit=True) as owner_live):
        owner_control.execute((PROTOTYPE / "control.sql").read_text(encoding="utf8"))
        owner_control.execute(grants("control-grants.sql"))
        owner_live.execute((PROTOTYPE / "runtime.sql").read_text(encoding="utf8"))
        owner_live.execute("INSERT INTO grigo_delivery.environment(target) VALUES ('live')")
        owner_live.execute(grants("runtime-grants.sql"))
        owner_live.execute("INSERT INTO grigo_booking.booking_sessions VALUES "
                           "('site-a','c1','t','1','2','1','1',1,1), ('site-b','c1','t','1','2','1','1',1,1)")
    event = ReleaseEvent(request_id="priv-1", site_id="founder-a", target="live", expected_generation=0,
                         generation=1, release_id="v1", spec=A["spec"])
    with connect_as(base, dbs["control"], roles["control"], passwords["control"]) as api:
        enqueue(api, event)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), api.transaction():
            api.execute("UPDATE grigo_delivery.outbox SET delivered=true")
    with (connect_as(base, dbs["control"], roles["sandbox"], passwords["sandbox"]) as worker,
          connect_as(base, dbs["live"], roles["live"], passwords["live"]) as public):
        worker.autocommit = True
        runtime_url = make_conninfo(base, dbname=dbs["live"], user=roles["sandbox"], password=passwords["sandbox"])
        assert run_once(worker, lambda target: psycopg.connect(runtime_url)) == (1, 0)
        assert public.execute("SELECT release_id FROM grigo_delivery.active").fetchone()[0] == "v1"
        with pytest.raises(psycopg.errors.InsufficientPrivilege), public.transaction():
            public.execute("UPDATE grigo_delivery.active SET release_id='tampered'")
        add = "INSERT INTO grigo_forms.submissions VALUES (%s,'s1','k1',%s,'2027-01-01','v1','{}','{}',NULL,'received')"
        public.execute("SELECT set_config('grigo.tenant_id', 'site-a', false)")
        public.execute(add, ("site-a", "0" * 64))
        assert public.execute("SELECT id FROM grigo_forms.submissions WHERE request_key='k1'").fetchone() == ("s1",)
        public.execute("INSERT INTO grigo_modules.module_notices VALUES ('site-a','forms','s1','2027-01-01','waiting',0)")
        book = ("INSERT INTO grigo_booking.bookings VALUES "
                "(%s,%s,%s,%s,'2027-01-01','c1','m1','{}','{}','confirmed',NULL)")
        public.execute(book, ("site-a", "b1", "k1", "0" * 64))
        with pytest.raises(psycopg.errors.UniqueViolation), public.transaction():
            public.execute(book, ("site-a", "b2", "k2", "0" * 64))
        public.execute("UPDATE grigo_booking.bookings SET status='cancelled', cancelled='2027-01-02' WHERE id='b1'")
        public.execute(book, ("site-a", "b2", "k2", "0" * 64))
        assert public.execute("SELECT count(*) FROM grigo_booking.booking_founder_cancels").fetchone()[0] == 0
        for denied, values in (("SELECT answers FROM grigo_forms.submissions", ()),
                               ("UPDATE grigo_booking.booking_sessions SET capacity=9", ()),
                               ("UPDATE grigo_booking.bookings SET answers='{}'", ()),
                               ("DELETE FROM grigo_booking.bookings", ()),
                               ("INSERT INTO grigo_booking.booking_founder_cancels VALUES ('site-a','b1')", ()),
                               (book, ("site-b", "b3", "k3", "0" * 64)),
                               ("UPDATE grigo_modules.module_notices SET state='sent'", ()),
                               ("DELETE FROM grigo_forms.submissions", ()),
                               (add, ("site-b", "0" * 64))):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), public.transaction():
                public.execute(denied, values)
        public.execute("SELECT set_config('grigo.tenant_id', 'site-b', false)")
        assert public.execute("SELECT count(id) FROM grigo_forms.submissions").fetchone()[0] == 0
        assert public.execute("SELECT count(*) FROM grigo_booking.bookings").fetchone()[0] == 0


@pytest.fixture
def split_urls(isolated_databases, monkeypatch):
    base, dbs, _, _ = isolated_databases
    urls = {env: make_conninfo(base, dbname=dbs[env]) for env in ("control", "sandbox", "live")}
    with psycopg.connect(urls["control"], autocommit=True) as conn:
        conn.execute((PROTOTYPE / "control.sql").read_text(encoding="utf8"))
    for target in ("sandbox", "live"):
        with psycopg.connect(urls[target], autocommit=True) as conn:
            conn.execute((PROTOTYPE / "runtime.sql").read_text(encoding="utf8"))
            conn.execute("INSERT INTO grigo_delivery.environment(target) VALUES (%s)", (target,))
            conn.execute("INSERT INTO grigo_delivery.active(site_id,generation,release_id,spec,digest) VALUES (%s,1,%s,%s,%s)",
                         (B["siteId"], B["baseRelease"], Jsonb(B["current"]), "0" * 64))
    monkeypatch.setenv("GRIGO_STORAGE", "postgres-test")
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "1")
    for target, url in urls.items():
        monkeypatch.setenv(f"GRIGO_TEST_{target.upper()}_URL", url)
    monkeypatch.setenv("GRIGO_RUNTIME_TARGET", "live")
    monkeypatch.setenv("GRIGO_DELIVERY_TARGET", "live")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    monkeypatch.setenv("GRIGO_AUTH_MODE", "mock")
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT", raising=False)
    monkeypatch.setenv("GRIGO_AI_MODE", "mock")
    return urls


def test_split_app_publishes_only_after_worker_delivery(split_urls, monkeypatch):
    urls = split_urls
    with TestClient(control_app) as api, TestClient(runtime_app) as runtime:
        headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": "create"}
        base_path = "/v1/sites/founder-a"
        created = api.post(base_path + "/generations", headers=headers, json={"prompt": A["prompt"]})
        job = api.get(base_path + "/generations/" + created.json()["jobId"], headers=headers).json()
        job.pop("status")
        headers["Idempotency-Key"] = "publish"
        request = api.post(base_path + "/releases", headers=headers, json=job)
        assert request.status_code == 202
        request_id = request.json()["requestId"]
        assert api.get(base_path + "/releases/" + request_id, headers=headers).json()["status"] == "pending"
        assert runtime.get("/sites/founder-a").status_code == 404

        def reject_visibility():
            for action in ("unpublish", "reopen"):
                response = api.post(base_path + "/" + action,
                                    headers={**headers, "Idempotency-Key": "visibility"})
                assert response.status_code == 501

        reject_visibility()
        assert api.get(base_path + "/releases/" + request_id, headers=headers).json()["status"] == "pending"
        with psycopg.connect(urls["control"], autocommit=True) as worker:
            def unavailable(_):
                raise RuntimeError("database unavailable")

            assert run_once(worker, unavailable) == (0, 1)
            assert api.get(base_path + "/releases/" + request_id, headers=headers).json()["status"] == "pending"
            assert runtime.get("/sites/founder-a").status_code == 404
            worker.execute("UPDATE grigo_delivery.outbox SET next_attempt_at=clock_timestamp()")
            assert run_once(worker, lambda target: psycopg.connect(urls[target])) == (1, 0)
        assert runtime.get("/sites/founder-a").json()["spec"] == job["spec"]
        assert api.get(base_path + "/releases/" + request_id, headers=headers).json()["status"] == "live"
        reject_visibility()
        assert api.get(base_path + "/publication", headers=headers).json() == {"status": "live", "reopenUntil": None}
        assert runtime.get("/sites/founder-a").json()["spec"] == job["spec"]
        # A delivered page is not proof that domain or business settings crossed databases.
        assert runtime.get("/hosts/studio-outage").status_code == 503
        assert api.post(base_path + "/customers", headers=headers, json={"open": True}).status_code == 501
        assert runtime.get("/sites/founder-a/booking").status_code == 501
        event = {"type": "visit", "visitorId": "guest", "eventId": "visit", "releaseId": "v1"}
        assert runtime.post("/sites/founder-a/events", json=event).status_code == 501
        form = {"formVersion": "v1", "answers": {}, "consent": True}
        assert runtime.post("/sites/founder-a/submissions", headers={"Idempotency-Key": "form"},
                            json=form).status_code == 501
        with psycopg.connect(urls["sandbox"]) as sandbox:
            assert sandbox.execute("SELECT count(*) FROM grigo_delivery.active WHERE site_id='founder-a'").fetchone()[0] == 0
        start = runtime.get("/auth/google/start", follow_redirects=False)
        assert runtime.get(start.headers["location"], follow_redirects=False).status_code == 307
        before = runtime.get("/auth/me").json()
        assert before["siteId"] == B["siteId"]
        request_file = Path(__file__).resolve().parents[1] / "fixtures" / "requests.json"
        b_body = json.loads(request_file.read_text(encoding="utf8"))["publishB"]
        b_headers = {"Authorization": "Bearer dev-b", "Idempotency-Key": "publish-b"}
        b_request = api.post("/v1/sites/founder-b/releases", headers=b_headers, json=b_body)
        assert b_request.status_code == 202
        with psycopg.connect(urls["control"], autocommit=True) as worker:
            assert run_once(worker, unavailable) == (0, 1)
            assert runtime.get("/sites/founder-b").json()["releaseId"] == B["baseRelease"]
            assert runtime.get("/auth/me").json() == before
            worker.execute("UPDATE grigo_delivery.outbox SET next_attempt_at=clock_timestamp() WHERE NOT delivered")
            assert run_once(worker, lambda target: psycopg.connect(urls[target])) == (1, 0)
            assert run_once(worker, lambda target: psycopg.connect(urls[target])) == (0, 0)
        assert runtime.get("/sites/founder-b").json()["releaseId"] == B["expectedRelease"]
        assert runtime.get("/auth/me").json() == before
        b_status = "/v1/sites/founder-b/releases/" + b_request.json()["requestId"]
        assert api.get(b_status, headers=b_headers).json()["status"] == "live"
        monkeypatch.setenv("GRIGO_RUNTIME_TARGET", "sandbox")
        assert runtime.get("/sites/founder-a").status_code == 404
        assert runtime.get("/sites/founder-b").json()["releaseId"] == B["baseRelease"]


@pytest.mark.parametrize("seed", ["generated", "legacy-v1", "legacy-v2"])
def test_split_restore_and_reapply_b(split_urls, monkeypatch, seed):
    """A founder can close the receipt tab. History must still match public data."""
    from copy import deepcopy
    from unittest.mock import Mock

    import releases

    from packages.local import db, put

    site = B["siteId"]
    root = "/v1/sites/" + site
    path = root + "/releases"
    proposal_path = root + "/reports/" + B["reportId"] + "/proposal"
    owner = {"Authorization": "Bearer dev-b"}
    other = {"Authorization": "Bearer dev-a", "Idempotency-Key": "denied"}

    original = B["current"]
    candidate = deepcopy(original)
    candidate["blocks"][0]["text"] = "다음 일정 보기"
    if seed != "generated":
        legacy = releases.legacy_b()
        original, candidate = legacy["v1"], legacy["v2"]
        generation = 2 if seed == "legacy-v2" else 1
        version = f"v{generation}"
        with db() as conn:
            if generation == 1:
                releases.archive(conn, site, 1, version, original)
            else:
                # Before the history table existed only the active V2 was stored.
                put(conn, site, "active", "current",
                    {"siteId": site, "releaseId": version, "spec": candidate})
        with psycopg.connect(split_urls["live"]) as live:
            live.execute(
                "UPDATE grigo_delivery.active SET generation=%s,release_id=%s,spec=%s WHERE site_id=%s",
                (generation, version, Jsonb(legacy[version]), site),
            )

    # Exercise selection and caching locally without contacting a model.
    analyze = Mock(return_value={
        "title": "새 제목", "reason": "변경 시험", "about": "제목 변경", "spec": candidate,
    })
    monkeypatch.setattr("workers.ai.analyze.analyze", analyze)
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    with (
        TestClient(control_app) as api,
        TestClient(runtime_app) as runtime,
        psycopg.connect(split_urls["control"], autocommit=True) as worker,
        psycopg.connect(split_urls["live"], autocommit=True) as live,
    ):
        login = runtime.get("/auth/google/start", follow_redirects=False)
        assert runtime.get(login.headers["location"], follow_redirects=False).status_code == 307
        session = runtime.get("/auth/me").json()
        assert session["siteId"] == site

        def check(generation):
            expected = original if generation % 2 else candidate
            current = runtime.get("/sites/" + site).json()
            history = api.get(path, headers=owner).json()
            assert [item["generation"] for item in history] == list(range(generation, 0, -1))
            row = live.execute(
                "SELECT generation,release_id,spec FROM grigo_delivery.active WHERE site_id=%s", (site,)
            ).fetchone()
            assert row[0] == generation
            assert row[1] == history[0]["releaseId"] == current["releaseId"] == f"v{generation}"
            assert row[2] == current["spec"] == expected
            assert history[0]["specHash"] == spec_hash(current["spec"])
            assert runtime.get("/auth/me").json() == session
            return history

        def publish(generation, body):
            headers = {**owner, "Idempotency-Key": f"apply-{generation}"}
            assert api.post(path, headers=other, json=body).status_code == 403
            receipt = api.post(path, headers=headers, json=body)
            assert receipt.status_code == 202
            status = path + "/" + receipt.json()["requestId"]
            assert api.get(status, headers=owner).json()["status"] == "pending"
            check(generation - 1)
            assert run_once(worker, lambda target: psycopg.connect(split_urls[target])) == (1, 0)
            if generation == 3:
                assert api.get(root + "/report", headers=owner).json()["baseRelease"] == "v3"
            history = check(generation)  # before polling the receipt again
            assert history[0]["requestId"] == receipt.json()["requestId"]
            assert api.get(status, headers=owner).json()["status"] == "live"
            assert api.post(path, headers=headers, json=body).json() == receipt.json()
            assert run_once(worker, lambda target: psycopg.connect(split_urls[target])) == (0, 0)
            assert check(generation) == history
            return history

        check(2 if seed == "legacy-v2" else 1)
        initial = api.get(proposal_path, headers=owner).json()
        assert initial["current"] == original and initial["candidate"] == candidate
        old = {k: initial[k] for k in ("baseRelease", "proposalId", "candidateHash")}
        if seed != "legacy-v2":
            publish(2, old)

        restore = {"expectedGeneration": 2, "targetGeneration": 1, "targetHash": spec_hash(original)}
        assert publish(3, restore)[0]["restoredFrom"] == 1
        assert api.post(path, headers={**owner, "Idempotency-Key": "old"}, json=old).status_code == 409
        fresh = api.get(proposal_path, headers=owner).json()
        assert fresh == {**initial, "baseRelease": "v3"}
        monkeypatch.setenv("GRIGO_AI_MODE", "mock")
        assert api.get(proposal_path, headers=owner).json() == fresh
        publish(4, {k: fresh[k] for k in old})
        assert api.get(proposal_path, headers=owner).json() == fresh
        assert analyze.call_count == (1 if seed == "generated" else 0)
        monkeypatch.setenv("GRIGO_RUNTIME_TARGET", "sandbox")
        assert runtime.get("/sites/" + site).json()["releaseId"] == "v1"
