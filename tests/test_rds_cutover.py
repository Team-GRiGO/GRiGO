from contextlib import contextmanager

import pytest

from packages import local, rds
from packages.login import login_store


@pytest.mark.parametrize("scope", ["control", "runtime"])
def test_rds_backend(monkeypatch, scope):
    calls = []

    class Connection:
        def execute(self, query, params=()):
            calls.append((query, params))

    @contextmanager
    def connect(role, wait=None):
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
    def record_connection(**settings):
        assert settings["sslmode"] == "verify-full"
        assert "lock_timeout=6000" in settings["options"]
        yield Recorder()

    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    monkeypatch.setenv("GRIGO_RDS_HOST", "example.example.ap-northeast-2.rds.amazonaws.com")
    monkeypatch.setenv("GRIGO_RDS_CONTROL_PASSWORD", "fixture")
    monkeypatch.setattr(rds.psycopg, "connect", record_connection)
    with local.db(wait=wait):
        pass
    assert "pg_advisory_xact_lock" in calls.pop()[0]
    if timeout is not None:
        assert calls == [("SELECT set_config('lock_timeout', %s, true)", (timeout,))]
    else:
        assert not calls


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

def test_rds_dropin_fails_closed():
    from pathlib import Path

    units = Path(__file__).resolve().parents[1] / "infra/ec2"
    base = (units / "grigo-web@.service").read_text(encoding="utf-8")
    assert "EnvironmentFile=-/etc/grigo/rds.env" not in base
    override = (units / "rds-required.conf").read_text(encoding="utf-8").splitlines()
    assert "EnvironmentFile=/etc/grigo/rds.env" in override
    assert 'ExecStartPre=/usr/bin/test "${GRIGO_STORAGE}" = rds' in override
