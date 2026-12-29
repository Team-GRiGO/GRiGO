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
    def connect(role):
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


def test_no_rds_fallback(monkeypatch):
    monkeypatch.setenv("GRIGO_STORAGE", "rds")
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    monkeypatch.setenv("GRIGO_RDS_HOST", "localhost")
    with pytest.raises(RuntimeError, match="RDS"):
        with local.db():
            pytest.fail("Unexpected fallback")
