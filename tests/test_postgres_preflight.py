import pytest

from infra.smoke import check_postgres_connection as preflight


def test_remote_requires_verified_tls():
    with pytest.raises(ValueError, match="verify-full"):
        preflight.validate_dsn("host=db.example dbname=grigo sslmode=require", local=False)
    preflight.validate_dsn("host=db.example dbname=grigo sslmode=verify-full", local=False)


def test_local_rejects_remote_and_multiple_hosts():
    for dsn in ("host=db.example", "host=localhost,db.example", "hostaddr=127.0.0.1 host=localhost"):
        with pytest.raises(ValueError):
            preflight.validate_dsn(dsn, local=True)
    preflight.validate_dsn("host=127.0.0.1 dbname=grigo", local=True)


def test_read_only_checks_without_printing_secrets(monkeypatch, capsys):
    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return self

        def execute(self, query):
            assert query.startswith(("SET TRANSACTION READ ONLY", "SELECT"))

        def fetchone(self):
            return (False, False, True)

    monkeypatch.setattr(preflight.psycopg, "connect", lambda *args, **kwargs: FakeConnection())
    monkeypatch.setenv("DATABASE_URL", "host=db.example sslmode=verify-full password=secret-value")
    monkeypatch.setattr("sys.argv", ["check_postgres_connection.py"])
    assert preflight.main() == 0
    assert "secret-value" not in capsys.readouterr().out


def test_driver_errors_do_not_expose_connection_string(monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise RuntimeError("password=secret-value")

    monkeypatch.setattr(preflight.psycopg, "connect", fail)
    monkeypatch.setenv("DATABASE_URL", "host=db.example sslmode=verify-full password=secret-value")
    monkeypatch.setattr("sys.argv", ["check_postgres_connection.py"])
    assert preflight.main() == 1
    assert "secret-value" not in capsys.readouterr().out
